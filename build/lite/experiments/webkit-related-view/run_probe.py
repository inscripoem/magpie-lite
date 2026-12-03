#!/usr/bin/env python3
"""Exercise the related-view API in an isolated Xvfb/D-Bus Linux session."""

import argparse
from pathlib import Path
import json
import os
import signal
import statistics
import subprocess
import tempfile
import time

from benchmark import snapshot
from sandbox import environment


def run(binary, output, variant, first):
    log_path = output / f"{variant}-{first}.log"
    second = "main" if first == "panel" else "panel"
    report = {"variant": variant, "first": first, "phases": {}}
    with tempfile.TemporaryDirectory(prefix="lite-related-") as home, log_path.open("wb") as log:
        env = environment(Path(home))
        for key in ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS"):
            env[key] = os.environ[key]
        env.update(GSETTINGS_BACKEND="memory", LC_ALL="C.UTF-8", WEBKIT_DISABLE_COMPOSITING_MODE="1")
        with subprocess.Popen([binary, variant, first], env=env, stdin=subprocess.PIPE,
                              stdout=log, stderr=log, encoding="utf-8", start_new_session=True) as child:
            cursor = 0

            def lines():
                return log_path.read_text(encoding="utf-8", errors="replace").splitlines()

            def wait_for(expected):
                nonlocal cursor
                deadline = time.monotonic() + 20
                while time.monotonic() < deadline:
                    observed = lines()
                    if expected in observed[cursor:]:
                        cursor = observed.index(expected, cursor) + 1
                        return
                    if child.poll() is not None:
                        break
                    time.sleep(.05)
                raise RuntimeError(f"{variant} {first}: expected {expected!r}. See {log_path}")

            def send(command):
                if child.poll() is not None:
                    raise RuntimeError(f"probe exited before {command!r}. See {log_path}")
                child.stdin.write(command + "\n")
                child.stdin.flush()

            def pane_ipc(pane, generation, draft="seed"):
                wait_for(f"ipc {pane} {generation} {pane} {generation} {draft}")

            def measure(name):
                samples = []
                for _ in range(10):
                    if child.poll() is not None:
                        raise RuntimeError(f"probe exited during measurement. See {log_path}")
                    processes = snapshot(child.pid)
                    if not processes:
                        raise RuntimeError("no live fixture processes were measured")
                    renderers = [proc for proc in processes if proc["name"].startswith("WebKitWebProces")]
                    samples.append({
                        "pss_bytes": sum(proc["pss_bytes"] for proc in processes),
                        "renderers": [{"pid": proc["pid"], "pss_bytes": proc["pss_bytes"]} for proc in renderers],
                    })
                    time.sleep(.1)
                if not all(sample["renderers"] for sample in samples):
                    raise RuntimeError("WebKit renderers were not measured")
                report["phases"][name] = {
                    "median_pss_bytes": statistics.median(sample["pss_bytes"] for sample in samples),
                    "renderer_counts": sorted({len(sample["renderers"]) for sample in samples}),
                    "samples": samples,
                }

            try:
                pane_ipc(first, 1)
                measure("one_window")
                send(f"make-{second}")
                wait_for(f"created {second} 1 " + (first if variant == "related" else "none"))
                pane_ipc(second, 1)
                measure("two_windows")

                for pane in (first, second):
                    send(f"set-{pane}-draft")
                    pane_ipc(pane, 1, f"{pane}-kept")
                    send(f"reopen-{pane}")
                    pane_ipc(pane, 1, f"{pane}-kept")

                send(f"close-{first}")
                wait_for(f"finalized {first}")
                send(f"reopen-{second}")
                pane_ipc(second, 1, f"{second}-kept")
                send(f"make-{first}")
                wait_for(f"created {first} 2 " + (second if variant == "related" else "none"))
                pane_ipc(first, 2)
                measure("recreated_window")

                send("make-remote")
                wait_for("created remote 1 none")
                pane_ipc("remote", 1)
                measure("separate_remote_window")

                send("terminate-panel")
                panel_generation = 2 if first == "panel" else 1
                wait_for(f"terminated panel {panel_generation} 2")
                time.sleep(.5)
                report["terminated_windows"] = [line for line in lines() if line.startswith("terminated ")]
                if any(line.startswith("terminated remote ") for line in report["terminated_windows"]):
                    raise RuntimeError("terminating an internal renderer ended the remote renderer")
                report["main_terminated_with_panel"] = any(
                    line.startswith("terminated main ") for line in report["terminated_windows"]
                )
                if not report["main_terminated_with_panel"]:
                    main_generation = 2 if first == "main" else 1
                    send("reopen-main")
                    pane_ipc("main", main_generation, "seed" if first == "main" else "main-kept")
                send("quit")
                if child.wait(timeout=10):
                    raise RuntimeError(f"probe failed during shutdown. See {log_path}")
                report["webkit"] = next(line.split(" ", 1)[1] for line in lines() if line.startswith("webkit "))
            finally:
                if child.poll() is None:
                    os.killpg(child.pid, signal.SIGKILL)
                    child.wait(timeout=10)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True)
    runs = []
    for first, variants in (("panel", ("separate", "related")), ("main", ("related", "separate"))):
        for variant in variants:
            report = run(args.binary.resolve(), args.output, variant, first)
            runs.append(report)
            statuses = {name: {
                "renderers": data["renderer_counts"], "MiB PSS": round(data["median_pss_bytes"] / 2**20, 2),
            } for name, data in report["phases"].items()}
            print(variant, first, statuses, report["terminated_windows"], flush=True)
            (args.output / "report.json").write_text(json.dumps(runs, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
