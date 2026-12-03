#!/usr/bin/env python3
"""Run only small observer function/API/guard checks in a separately owned slot."""
import argparse
from hashlib import file_digest
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent


def sha(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def run(args, env):
    args.bun, args.host, args.out = args.bun.resolve(strict=True), args.host.resolve(strict=True), args.out.resolve()
    if args.out.exists():
        raise ValueError("use a new evidence directory")
    pins = json.loads((HERE / "pins.json").read_bytes())
    bun_hash = sha(args.bun)
    if bun_hash not in {row["sha256"] for row in pins["runtimes"]}:
        raise ValueError("the actual Bun image is unreviewed")
    revision = subprocess.check_output([str(args.bun), "--revision"], text=True, timeout=10, env=env).strip()
    if revision != pins["bun_version"] + "+" + pins["bun_revision"][:9]:
        raise ValueError("the actual Bun revision differs")
    args.out.mkdir(parents=True, mode=0o700)
    spec = importlib.util.spec_from_file_location("stream_diag_prepare", HERE / "prepare.py")
    prepare = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(prepare)
    manifest = prepare.prepare(args.host, args.out / "overlay")
    report = {"complete": False, "scope": "offline observer functions, small loopback TCP and installer guards only",
              "formal_overhead_measured": False, "thirty_concurrency_run": False, "bun_revision": revision,
              "bun_sha256": bun_hash, "base_host_sha256": sha(args.host), "overlay": manifest, "checks": []}
    try:
        for script in ("test.mjs", "test-network.mjs", "check_guards.py"):
            if script.endswith(".mjs"):
                command = [str(args.bun), str(HERE / script), str(args.out / "overlay")]
            else:
                command = [sys.executable, "-B", str(HERE / script), "--bun", str(args.bun), "--host", str(args.host)]
            result = subprocess.run(command, capture_output=True, text=True, env=env, timeout=30)
            (args.out / (script + ".log")).write_text(result.stdout + result.stderr)
            if result.returncode:
                raise RuntimeError(script + " failed; see its separate log")
            value = json.loads(result.stdout)
            if value.get("passed") is not True or value.get("formalTiming") is not False:
                raise RuntimeError(script + " did not declare successful offline-only checks")
            report["checks"].append({"script": script, "source_sha256": sha(HERE / script), "result": value})
        report["complete"] = True
    finally:
        (args.out / "result.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({"complete": True, "formal_overhead_measured": False, "report": str(args.out / "result.json")}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bun", type=Path, required=True)
    parser.add_argument("--host", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="magpie-lite-bench-stream-tests-") as temporary:
        home = Path(temporary)
        env = {key: os.environ[key] for key in ("PATH", "TMPDIR", "LANG", "SYSTEMROOT") if key in os.environ}
        env.update(HOME=str(home), XDG_CONFIG_HOME=str(home / "config"), XDG_CACHE_HOME=str(home / "cache"),
                   XDG_DATA_HOME=str(home / "share"), XDG_STATE_HOME=str(home / "state"), BUN_INSTALL_CACHE_DIR=str(home / "bun-cache"))
        run(args, env)


if __name__ == "__main__":
    main()
