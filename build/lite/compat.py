#!/usr/bin/env python3
"""Check the pinned Magpie contract and report upstream changes without merging."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
LOCK = ROOT / "lite-upstream.json"


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def protected(name):
    if (name.endswith("_test.go") or "/testdata/" in name
            or name.startswith("internal/gui/tests/")):
        return False
    return (name in {"go.mod", "go.sum", "main.go", "THIRD_PARTY_NOTICES"}
            or name.startswith(("internal/", "plugins/", "third_party/")))


def tree(ref):
    result = {}
    for entry in git("ls-tree", "-rz", ref).split(b"\0"):
        if not entry:
            continue
        meta, name = entry.split(b"\t", 1)
        mode, kind, oid = meta.decode().split()
        name = name.decode()
        if kind == "blob" and protected(name):
            result[name] = (mode, oid)
    return result


def check():
    lock = json.loads(LOCK.read_text())
    expected = tree(lock["commit"])
    exceptions = lock.get("reviewed_changes", {})
    errors = []
    for name, (_, oid) in expected.items():
        p = ROOT / name
        if not p.is_file():
            errors.append(f"missing contract file: {name}")
            continue
        data = p.read_bytes()
        actual = hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()
        if actual == oid:
            if name in exceptions:
                errors.append(f"reviewed change was lost: {name}")
            continue
        review = exceptions.get(name)
        if not review or hashlib.sha256(data).hexdigest() != review["sha256"]:
            errors.append(f"unreviewed contract change: {name}")
    for name in exceptions:
        if name not in expected:
            errors.append(f"review names no upstream contract file: {name}")
    current = git("ls-files", "-z", "--cached", "--others", "--exclude-standard").decode().split("\0")
    for name in current:
        if name and protected(name) and name not in expected:
            errors.append(f"new contract file needs review: {name}")
    if errors:
        raise RuntimeError("\n".join(errors))
    print(f"PASS: {len(expected)} runtime/data/asset files match Magpie {lock['commit'][:12]} "
          f"with {len(exceptions)} explicitly reviewed optimization(s).")
    print("Source equality is a compatibility guard, not a replacement for behavior/platform tests.")


def changes(ref):
    lock = json.loads(LOCK.read_text())
    resolved = git("rev-parse", "--verify", f"{ref}^{{commit}}").decode().strip()
    names = git("diff", "--name-only", lock["commit"], resolved).decode().splitlines()
    contract = [n for n in names if protected(n)]
    print(json.dumps({"from": lock["commit"], "to": resolved,
                      "contract_changes": contract,
                      "other_changes": [n for n in names if n not in contract]}, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check")
    sub.add_parser("changes").add_argument("ref")
    args = parser.parse_args()
    try:
        check() if args.command == "check" else changes(args.ref)
    except (RuntimeError, subprocess.CalledProcessError) as error:
        print(error, file=sys.stderr)
        sys.exit(1)
