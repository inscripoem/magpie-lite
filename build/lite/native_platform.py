#!/usr/bin/env python3
"""Run focused upstream AppKit or WebView2 tests and verify that they actually ran."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile

from sandbox import ROOT, environment


PACKAGE = "github.com/yetone/magpie/internal/gui"
REQUIRED = {
    "darwin": (
        "TestPanelMadeAhead",
        "TestPanelCloseHidesIt",
        "TestClosingWindowMarksPageOutOfSight",
        "TestPanelHiddenByWailsMarksPageOutOfSight",
        "TestPluginPageLoadsItsFilesInTheWindow",
    ),
    "win32": (
        "TestRestartWaitsForTheOldWebView",
        "TestRestartWaitsForTheOldWebView/quick",
        "TestRestartWaitsForTheOldWebView/slow",
        "TestRestartMinimisedComesBackMinimised",
        "TestRestartMinimisedComesBackMinimised/minimised",
        "TestRestartMinimisedComesBackMinimised/minimised-maximised",
        "TestRestartMinimisedComesBackMinimised/shown",
    ),
}


def results(log, required, exit_code):
    package_outcome = "missing"
    tests = {}
    output = {}
    with log.open(encoding="utf-8") as stream:
        for line in stream:
            event = json.loads(line)
            if event.get("Package") != PACKAGE:
                continue
            name, action = event.get("Test"), event["Action"]
            if action == "output":
                output.setdefault(name, []).append(event["Output"].rstrip())
            elif action in ("pass", "fail", "skip"):
                if name:
                    tests[name] = {"status": action, "seconds": event.get("Elapsed")}
                else:
                    package_outcome = action

    for name in required:
        tests.setdefault(name, {"status": "missing"})
    for name, result in tests.items():
        if result["status"] in ("fail", "skip"):
            result["output"] = output.get(name, [])[-40:]
    if exit_code or package_outcome == "fail" or any(r["status"] == "fail" for r in tests.values()):
        status = "failed"
    elif package_outcome != "pass" or any(r["status"] != "pass" for r in tests.values()):
        status = "incomplete"
    else:
        status = "passed"
    return {"status": status, "package_status": package_outcome, "go_exit_code": exit_code,
            "tests": tests, "package_output": output.get(None, [])[-40:]}


def run(go, source, report):
    required = REQUIRED[sys.platform]
    top_level = [name for name in required if "/" not in name]
    command = [str(go), "test", "-json", "-tags", "production,grpcnotrace",
               "-p", "3", "-parallel", "1", "-count", "1", "-timeout", "12m",
               "-run", "^(" + "|".join(top_level) + ")$", "./internal/gui"]
    result = {"platform": platform.platform(), "arch": platform.machine(), "command": command}
    log = report / "tests.jsonl"
    try:
        result["commit"] = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=source, encoding="utf-8").strip()
        delta = subprocess.check_output(["git", "diff", "--binary", "--no-ext-diff", "HEAD"], cwd=source)
        if delta:
            result["source_diff_sha256"] = hashlib.sha256(delta).hexdigest()
        go_env = json.loads(subprocess.check_output([str(go), "env", "-json", "GOVERSION", "GOPATH",
                                                    "GOMODCACHE", "GOCACHE"], cwd=source, encoding="utf-8"))
        result["go_version"] = go_env.pop("GOVERSION")
        with tempfile.TemporaryDirectory(prefix="magpie-lite-native-") as temp:
            env = environment(Path(temp))
            env.update(go_env, GOTOOLCHAIN="local", GOPROXY="off", GOFLAGS="-mod=readonly", GOMAXPROCS="3")
            if sys.platform == "darwin":
                env.update(CGO_ENABLED="1", CGO_CFLAGS="-mmacosx-version-min=12.0",
                           CGO_LDFLAGS="-mmacosx-version-min=12.0", CFFIXED_USER_HOME=temp)
            else:
                env["CGO_ENABLED"] = "0"
            old_umask = os.umask(0o022)
            try:
                with log.open("w", encoding="utf-8") as stdout, (report / "stderr.log").open("w", encoding="utf-8") as stderr:
                    completed = subprocess.run(command, cwd=source, env=env, stdout=stdout, stderr=stderr)
            finally:
                os.umask(old_umask)
        result.update(results(log, required, completed.returncode))
        if completed.returncode:
            result["stderr"] = (report / "stderr.log").read_text(encoding="utf-8", errors="replace").splitlines()[-40:]
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        result.update(status="failed", error=str(error))
    data = json.dumps(result, indent=2) + "\n"
    (report / "result.json").write_text(data, encoding="utf-8")
    print(data, end="")
    return {"passed": 0, "failed": 1, "incomplete": 2}[result["status"]]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--go", default="go")
    parser.add_argument("--source", type=Path, default=ROOT, help="Git checkout to test")
    parser.add_argument("--report", type=Path, default=ROOT / "dist/checks/native-platform")
    args = parser.parse_args()
    if sys.platform not in REQUIRED:
        parser.error("run on macOS or Windows in a desktop session")
    report = args.report.resolve()
    report.mkdir(parents=True, exist_ok=True)
    sys.exit(run(Path(shutil.which(args.go) or args.go).resolve(), args.source.resolve(), report))
