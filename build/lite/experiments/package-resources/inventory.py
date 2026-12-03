#!/usr/bin/env python3
"""Freeze an existing packed-assets ZIP and record its resource provenance."""
import argparse
from collections import defaultdict
from hashlib import file_digest, sha256
import json
import mmap
from pathlib import Path
import subprocess
import zipfile


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def command(args):
    return subprocess.check_output(args, text=True).strip()


def save(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def inventory(args):
    args.out.mkdir(parents=True, exist_ok=False)
    data = args.input.read_bytes()
    frozen = args.out / "input.zip"
    frozen.write_bytes(data)
    with zipfile.ZipFile(frozen) as archive:
        rows = archive.infolist()
        if len({row.filename for row in rows}) != len(rows):
            raise ValueError("input archive has duplicate entry names")
        extensions = defaultdict(lambda: {"files": 0, "bytes": 0, "packed_bytes": 0})
        for row in rows:
            # Reading every member also checks its standard ZIP checksum.
            if len(archive.read(row)) != row.file_size:
                raise ValueError("input entry size differs")
            item = extensions[Path(row.filename).suffix or "(none)"]
            item["files"] += 1
            item["bytes"] += row.file_size
            item["packed_bytes"] += row.compress_size
        members = [{"name": row.filename, "bytes": row.file_size,
                    "packed_bytes": row.compress_size, "method": row.compress_type,
                    "sha256": sha256(archive.read(row)).hexdigest()} for row in rows]
    source_names = ["build/assetpack/main.go", "build/assetpack/lite.go",
                    "build/assetpack/lite_animation.go", "internal/gui/assets_packed.go",
                    "Makefile.lite"]
    source_assets = []
    asset_root = args.repo / "internal/gui/assets"
    for path in sorted(asset_root.rglob("*")):
        relative = path.relative_to(asset_root)
        if path.is_file() and not path.is_symlink() and not any(part.startswith((".", "_")) for part in relative.parts):
            source_assets.append({"name": relative.as_posix(), "bytes": path.stat().st_size,
                                  "sha256": digest(path)})
    save(args.out / "source-assets.json", source_assets)
    report = {
        "repo_head_at_snapshot": command(["git", "-C", str(args.repo), "rev-parse", "HEAD"]),
        "input": {"path": str(args.input.resolve()), "sha256": sha256(data).hexdigest(),
                  "bytes": len(data), "files": len(rows), "unpacked_bytes": sum(row.file_size for row in rows),
                  "build_revision": "pre-existing generated archive, not rebuilt by this inventory"},
        "source_hashes_at_snapshot": {name: digest(args.repo / name) for name in source_names},
        "source_status_at_snapshot": command(["git", "-C", str(args.repo), "status", "--short", "--", *source_names]).splitlines(),
        "source_asset_manifest_sha256": digest(args.out / "source-assets.json"),
        "by_extension": dict(sorted(extensions.items(), key=lambda pair: -pair[1]["packed_bytes"])),
        "members": members,
        "binaries": [],
    }
    for path in args.binary:
        info = json.loads(command([str(args.go), "version", "-m", "-json", str(path)]))
        matches = []
        with path.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as binary:
            offset = binary.find(data)
            while offset >= 0:
                matches.append(offset)
                offset = binary.find(data, offset + len(data))
        report["binaries"].append({"path": str(path.resolve()), "bytes": path.stat().st_size,
                                   "sha256": digest(path), "go_version": info["GoVersion"],
                                   "main": info["Main"], "settings": info["Settings"],
                                   "exact_zip_offsets": matches})
    if args.bun:
        report["bun"] = {"path": str(args.bun.resolve()), "bytes": args.bun.stat().st_size,
                         "sha256": digest(args.bun), "version": command([str(args.bun), "--version"]),
                         "distribution": "separate on-demand plugin runtime download per internal/plugin/bun.go; not part of the inventoried app binary sizes"}
    save(args.out / "inputs.json", report)
    print(json.dumps({"out": str(args.out), "input": report["input"]}, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--go", type=Path, default=Path("go"))
    parser.add_argument("--binary", action="append", default=[], type=Path)
    parser.add_argument("--bun", type=Path)
    inventory(parser.parse_args())


if __name__ == "__main__":
    main()
