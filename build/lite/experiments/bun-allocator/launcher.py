#!/usr/bin/env python3
"""Inject one allocator option before exec of the pinned, indexed Bun fixture."""
import hashlib
import json
import os
from pathlib import Path
import sys
from urllib.parse import urlsplit


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def launch(folder, arguments, environment):
    config_file = folder / "config.json"
    config = json.loads(config_file.read_bytes())
    delay = config["purge_delay"]
    require(type(delay) is int and delay in (0, 100), "unreviewed allocator option")
    bun = Path(config["bun"])
    require(digest(bun) == config["bun_sha256"], "the actual Bun image changed")
    if arguments == ["--version"]:
        return os.execv(str(bun), [str(bun), *arguments])
    require(len(arguments) == 4 and arguments[:2] == ["run", "--preload"], "unreviewed Bun invocation")
    home = Path(environment["HOME"]).resolve(strict=True)
    require(home.name.startswith("magpie-lite-bench-"), "allocator launcher requires a fresh fixture HOME")
    require(urlsplit(environment.get("FAKE_BASE", "")).hostname == "127.0.0.1", "allocator launcher requires the loopback vendor")
    require(not any(key.upper().startswith("MIMALLOC_") for key in environment), "inherited allocator options are not part of this pair")
    original = Path(config["catalog_launcher"])
    require(digest(original) == config["catalog_launcher_sha256"], "the indexed launcher changed")
    require(digest(original.with_name("config.json")) == config["catalog_config_sha256"], "the indexed configuration changed")
    environment["MIMALLOC_PURGE_DELAY"] = str(delay)
    record = {"pid": os.getpid(), "purge_delay": delay, "config_sha256": digest(config_file),
              "bun_sha256": config["bun_sha256"], "catalog_launcher_sha256": config["catalog_launcher_sha256"],
              "verbose": False, "explicit_gc": False}
    report = Path(config["report"])
    require(report.parent == folder and report.name == "starts.jsonl", "the injection report leaves its fixture directory")
    fd = os.open(report, os.O_CREAT | os.O_APPEND | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as output:
        output.write(json.dumps(record) + "\n")
    return os.execv(str(original), [str(original), *arguments])


if __name__ == "__main__":
    launch(Path(__file__).resolve().parent, sys.argv[1:], os.environ)
