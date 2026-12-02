#!/usr/bin/env python3
"""Run Go verification in an isolated home, retaining complete machine-readable logs."""
import argparse
import ctypes
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

from sandbox import ROOT, environment


def reap_adopted(keep_pid):
    if sys.platform != "linux":
        return
    # Container PID 1 may not reap orphaned fixture processes. As a
    # subreaper, this runner performs init's job, without changing tests
    # to treat an uncollected process as a passing cleanup assertion.
    for path in Path("/proc").iterdir():
        if not path.name.isdigit() or int(path.name) == keep_pid:
            continue
        try:
            fields = (path / "stat").read_text().rsplit(")", 1)[1].split()
            if int(fields[1]) == os.getpid():
                os.waitpid(int(path.name), os.WNOHANG)
        except (FileNotFoundError, ProcessLookupError, ChildProcessError):
            pass


def summarize(log):
    counts = {k: 0 for k in ("passed_tests", "skipped_tests", "passed_packages", "failed_packages")}
    failures, skipped = [], []
    with log.open() as lines:
        for line in lines:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            action, test, package = r.get("Action"), r.get("Test"), r.get("Package")
            if action == "pass":
                counts["passed_tests" if test else "passed_packages"] += 1
            elif action == "skip" and test:
                counts["skipped_tests"] += 1
                skipped.append({"package": package, "test": test})
            elif action == "fail":
                if not test:
                    counts["failed_packages"] += 1
                failures.append({"package": package, "test": test})
    return {**counts, "failures": failures, "skipped": skipped}


def run(args):
    go = Path(shutil.which(args.go) or args.go).resolve()
    caches = json.loads(subprocess.check_output([str(go), "env", "-json", "GOPATH", "GOMODCACHE", "GOCACHE"], text=True))
    report = args.report.resolve()
    report.mkdir(parents=True, exist_ok=True)
    command = [str(go), "test", "-json", "-p", str(args.parallel), "-tags", "nogui",
               "-count", str(args.count), "-timeout", "45m"]
    if args.race:
        command.append("-race")
    if args.run:
        command.extend(["-run", args.run])
    if args.overlay:
        command.extend(["-overlay", str(args.overlay.resolve())])
    command.extend(args.packages)
    if sys.platform == "linux":
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.prctl(36, 1, 0, 0, 0) != 0:  # PR_SET_CHILD_SUBREAPER
            raise OSError(ctypes.get_errno(), "could not enable fixture orphan reaping")
    try:
        with tempfile.TemporaryDirectory(prefix="magpie-lite-tests-") as temp:
            e = environment(Path(temp), catalog_off=False)
            e.update(caches)
            e.update(GOMAXPROCS=str(args.parallel), GOPROXY="off", GOFLAGS="-mod=readonly",
                     GSETTINGS_BACKEND="memory")
            if args.production_flow:
                e["MAGPIE_FLOW_BIG"] = "1"
            search = [str(go.parent)]
            bun = shutil.which(args.bun) if args.bun else shutil.which("bun")
            if args.bun and not bun:
                raise FileNotFoundError(f"the requested Bun runtime was not found: {args.bun}")
            if bun:
                e["MAGPIE_BUN"] = str(Path(bun).resolve())
                search.append(str(Path(bun).resolve().parent))
            e["PATH"] = os.pathsep.join(search + [e.get("PATH", "")])
            old_umask = os.umask(0o022)
            try:
                with (report / "tests.jsonl").open("w") as stdout, (report / "stderr.log").open("w") as stderr:
                    child = subprocess.Popen(command, cwd=ROOT, env=e, stdout=stdout, stderr=stderr)
                    try:
                        while child.poll() is None:
                            reap_adopted(child.pid)
                            time.sleep(0.05)
                        code = child.wait()
                    finally:
                        if child.poll() is None:
                            child.terminate()
                            child.wait()
                        reap_adopted(child.pid)
            finally:
                os.umask(old_umask)
        result = {"command": command, "exit_code": code, "bun": bool(bun), **summarize(report / "tests.jsonl")}
        (report / "result.json").write_text(json.dumps(result, indent=2) + "\n")
        print(json.dumps({k: v for k, v in result.items() if k not in {"command", "skipped"}}, indent=2))
        print(f"Complete test logs: {report}")
        return code
    finally:
        if sys.platform == "linux":
            libc.prctl(36, 0, 0, 0, 0)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--go", default="go")
    parser.add_argument("--bun")
    parser.add_argument("--parallel", type=int, default=4)
    parser.add_argument("--count", type=int, default=1)
    parser.add_argument("--race", action="store_true")
    parser.add_argument("--production-flow", action="store_true", help="enable upstream's real 100 MiB plugin flow cases")
    parser.add_argument("--run")
    parser.add_argument("--overlay", type=Path, help="explicit experimental Go source overlay, recorded in the report")
    parser.add_argument("--report", type=Path, default=ROOT / "dist/checks/go")
    parser.add_argument("packages", nargs="*", default=["./..."])
    args = parser.parse_args()
    if args.parallel < 1 or args.count < 1:
        parser.error("parallel and count must be positive")
    sys.exit(run(args))
