#!/usr/bin/env python3
"""Run the Windows native regression gate from the verified overlay."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--overlay", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if sys.platform != "win32":
        parser.error("the native test gate requires a signed-in Windows session")
    repo = args.repo.resolve(strict=True)
    sys.path.insert(0, str(repo / "build/lite"))
    from native_platform import REQUIRED, results
    from sandbox import environment

    tests = (*REQUIRED["win32"], "TestMainOnFirstOpen", "TestTrayDoubleClickOpensTheWindowOnWindowsOnly",
             "TestTrayDoubleClickReleaseSwallowedOnce", "TestPendingMainCoalescesReentrantOpens")
    pattern = "^(" + "|".join(name for name in tests if "/" not in name) + ")$"
    go = shutil.which("go")
    if not go:
        parser.error("Go is required")
    caches = json.loads(subprocess.check_output([go, "env", "-json", "GOPATH", "GOMODCACHE", "GOCACHE"], cwd=repo))
    args.out.mkdir(parents=True, exist_ok=False)
    log = args.out / "tests.jsonl"
    cmd = [go, "test", "-json", "-overlay", str(args.overlay.resolve(strict=True)),
           "-tags", "production,grpcnotrace", "-parallel", "1", "-p", "3", "-count", "1", "-timeout", "12m",
           "-run", pattern, "./internal/gui"]
    with tempfile.TemporaryDirectory(prefix="lite-win-native-") as temp:
        env = environment(Path(temp))
        env.update(caches, GOPROXY="off", GOFLAGS="-mod=readonly", GOTOOLCHAIN="local", CGO_ENABLED="0", GOMAXPROCS="3")
        with log.open("wb") as output, (args.out / "stderr.log").open("wb") as stderr:
            done = subprocess.run(cmd, cwd=repo, env=env, stdout=output, stderr=stderr, check=False)
    summary = {"command": cmd, **results(log, tests, done.returncode)}
    data = json.dumps(summary, indent=2) + "\n"
    (args.out / "result.json").write_text(data, encoding="utf-8")
    print(data, end="")
    return {"passed": 0, "failed": 1, "incomplete": 2}[summary["status"]]


if __name__ == "__main__":
    sys.exit(main())
