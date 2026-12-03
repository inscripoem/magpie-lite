#!/usr/bin/env python3
"""Combine the verified Linux account roster and Chat experimental sources."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess

HERE = Path(__file__).resolve().parent
EVIDENCE = HERE.parents[3] / "docs/benchmarks/2026-12-03-linux/rust-plugin-gateway"


def manifest(path):
    return json.loads(path.read_bytes())


def read_sources(directory, hashes):
    sources = {}
    for name, expected in hashes.items():
        body = (directory / name).read_bytes()
        if hashlib.sha256(body).hexdigest() != expected:
            raise ValueError(f"{directory / name}: source digest differs")
        sources[name] = body
    return sources


def merge(name, base, accounts, chat):
    result = subprocess.run(
        ["git", "merge-file", "-p", "-L", "accounts", "-L", "graceful", "-L", "chat",
         str(accounts / name), str(base / name), str(chat / name)],
        capture_output=True,
    )
    if result.returncode == 0:
        return result.stdout
    both_modules = b"<<<<<<< accounts\nmod roster;\nmod store;\n=======\nmod chat_unary;\n>>>>>>> chat\n"
    if name == "main.rs" and result.returncode == 1 and result.stdout.count(both_modules) == 1:
        return result.stdout.replace(both_modules, b"mod roster;\nmod store;\nmod chat_unary;\n")
    raise ValueError(f"{name}: account and Chat overlays have an unexpected overlap")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("graceful", type=Path)
    parser.add_argument("accounts", type=Path)
    parser.add_argument("chat", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    base_hashes = manifest(HERE / "source-inputs.json")["base_graceful_sources"]
    account_hashes = {name: value["after"] for name, value in
                      manifest(EVIDENCE / "accounts/source-hashes.json").items()}
    chat_hashes = manifest(EVIDENCE / "chat-contract/unary-source-sha256.json")["generated"]
    base = read_sources(args.graceful, base_hashes)
    accounts = read_sources(args.accounts, account_hashes)
    chat = read_sources(args.chat, chat_hashes)
    combined = {}
    for name in sorted(accounts.keys() | chat.keys()):
        before, left, right = base.get(name), accounts.get(name), chat.get(name)
        if left is None or left == before:
            combined[name] = right
        elif right is None or right == before or left == right:
            combined[name] = left
        else:
            combined[name] = merge(name, args.graceful, args.accounts, args.chat)

    args.output.mkdir()
    for name, body in combined.items():
        (args.output / name).write_bytes(body)
    digests = {name: hashlib.sha256(body).hexdigest() for name, body in combined.items()}
    (args.output / "source-hashes.json").write_text(json.dumps(digests, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
