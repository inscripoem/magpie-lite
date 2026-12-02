#!/usr/bin/env python3
"""Warm upstream's private Linux Pi test cache using only its frozen dependency lock.

Dependency installation is a separate setup step with the shell's network
proxy. Correctness tests can then keep their isolated, proxy-free environment.
"""
import argparse
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time

from sandbox import ROOT, environment


def prepare(bun, log):
    if sys.platform != "linux" or os.getuid() == 0:
        raise RuntimeError("this setup helper matches the upstream non-root Linux test-cache policy only")
    source = (ROOT / "internal/plugin/pi_test.go").read_text(encoding="utf-8")
    match = re.search(r"^const pinnedPiCacheDays = ([1-9][0-9]*)$", source, re.M)
    if not match:
        raise RuntimeError("upstream's pinned Pi cache policy changed; review the setup helper")
    period = int(match[1]) * 86400
    cache = Path(tempfile.gettempdir()) / f"magpie-test-bun-cache-{os.getuid()}-{int(time.time()) // period}"
    cache.mkdir(mode=0o700, exist_ok=True)
    info = cache.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise RuntimeError("refusing a test cache that is not a private directory owned by this user")
    runtime = Path(shutil.which(bun) or bun).resolve()
    with tempfile.TemporaryDirectory(prefix="magpie-lite-pi-setup-") as temp:
        root = Path(temp)
        for name in ("package.json", "bun.lock"):
            shutil.copyfile(ROOT / "internal/plugin/testdata/pi-lock" / name, root / name)
        e = environment(root / "home")
        for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
            if name in os.environ:
                e[name] = os.environ[name]
        e.update(BUN_INSTALL_CACHE_DIR=str(cache), NO_PROXY="127.0.0.1,localhost", no_proxy="127.0.0.1,localhost")
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("w", encoding="utf-8") as output:
            result = subprocess.run([str(runtime), "install", "--frozen-lockfile", "--ignore-scripts"],
                                    cwd=root, env=e, stdout=output, stderr=output, timeout=120)
        if result.returncode:
            raise RuntimeError(f"pinned Pi dependency setup failed; see {log}")
    print(f"Prepared pinned Pi dependencies in {cache}; install log: {log}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bun", required=True)
    parser.add_argument("--log", type=Path, default=ROOT / "dist/checks/pi-install.log")
    args = parser.parse_args()
    prepare(args.bun, args.log.resolve())
