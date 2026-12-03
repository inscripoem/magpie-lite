#!/usr/bin/env python3
"""Prepare the single-option allocator pair over the exact indexed B6 host."""
import argparse
from hashlib import file_digest
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent


def digest(path):
    with path.open("rb") as source:
        return file_digest(source, "sha256").hexdigest()


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def verify(args, pins):
    require(sys.platform == pins["platform"], "this resource fixture requires Linux")
    for name in ("go", "rust", "bun", "catalog", "host"):
        require(digest(getattr(args, name)) == pins[name + "_sha256"], "unreviewed " + name + " input")
    for name, expected in pins["sources"].items():
        require(digest(args.repo / name) == expected, "source input changed in " + name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("repo", "go", "rust", "bun", "catalog", "host", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    for key, value in vars(args).items():
        setattr(args, key, value.resolve(strict=key != "out"))
    pins_file = HERE / "pins.json"
    pins = json.loads(pins_file.read_bytes())
    verify(args, pins)
    args.out.mkdir()
    sys.path.insert(0, str(args.repo / "build/lite"))
    from sandbox import environment
    prep = args.repo / "build/lite/experiments/rust-installed-provider-index/prepare-pair.py"
    with tempfile.TemporaryDirectory(prefix="magpie-lite-bench-allocator-prepare-") as temporary:
        result = subprocess.run([sys.executable, "-B", str(prep), "--repo", str(args.repo), "--bun", str(args.bun),
                                 "--catalog", str(args.catalog), "--host", str(args.host), "--out", str(args.out / "catalog")],
                                env=environment(Path(temporary)), capture_output=True, text=True, timeout=30)
    (args.out / "prepare.log").write_text(result.stdout + result.stderr)
    require(result.returncode == 0, "the exact catalog preparation failed")
    catalog = args.out / "catalog/indexed"
    config = json.loads((catalog / "config.json").read_bytes())
    require(config["catalogIndexed"] is True and config["patchedSha256"] == pins["adapted_host_sha256"], "the pair requires the same indexed host")
    prepared = {"pins": pins, "pins_sha256": digest(pins_file),
                "inputs": {key: str(value) for key, value in vars(args).items() if key != "out"},
                "catalog_sources_sha256": digest(args.out / "catalog/source-hashes.json"),
                "experiment_sources": {name: digest(HERE / name) for name in ("prepare.py", "launcher.py", "compare.py")},
                "modes": {}}
    for mode, delay in (("control", 100), ("purge-zero", 0)):
        folder = args.out / mode
        folder.mkdir()
        launcher = folder / "fixture-bun"
        shutil.copyfile(HERE / "launcher.py", launcher)
        launcher.chmod(0o700)
        data = {"bun": str(args.bun), "bun_sha256": pins["bun_sha256"], "purge_delay": delay,
                "catalog_launcher": str(catalog / "fixture-bun"), "catalog_launcher_sha256": digest(catalog / "fixture-bun"),
                "catalog_config_sha256": digest(catalog / "config.json"), "report": str(folder / "starts.jsonl")}
        (folder / "config.json").write_text(json.dumps(data, indent=2) + "\n")
        prepared["modes"][mode] = {name: digest(folder / name) for name in ("fixture-bun", "config.json")}
    (args.out / "prepared.json").write_text(json.dumps(prepared, indent=2) + "\n")


if __name__ == "__main__":
    main()
