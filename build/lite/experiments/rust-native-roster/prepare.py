#!/usr/bin/env python3
"""Apply the measured composition overlay to its exact existing fixture sources."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess


HERE = Path(__file__).resolve().parent


def check(root, expected):
    for name, want in expected.items():
        with (root / name).open("rb") as source:
            actual = hashlib.file_digest(source, "sha256").hexdigest()
        if actual != want:
            raise SystemExit(f"{root / name}: expected {want}, found {actual}")


def copy(source, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)


def apply(directory, name):
    subprocess.run(["patch", "--batch", "--fuzz=0", "--forward", "-p1", "-i", str(HERE / name)],
                   cwd=directory, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("graceful_source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--shortspan", action="store_true", help="Apply the short-span process sampler")
    args = parser.parse_args()
    native = args.repo / "build/lite/experiments/native-provider-roster"
    source_hashes = json.loads((HERE / "source-inputs.json").read_text())
    check(args.graceful_source, source_hashes["base_graceful_sources"])
    check(native, source_hashes["base_ui_sources"])

    target = args.destination
    target.mkdir()
    for name in source_hashes["base_graceful_sources"]:
        copy(args.graceful_source / name, target / "gateway" / name)
    for name in source_hashes["base_ui_sources"]:
        mapped = "harness/rust_window.py" if name == "harness/run.py" else name
        copy(native / name, target / "ui" / mapped)
    copy(HERE / "roster.rs", target / "gateway/roster.rs")
    copy(HERE / "run.py", target / "run.py")
    apply(target / "gateway", "gateway.patch")
    apply(target / "ui/harness", "window.patch")
    check(target, source_hashes["generated"])
    if args.shortspan:
        apply(target, "shortspan.patch")
        check(target, source_hashes["shortspan"])


if __name__ == "__main__":
    main()
