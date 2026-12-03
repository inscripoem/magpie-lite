#!/usr/bin/env python3
"""Read-only bounded scan of allocator option references in the fixed Bun source."""
import argparse
import hashlib
import json
from pathlib import Path
import tarfile
import urllib.request

REVISION = "744846f844374847c902b5e7fd59b4342a51ef99"
SUFFIXES = (".rs", ".cpp", ".c", ".h", ".ts", ".zig")


class Bounded:
    def __init__(self, raw):
        self.raw, self.bytes = raw, 0

    def read(self, size=-1):
        body = self.raw.read(size)
        self.bytes += len(body)
        if self.bytes > 128 * 1024 * 1024:
            raise RuntimeError("compressed source exceeds the audit bound")
        return body


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    if args.out.exists():
        raise RuntimeError("use a new source audit output")
    url = "https://codeload.github.com/oven-sh/bun/tar.gz/" + REVISION
    scanned, matches, total = [], [], 0
    with urllib.request.urlopen(url, timeout=45) as response:
        stream = Bounded(response)
        with tarfile.open(fileobj=stream, mode="r|gz") as archive:
            for entry in archive:
                path = entry.name.split("/", 1)[1] if "/" in entry.name else ""
                if not entry.isfile() or not path.startswith(("src/", "scripts/build/")) or not path.endswith(SUFFIXES):
                    continue
                total += entry.size
                if entry.size > 32 * 1024 * 1024 or total > 256 * 1024 * 1024:
                    raise RuntimeError("selected source exceeds the audit bound")
                body = archive.extractfile(entry).read()
                scanned.append({"path": path, "bytes": len(body), "sha256": hashlib.sha256(body).hexdigest()})
                for number, line in enumerate(body.decode("utf-8").splitlines(), 1):
                    if "mi_option_" in line or "stop_keeping_free_pages" in line:
                        matches.append({"path": path, "line": number, "text": line})
    result = {"repository": "oven-sh/bun", "revision": REVISION, "url": url,
              "compressed_bytes_read": stream.bytes, "selected_source_bytes": total,
              "selected_source_files": len(scanned), "suffixes": SUFFIXES,
              "matches": matches, "scanned": scanned}
    args.out.write_text(json.dumps(result, indent=2) + "\n")
    print(f"{len(scanned)} source files; {len(matches)} option references")


if __name__ == "__main__":
    main()
