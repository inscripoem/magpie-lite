#!/usr/bin/env python3
"""Materialize the OS overlay on the exact fixture gateway."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess

HERE = Path(__file__).resolve().parent


def verify(folder, expected):
    for name, digest in expected.items():
        actual = hashlib.sha256((folder / name).read_bytes()).hexdigest()
        if actual != digest:
            raise SystemExit(f"unexpected {folder / name}: SHA-256 {actual}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("roster_gateway", type=Path, help="gateway subdir from rust-native-roster/prepare.py")
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    hashes = json.loads((HERE / "source-inputs.json").read_text())
    verify(args.roster_gateway, hashes["base"])
    args.out.mkdir()
    for name in hashes["base"]:
        shutil.copy2(args.roster_gateway / name, args.out / name)
    shutil.copy2(HERE / "platform.rs", args.out / "platform.rs")
    subprocess.run(["git", "apply", "--no-index", str(HERE / "platform.patch")], cwd=args.out, check=True)
    verify(args.out, hashes["generated"])


if __name__ == "__main__":
    main()
