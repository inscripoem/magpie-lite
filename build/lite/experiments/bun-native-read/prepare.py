#!/usr/bin/env python3
"""Prepare source-hash-locked Bun launchers without rebuilding Magpie."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

TOOL_DIR = Path(__file__).resolve().parent
ROOT = Path(os.environ.get("LITE_BUN_REPO") or TOOL_DIR.parents[3]).resolve()
HOST = ROOT / "internal/plugin/host.js"
HOST_SHA256 = "1b7c2ffe2931ea0b2425ab24bcc79da4a8ba3cd84818d7c1fda6cb962e7b4c43"
CANDIDATE_SHA256 = "2f9faa08603e57495b2a61042e877aa8ce7beadf9f0116aab4ab78cc4e0f3fef"
BUN_REVISION = "1.4.2+744846f84"


def change(source, old, new):
    if source.count(old) != 1:
        raise RuntimeError(f"host source no longer has the unique anchor {old!r}")
    return source.replace(old, new)


def candidate(source, size):
    source = change(source, 'import { Duplex } from "node:stream"', 'import { Duplex, Readable } from "node:stream"')
    source = change(source,
        "globalThis.fetch = Object.assign(function fetch(input, init) {",
        "const originalHostFetch = globalThis.fetch = Object.assign(function fetch(input, init) {",
    )
    source = change(source, '    const f = typeof o.fetch === "function" ? o.fetch : fetch',
        '    const ownFetch = typeof o.fetch === "function"\n'
        '    const f = ownFetch ? o.fetch : fetch',
    )
    return change(source, "      for await (const chunk of res.body) {",
        "      const webBody = res.body\n"
        "      // Only the host's own transport can use the native adapter. Leave\n"
        "      // provider fetch hooks, modified globals and locked streams to JS.\n"
        "      const nativeBody = !ownFetch && f === originalHostFetch && !webBody.locked && !res.bodyUsed\n"
        f"      const bodySource = nativeBody ? Readable.fromWeb(webBody, {{ highWaterMark: {size}, signal: ctl.signal }}) : webBody\n"
        '      if (process.env.LITE_BUN_TRACE_PATH) process.stderr.write("fixture-read-path " + id + " " + (nativeBody ? "native" : "web") + "\\n")\n'
        "      for await (const chunk of bodySource) {",
    )


LAUNCHER = r'''import hashlib
import json
import os
from pathlib import Path
import re
import sys

config = json.loads(Path(__file__).with_name("config.json").read_text())
argv = sys.argv[1:]
if len(argv) == 4 and argv[:2] == ["run", "--preload"] and re.fullmatch(r"host-[0-9a-f]{12}[.]js", Path(argv[-1]).name):
    original = Path(argv[-1])
    actual = hashlib.sha256(original.read_bytes()).hexdigest()
    if actual != config["source_sha256"]:
        raise RuntimeError(f"embedded host SHA {actual} differs from the prepared source")
    if config["source"]:
        patched = Path(config["source"]).read_bytes()
        if hashlib.sha256(patched).hexdigest() != config["patched_sha256"]:
            raise RuntimeError("patched host SHA changed")
        copy = original.with_name("host-experiment-" + config["patched_sha256"][:12] + ".js")
        copy.write_bytes(patched)
        argv[-1] = str(copy)
    if config["sample_dir"]:
        os.environ["LITE_BUN_MEMORY_LOG"] = str(Path(config["sample_dir"]) / f"{os.getpid()}.jsonl")
        argv = ["run", "--preload", config["sampler"], *argv[1:]]
os.execv(config["bun"], ["bun", *argv])
'''


def find_bun(name):
    path = shutil.which(name)
    if path is None:
        raise FileNotFoundError(f"Bun executable {name!r} was not found")
    return Path(path).resolve(strict=True)


def setup(bun, work, diagnostic):
    source = HOST.read_bytes()
    sha = hashlib.sha256(source).hexdigest()
    if sha != HOST_SHA256:
        raise RuntimeError(f"host.js digest {sha} differs from the recorded input {HOST_SHA256}")
    revision = subprocess.check_output([bun, "--revision"], text=True, timeout=10).strip()
    if revision != BUN_REVISION:
        raise RuntimeError(f"expected Bun {BUN_REVISION}, found {revision}")
    patched = candidate(source.decode(), 64 << 10).encode()
    patched_sha = hashlib.sha256(patched).hexdigest()
    if patched_sha != CANDIDATE_SHA256:
        raise RuntimeError("generated candidate differs from the recorded output")
    for name in ("control", "native64"):
        directory = work / ("diagnostic-" + name if diagnostic else name)
        directory.mkdir(parents=True, exist_ok=True)
        variant = name == "native64"
        patch = directory / "host.js" if variant else None
        if patch:
            patch.write_bytes(patched)
        sample_dir = directory / "samples" if diagnostic else None
        if sample_dir:
            sample_dir.mkdir(exist_ok=True)
        config = {
            "bun": str(bun),
            "source": str(patch or ""),
            "source_sha256": sha,
            "patched_sha256": patched_sha if variant else sha,
            "sample_dir": str(sample_dir or ""),
            "sampler": str(ROOT / "build/lite/bun-memory.mjs"),
        }
        (directory / "config.json").write_text(json.dumps(config, indent=2) + "\n")
        launcher = directory / "bun"
        launcher.write_text("#!" + sys.executable + "\n" + LAUNCHER)
        launcher.chmod(0o755)
    print("Prepared control and native64 launchers for host", sha, "sampled" if diagnostic else "plain")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bun", default="bun", help="Bun 1.4.2 executable path or command")
    parser.add_argument("--work", type=Path, required=True, help="output directory for generated experiment files")
    parser.add_argument("--diagnostic", action="store_true")
    args = parser.parse_args()
    setup(find_bun(args.bun), args.work.resolve(), args.diagnostic)
