#!/usr/bin/env python3
"""Compose the measured account/Chat gateway and the native-green transport."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess

LOCK = Path(__file__).with_name("source-lock.json")

def sha(body):
    return hashlib.sha256(body).hexdigest()


def sources(path, expected):
    result = {}
    for name, digest in expected.items():
        body = (path / name).read_bytes()
        if sha(body) != digest:
            raise ValueError(f"{path / name}: expected {digest}, got {sha(body)}")
        result[name] = body
    return result


def combine(name, base, measured, portable):
    result = subprocess.run(
        ["git", "merge-file", "-p", "-L", "measured", "-L", "roster-base", "-L", "portable",
         str(measured / name), str(base / name), str(portable / name)],
        capture_output=True,
    )
    if result.returncode == 0:
        return result.stdout
    modules = b"<<<<<<< measured\nmod store;\nmod chat_unary;\n=======\nmod platform;\n>>>>>>> portable\n"
    if name == "main.rs" and result.returncode == 1 and result.stdout.count(modules) == 1:
        return result.stdout.replace(modules, b"mod store;\nmod chat_unary;\nmod platform;\n")
    raise ValueError(f"{name}: unexpected overlap in checked source inputs")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("base", "measured", "portable", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--measured-binary", type=Path)
    parser.add_argument("--store", type=Path)
    parser.add_argument("--store-sha256")
    args = parser.parse_args()
    if bool(args.store) != bool(args.store_sha256):
        parser.error("--store and --store-sha256 must be provided together")

    lock = json.loads(LOCK.read_bytes())
    examined = lock["measured_sources"]
    base_digests = lock["base_sources"]
    binary_sha = lock["measured_executable_sha256"]
    if args.measured_binary and sha(args.measured_binary.read_bytes()) != binary_sha:
        raise ValueError("measured executable does not match the archived result")
    base = sources(args.base, base_digests)
    measured = sources(args.measured, examined)
    portable = sources(args.portable, lock["native_transport_sources"])
    output = {}
    for name in sorted(measured.keys() | portable.keys()):
        common, left, right = base.get(name), measured.get(name), portable.get(name)
        if left is None or left == common:
            output[name] = right
        elif right is None or right == common or left == right:
            output[name] = left
        else:
            output[name] = combine(name, args.base, args.measured, args.portable)
    if args.store:
        body = args.store.read_bytes()
        if sha(body) != args.store_sha256:
            raise ValueError("portable store source digest changed")
        output["store.rs"] = body
    for name in ("socket-host.js", "chat_tail.rs", "chat_unary.rs", "roster.rs"):
        if output[name] != measured[name]:
            raise ValueError(f"unexpected change in measured {name}")
    if output["platform.rs"] != portable["platform.rs"]:
        raise ValueError("native platform source changed after the merge")
    args.out.mkdir()
    for name, body in output.items():
        (args.out / name).write_bytes(body)
    provenance = {
        **lock, "measured_executable_locally_verified": bool(args.measured_binary),
        "store_override_sha256": args.store_sha256,
        "composed_sources": {name: sha(body) for name, body in output.items()},
    }
    (args.out / "source-hashes.json").write_text(json.dumps(provenance, indent=2) + "\n",
                                                 encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
