#!/usr/bin/env python3
"""Package an existing Linux CLI as a reproducible optional tar.gz download."""
import argparse
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tarfile
import tempfile

MEMBER = "magpie-lite-cli"
CHUNK = 128 << 10


def _identity(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _build_info(binary, go, arch):
    env = dict(os.environ, GOTOOLCHAIN="local", GOPROXY="off", GOENV="off")
    command = [str(go), "version", "-m", "-json", str(binary)]
    result = subprocess.run(command, capture_output=True, text=True, env=env, timeout=30)
    if result.returncode:
        raise ValueError("cannot read the CLI's Go build metadata: " + result.stderr.strip())
    info = json.loads(result.stdout)
    if info.get("Path") != "github.com/yetone/magpie" or info.get("Main", {}).get("Path") != "github.com/yetone/magpie":
        raise ValueError("input is not the Magpie command from the expected Go module")
    settings = {row["Key"]: row["Value"] for row in info.get("Settings", [])}
    if settings.get("GOOS") != "linux" or "nogui" not in settings.get("-tags", "").split(","):
        raise ValueError("input must be a Linux CLI built with -tags nogui")
    actual = settings.get("GOARCH")
    if actual not in ("amd64", "arm64") or arch is not None and arch != actual:
        raise ValueError("input architecture does not match the requested Linux download")
    return {"go_version": info.get("GoVersion"), "architecture": actual, "inspection_command": command,
            "command_path": info["Path"], "module_path": info["Main"]["Path"]}


class _DigestReader:
    def __init__(self, stream):
        self.stream = stream
        self.digest = sha256()
        self.count = 0

    def read(self, size):
        data = self.stream.read(size)
        self.digest.update(data)
        self.count += len(data)
        return data


def _verify(path, size, mode, expected):
    digest, count = sha256(), 0
    with gzip.open(path, "rb") as compressed:
        with tarfile.open(fileobj=compressed, mode="r|") as archive:
            members = 0
            for member in archive:
                members += 1
                if (members != 1 or member.name != MEMBER or member.type != tarfile.REGTYPE
                        or member.size != size or member.mode != mode or member.uid != 0 or member.gid != 0
                        or member.mtime != 0 or member.uname or member.gname or member.linkname or member.pax_headers):
                    raise ValueError("download archive metadata differs")
                with archive.extractfile(member) as content:
                    while data := content.read(CHUNK):
                        digest.update(data)
                        count += len(data)
            if members != 1:
                raise ValueError("download archive must contain one executable")
        # Finish the gzip stream so its checksum is checked too.
        while data := compressed.read(CHUNK):
            if any(data):
                raise ValueError("unexpected data after the tar archive")
    if count != size or digest.hexdigest() != expected:
        raise ValueError("unpacked executable SHA-256 differs")


def package_cli(binary, output, *, go="go", arch=None):
    binary, output = Path(binary).absolute(), Path(output).absolute()
    before = binary.lstat()
    mode = stat.S_IMODE(before.st_mode)
    if not stat.S_ISREG(before.st_mode) or not mode & 0o111 or mode & 0o7000:
        raise ValueError("input must be a regular executable without special permission bits")
    if os.path.lexists(output):
        raise FileExistsError("output already exists: " + str(output))
    if not output.parent.is_dir():
        raise ValueError("output directory does not exist")
    metadata = _build_info(binary, go, arch)
    descriptor = os.open(binary, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    temporary = None
    try:
        with os.fdopen(descriptor, "rb") as source:
            if _identity(os.fstat(source.fileno())) != _identity(before):
                raise ValueError("input changed during inspection")
            reader = _DigestReader(source)
            fd, name = tempfile.mkstemp(prefix="." + output.name + ".", suffix=".tmp", dir=output.parent)
            temporary = Path(name)
            with os.fdopen(fd, "wb") as destination:
                os.fchmod(destination.fileno(), 0o644)
                with gzip.GzipFile(filename="", mode="wb", compresslevel=6, mtime=0, fileobj=destination) as compressed:
                    with tarfile.open(fileobj=compressed, mode="w|", format=tarfile.USTAR_FORMAT) as archive:
                        member = tarfile.TarInfo(MEMBER)
                        member.size, member.mode = before.st_size, mode
                        member.uid = member.gid = member.mtime = 0
                        member.uname = member.gname = ""
                        archive.addfile(member, reader)
                destination.flush()
                os.fsync(destination.fileno())
            if (reader.count != before.st_size or _identity(os.fstat(source.fileno())) != _identity(before)
                    or _identity(binary.lstat()) != _identity(before)):
                raise ValueError("input changed while packaging")
        source_sha = reader.digest.hexdigest()
        _verify(temporary, before.st_size, mode, source_sha)
        with temporary.open("rb") as stream:
            archive_sha = sha256()
            while data := stream.read(CHUNK):
                archive_sha.update(data)
        result = {"binary": {"path": str(binary), "bytes": before.st_size, "sha256": source_sha,
                             "mode": oct(mode), **metadata},
                  "archive": {"path": str(output), "bytes": temporary.stat().st_size,
                              "sha256": archive_sha.hexdigest(), "format": "tar.gz", "gzip_level": 6},
                  "member": {"name": MEMBER, "mode": oct(mode), "uid": 0, "gid": 0, "mtime": 0},
                  "roundtrip_verified": True}
        # Same-directory hard link publishes the verified file atomically and
        # refuses any output created since the initial existence check.
        os.link(temporary, output)
        return result
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--go", default="go")
    parser.add_argument("--arch", choices=("amd64", "arm64"))
    args = parser.parse_args()
    try:
        result = package_cli(args.binary, args.output, go=args.go, arch=args.arch)
    except (OSError, ValueError, subprocess.SubprocessError, tarfile.TarError) as error:
        print("package-cli: " + str(error), file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
