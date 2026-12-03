#!/usr/bin/env python3
"""Pair the same Windows Lite builds before and after main-window deferral."""
import argparse
import json
import os
from pathlib import Path
import platform
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--control", type=Path, required=True)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--bun", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--trials", type=int, default=3)
    args = parser.parse_args()
    if (sys.platform != "win32" or os.environ.get("GITHUB_ACTIONS") != "true"
            or os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted"):
        parser.error("requires a disposable, signed-in GitHub-hosted Windows runner")
    if not 2 <= args.trials <= 5:
        parser.error("provide two to five paired trials")

    fixture = args.repo.resolve(strict=True) / "build/lite"
    sys.path[:0] = [str(fixture / "experiments/windows-footprint"), str(fixture)]
    import benchmark as bench
    from win_resources import run
    from win32_probe import Windows

    api = Windows()
    if not api.session_of(os.getpid()):
        parser.error("Session 0 is unable to prove native resource use")
    counters = api.stats(api.current())
    if not 0 < counters["private_working_set_bytes"] <= counters["working_set_bytes"]:
        parser.error("private resident working-set counters are unavailable")

    args.out.mkdir(parents=True, exist_ok=False)
    bun = args.bun.resolve(strict=True)
    binaries = {name: path.resolve(strict=True) for name, path in (("control", args.control), ("candidate", args.candidate))}
    report = {"complete": False, "platform": platform.platform(),
              "comparison": "same Lite revision, Windows tray first-open overlay only",
              "bun": subprocess.check_output([str(bun), "--version"], text=True, timeout=15).strip(),
              "bun_sha256": bench.digest_file(bun), "binaries": {name: bench.digest_file(path) for name, path in binaries.items()},
              "counter": "SUM private resident working set over owned Windows process group", "runs": []}
    result = args.out / "result.json"

    def save():
        temp = result.with_suffix(".tmp")
        temp.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        temp.replace(result)

    try:
        if len(set(report["binaries"].values())) != 2:
            raise RuntimeError("the baseline and overlay executables need distinct payloads")
        for mode in ("tray", "app"):
            for concurrency in (5, 30):
                for trial in range(args.trials):
                    order = list(binaries) if trial % 2 == 0 else list(reversed(binaries))
                    for name in order:
                        label = f"{mode}-{concurrency}-{trial + 1}-{name}"
                        print(f"Measuring {label}", flush=True)
                        sample = run(bench, api, binaries[name], bun, args.out / label, mode, concurrency, 10)
                        report["runs"].append({"mode": mode, "variant": name, "trial": trial + 1, **sample})
                        save()
        versions = {sample["webview2_file_version"] for sample in report["runs"]}
        if len(versions) != 1:
            raise RuntimeError(f"WebView2 updated during the paired run: {sorted(versions)}")
        report["webview2_file_version"] = versions.pop()
        report["complete"] = True
    except Exception as error:
        report["error"] = str(error)
        raise
    finally:
        save()


if __name__ == "__main__":
    main()
