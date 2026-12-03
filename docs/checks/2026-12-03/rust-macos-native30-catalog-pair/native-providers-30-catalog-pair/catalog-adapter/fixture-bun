#!/usr/bin/env python3
"""Exec the real Bun with the adapted host inside a fresh Rust fixture only."""
import hashlib
import json
import os
from pathlib import Path
import sys
from urllib.parse import urlsplit

folder = Path(__file__).resolve().parent
config = json.loads((folder / "config.json").read_text(encoding="utf-8"))
bun = config["bun"]
args = sys.argv[1:]
if args == ["--version"]:
    os.execv(bun, [bun, *args])
if len(args) != 4 or args[:2] != ["run", "--preload"]:
    raise SystemExit("unsupported Bun invocation for the catalog fixture")
home = Path(os.environ["HOME"]).resolve(strict=True)
plugin = Path(args[3]).resolve(strict=True)
expected = home / "config" / "magpie" / "rust-gateway-fixture" / "host.js"
if (not home.name.startswith("magpie-lite-bench-") or plugin != expected
        or Path(args[2]).resolve(strict=True) != expected.with_name("opens.js")
        or urlsplit(os.environ["FAKE_BASE"]).hostname != "127.0.0.1"):
    raise SystemExit("catalog adapter requires the synthetic Rust benchmark host")
if hashlib.sha256(plugin.read_bytes()).hexdigest() != config["hostSha256"]:
    raise SystemExit("Rust embedded host does not match the approved base")
patched = (folder / "host.js").read_bytes()
if hashlib.sha256(patched).hexdigest() != config["patchedSha256"]:
    raise SystemExit("patched fixture host does not match the adapter")
plugin.write_bytes(patched)
marker = home / "catalog-indexed.fixture"
enabled = marker.is_file() and marker.read_bytes() == b"1\n"
os.environ["MAGPIE_LITE_CATALOG_INDEXED"] = "1" if enabled else "0"
os.environ["MAGPIE_LITE_CATALOG_MANIFEST"] = str(folder / "manifest.json")
os.environ["MAGPIE_LITE_CATALOG_MANIFEST_SHA256"] = config["manifestSha256"]
os.environ["MAGPIE_LITE_CATALOG_INDEX_REPORT"] = str(folder / "indexed.jsonl")
os.execv(bun, [bun, *args])

