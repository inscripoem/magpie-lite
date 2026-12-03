#!/usr/bin/env python3
"""Prepare and run a finite native observer validation, without Magpie or a GUI."""
import argparse
import ctypes
import importlib.util
import json
import os
from pathlib import Path
import platform
import select
import signal
import statistics
import subprocess
import sys
import time

from sampler import NativeSampler, digest, require

HERE = Path(__file__).resolve().parent
PERIOD_MS = 100
REQUIRED_SOURCES = (
    "build/lite/experiments/macos-process-sampler/sampler.c",
    "build/lite/experiments/macos-process-sampler/sampler.py",
    "build/lite/experiments/macos-process-sampler/fixture.c",
    "build/lite/experiments/macos-process-sampler/worker.js",
    "build/lite/experiments/macos-process-sampler/probe.py",
    "build/lite/experiments/macos-process-sampler/test_probe.py",
    "build/lite/experiments/macos-process-sampler/test_validate.py",
    "build/lite/experiments/rust-macos-native30/run.py",
    "build/lite/experiments/rust-macos-native30/cpu_time.py",
    "build/lite/experiments/macos-footprint/compare.py",
    "build/lite/benchmark.py", "build/lite/native_fixture.py", "build/lite/sandbox.py",
)


def save(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def verify_sources(repo, pins):
    require(set(pins["sources"]) == set(REQUIRED_SOURCES), "native probe source inventory differs")
    for relative, expected in pins["sources"].items():
        path = repo / relative
        require(not Path(relative).is_absolute() and ".." not in Path(relative).parts
                and path.resolve(strict=True).is_relative_to(repo), "source input leaves the checkout")
        require(digest(path) == expected, "source input changed: " + relative)


def validate_ready(row, pid, controller, bun_count):
    require(row["type"] == "ready" and row["pid"] == pid and row["ppid"] == controller and row["born"] > 0,
            "native fixture root identity differs")
    children = row["children"]
    require(len(children) == bun_count + 1 and sum(c["kind"] == "bun" for c in children) == bun_count
            and sum(c["kind"] == "worker" for c in children) == 1, "native fixture child roster differs")
    pids = [pid, controller, *[c["pid"] for c in children]]
    require(all(type(p) is int and p > 0 for p in pids) and len(set(pids)) == len(pids)
            and all(type(c["born"]) is int and c["born"] > 0 for c in children), "duplicate or unknown fixture child identity")


def expected_failure(observer, allowed, *, preserved=None):
    require(observer.process is not None and observer.process.poll() == 2 and observer.report is None,
            "rejection did not come from the native observer")
    stderr = Path(str(observer.out) + ".stderr").read_text()
    require(any("native sampler: " + reason + " (errno " in stderr for reason in allowed), "native rejection reason differs")
    control = json.loads(Path(str(observer.out) + ".control.json").read_bytes())
    require(control["validated_report"] is None and control["failure_type"] is not None, "rejection published a trusted summary")
    if preserved is not None:
        require(observer.out.read_bytes() == preserved, "an existing output file changed")
    elif observer.out.exists():
        require(not any(json.loads(line).get("type") == "complete" for line in observer.out.read_bytes().splitlines()),
                "rejection unexpectedly produced a complete trace")
    return {"native_exit": 2, "trusted_summary": False, "reason": stderr.strip()}


def environment(home):
    home.mkdir(mode=0o700)
    return {"PATH": "/usr/bin:/bin", "HOME": str(home), "XDG_CONFIG_HOME": str(home / "config"),
            "XDG_CACHE_HOME": str(home / "cache"), "LANG": "C", "LC_ALL": "C", "DO_NOT_TRACK": "1"}


class Trees:
    def __init__(self, fixture, bun, folder, native, bun_count=1):
        self.fixture, self.bun, self.folder, self.native = fixture, bun, folder, native
        self.roots, self.processes, self.handles, self.pending, self.finished = [], [], [], {}, {}
        self.bun_count = bun_count

    def line(self, process):
        pending = self.pending.get(process.pid, b"")
        deadline = time.monotonic() + 8
        while b"\n" not in pending:
            left = deadline - time.monotonic()
            require(left > 0 and select.select([process.stdout], [], [], left)[0], "fixture control response timed out")
            data = os.read(process.stdout.fileno(), 4096)
            require(data and len(pending) + len(data) <= 4096, "fixture control response is missing or oversized")
            pending += data
        line, self.pending[process.pid] = pending.split(b"\n", 1)
        return json.loads(line)

    def start(self):
        for index, buns in enumerate((self.bun_count, 0)):
            log = (self.folder / f"root-{index}.stderr").open("xb")
            self.handles.append(log)
            process = subprocess.Popen([str(self.fixture), "root", str(self.bun), str(HERE / "worker.js"), str(buns), "1"],
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log, bufsize=0,
                                       env=environment(self.folder / f"home-{index}"))
            self.processes.append(process)
            ready = self.line(process)
            validate_ready(ready, process.pid, os.getpid(), buns)
            self.roots.append(ready)
            save(self.folder / f"root-{index}-ready.json", ready)
        return self

    def declarations(self):
        return [dict(role=role, pid=row["pid"], born=row["born"], image=str(self.fixture), sha256=digest(self.fixture))
                for role, row in zip(("rust", "tk_python"), self.roots)]

    def expected_pids(self):
        return {pid for root in self.roots for pid in (root["pid"], *[c["pid"] for c in root["children"]])}

    def stop(self, index):
        if index in self.finished:
            return self.finished[index]
        process = self.processes[index]
        require(process.stdin.write(b"stop\n") == 5, "fixture stop command was incomplete")
        row = self.line(process)
        require(process.wait(timeout=3) == 0 and row["type"] == "stopped" and row["forced"] is False,
                "fixture needed forced cleanup")
        require(set(row["reaped"]) == {c["pid"] for c in self.roots[index]["children"]}, "fixture did not reap its complete child roster")
        self.finished[index] = row
        return row

    def emergency_children(self, index):
        # This is only a final cleanup of declared identities, and always fails the case.
        if index >= len(self.roots):
            return []
        reader = self.native.Reader()
        killed = []
        for child in self.roots[index]["children"]:
            usage = self.native.Rusage()
            if reader.proc.proc_pid_rusage(child["pid"], 0, ctypes.byref(usage)):
                require(ctypes.get_errno() == 3, "remaining child identity is unknown")
                continue
            if usage.born != child["born"] or usage.exited:
                continue
            image = ctypes.create_string_buffer(4096)
            require(reader.proc.proc_pidpath(child["pid"], image, len(image)) > 0, "remaining child executable is unknown")
            actual = Path(os.fsdecode(image.value)).resolve(strict=True)
            expected = self.bun if child["kind"] == "bun" else self.fixture
            require(actual == expected, "remaining child executable changed")
            os.kill(child["pid"], signal.SIGKILL)
            killed.append(child["pid"])
        return killed

    def close(self):
        result = {"passed": True, "roots": []}
        for index, process in enumerate(self.processes):
            try:
                result["roots"].append(self.stop(index))
            except Exception as error:
                result["passed"] = False
                row = {"pid": process.pid, "error": type(error).__name__}
                if process.poll() is None:
                    process.terminate()
                    try: process.wait(timeout=8)
                    except subprocess.TimeoutExpired:
                        process.kill(); process.wait(timeout=3)
                try: row["emergency_child_kills"] = self.emergency_children(index)
                except Exception as unknown: row["cleanup_unknown"] = str(unknown)
                result["roots"].append(row)
            finally:
                process.stdin.close(); process.stdout.close()
        for handle in self.handles:
            handle.close()
        save(self.folder / "cleanup.json", result)
        return result


def quality(rows, native=False):
    if native:
        if not rows or rows[0].get("type") != "header": return {"complete": False}
        ratio = rows[0]["timebase_numer"] / rows[0]["timebase_denom"]
        points = [row["end_mach"] * ratio for row in rows if row.get("type") == "sample"]
        missed = rows[-1].get("missed_deadlines_total") if rows[-1].get("type") == "complete" else None
    else:
        points, missed = [row["time_ms"] * 1e6 for row in rows], None
    gaps = [b - a for a, b in zip(points, points[1:])]
    return {"observations": len(points), "median_end_gap_ns": statistics.median(gaps) if gaps else None,
            "maximum_end_gap_ns": max(gaps) if gaps else None, "raw_missed_deadlines": missed,
            "scope": "cadence diagnostics only; not application resource totals"}


def observer_case(name, folder, helper, fixture, bun, native, threaded, clock, *, rejection=None):
    folder.mkdir(mode=0o700)
    state = {"case": name, "passed": False, "scope": "synthetic C fixture roots and a real idle Bun; no Magpie, GUI, providers or model requests"}
    trees = Trees(fixture, bun, folder, native, 2 if rejection == "second-bun" else 1)
    observer = old = None
    try:
        trees.start()
        roots = trees.declarations()
        if rejection == "birth": roots[0]["born"] += 1
        if rejection == "image":
            wrong = Path("/usr/bin/true").resolve(strict=True)
            roots[1].update(image=str(wrong), sha256=digest(wrong))
        if rejection == "nonchild":
            child = next(c for c in trees.roots[0]["children"] if c["kind"] == "worker")
            roots[0].update(pid=child["pid"], born=child["born"])
        out = folder / "native.jsonl"
        preserved = b"existing independent fixture output\n" if rejection == "existing-output" else None
        if preserved is not None: out.write_bytes(preserved)
        observer = NativeSampler(helper, digest(helper), roots, dict(image=str(bun), sha256=digest(bun)), out,
                                 period_ms=PERIOD_MS, max_samples=200)
        try:
            with observer:
                if rejection in ("root-exit", "control-eof"):
                    time.sleep(.25)
                    if rejection == "root-exit": trees.stop(1)
                    else: observer.process.stdin.close()
                    deadline = time.monotonic() + 3
                    while observer.process.poll() is None and time.monotonic() < deadline: time.sleep(.01)
                    require(observer.process.poll() == 2, "native observer did not reject the lost process/control channel")
                elif rejection is None:
                    footprints = threaded.Footprints(native, {r["role"]: r["pid"] for r in roots},
                                                    {"rust": fixture, "tk_python": fixture, "bun": bun}, clock)
                    require(footprints.roots == {r["role"]: (r["pid"], r["born"]) for r in roots}, "C/ctypes birth records differ")
                    old = threaded.Sampler(footprints)
                    old.__enter__()
                    try:
                        time.sleep(1.5)
                        observer.mark("load"); old.phase = "load"
                        original = sys.getswitchinterval()
                        cpu_start, wall_start, iterations = time.process_time_ns(), time.monotonic_ns(), 0
                        try:
                            if name == "gil":
                                sys.setswitchinterval(.4)
                                while time.process_time_ns() - cpu_start < 1_200_000_000: iterations += 1
                            else: time.sleep(1.5)
                        finally: sys.setswitchinterval(original)
                        state["controller_window"] = {"cpu_ns": time.process_time_ns() - cpu_start, "wall_ns": time.monotonic_ns() - wall_start,
                                                      "iterations": iterations, "original_switch_interval": original,
                                                      "restored_switch_interval": sys.getswitchinterval(), "gil_switch_interval": .4 if name == "gil" else None}
                        observer.mark("rest"); old.phase = "rest"; time.sleep(.3)
                    finally:
                        old.stop.set(); old.thread.join(timeout=5)
                        require(not old.thread.is_alive() and old.failure is None, "original threaded observer did not finish cleanly")
                # Startup rejection cases must fail before this point.
                else: raise AssertionError("native observer accepted the invalid declaration")
        except ValueError:
            if rejection is None: raise
            reasons = {
                "birth": ["an application root differs from its declared birth or executable"],
                "image": ["an application root differs from its declared birth or executable"],
                "nonchild": ["an application root is not the controller's own direct child"],
                "second-bun": ["the sample must contain exactly one real Bun image"],
                "control-eof": ["controller control pipe failed"],
                "root-exit": ["an owned process is not live or its usage is unavailable", "an owned executable path is unknown",
                              "child enumeration failed; zero is not a known empty list", "an application root is not the controller's own direct child",
                              "application membership changed while reading a sample"],
                "existing-output": ["output must be a new private file"],
            }
            state["rejection"] = expected_failure(observer, reasons[rejection], preserved=preserved)
        if rejection is None:
            require(observer.report is not None and observer.report["missed_deadlines"] == 0, "native cadence did not validate")
            records = [json.loads(line) for line in out.read_bytes().splitlines()]
            expected = trees.expected_pids()
            require(all({p["pid"] for p in row["processes"]} == expected for row in records if row.get("type") == "sample"),
                    "native observer did not include the full known fixture trees")
            require(old.rows and all({p["pid"] for p in row["processes"]} == expected for row in old.rows), "threaded observer lost a declared process")
            state["native_validated"] = observer.report
        state["passed"] = True
    except Exception as error:
        state["error"] = {"type": type(error).__name__, "message": str(error)}
    finally:
        if old is not None:
            save(folder / "threaded-samples.json", old.rows)
            state["threaded_cadence"] = quality(old.rows)
        if observer is not None and observer.out.exists() and preserved is None:
            try: state["native_cadence_diagnostic"] = quality([json.loads(line) for line in observer.out.read_bytes().splitlines()], native=True)
            except (ValueError, KeyError): state["native_cadence_diagnostic"] = {"complete": False}
        cleanup = trees.close()
        state["passed"] = state["passed"] and cleanup["passed"]
        save(folder / "result.json", state)
    return state


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--bun", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    if sys.platform != "darwin" or os.getuid() == 0: parser.error("run this probe on native macOS as an ordinary user")
    args.repo, args.bun, args.out = args.repo.resolve(strict=True), args.bun.resolve(strict=True), args.out.resolve()
    require(not args.out.exists(), "use a new output directory")
    args.out.mkdir(parents=True, mode=0o700)
    report = {"complete": False, "scope": "sampler SDK/identity/cadence smoke tests only; no Magpie application resource benchmark", "cases": []}
    try:
        pins = json.loads((HERE / "probe-inputs.json").read_bytes())
        verify_sources(args.repo, pins)
        require(platform.machine() == pins["architecture"] and digest(args.bun) == pins["bun_sha256"], "the reviewed macOS Bun architecture/image differs")
        version = subprocess.check_output([str(args.bun), "--version"], env=environment(args.out / "version-home"), text=True, timeout=10).strip()
        require(version == pins["bun_version"], "the Bun version differs")
        report.update(head=subprocess.check_output(["git", "-C", str(args.repo), "rev-parse", "HEAD"], text=True).strip(),
                      pins=pins, pins_sha256=digest(HERE / "probe-inputs.json"), bun_sha256=digest(args.bun), bun_version=version,
                      platform=platform.platform(), architecture=platform.machine(), python=sys.version)
        compiler = subprocess.check_output(["xcrun", "--find", "clang"], text=True).strip()
        sdk = subprocess.check_output(["xcrun", "--show-sdk-path"], text=True).strip()
        report["toolchain"] = {"clang": compiler, "clang_version": subprocess.check_output([compiler, "--version"], text=True).strip(),
                               "sdk": sdk, "sdk_version": subprocess.check_output(["xcrun", "--show-sdk-version"], text=True).strip()}
        binaries = {}
        for name in ("sampler", "fixture"):
            binary = args.out / name
            command = [compiler, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-isysroot", sdk, str(HERE / (name + ".c")), "-lproc", "-o", str(binary)]
            build = subprocess.run(command, capture_output=True, text=True, timeout=60)
            (args.out / (name + "-build.log")).write_text(build.stdout + build.stderr)
            require(build.returncode == 0, name + " SDK build failed")
            binaries[name] = binary
            report.setdefault("builds", {})[name] = {"command": command, "source_sha256": digest(HERE / (name + ".c")), "binary_sha256": digest(binary)}
        save(args.out / "build.json", report)
        sys.path.insert(0, str(args.repo / "build/lite"))
        native = load("observer_native_reference", args.repo / "build/lite/experiments/macos-footprint/compare.py")
        threaded = load("observer_thread_reference", args.repo / "build/lite/experiments/rust-macos-native30/run.py")
        clock = load("observer_cpu_reference", args.repo / "build/lite/experiments/rust-macos-native30/cpu_time.py").Clock(native)
        report["cpu_calibration"] = clock.calibrate()
        require(report["cpu_calibration"]["valid"], "native Mach CPU units did not validate")
        for name in ("idle", "gil"):
            report["cases"].append(observer_case(name, args.out / name, binaries["sampler"], binaries["fixture"], args.bun, native, threaded, clock))
        for rejection in ("birth", "image", "nonchild", "second-bun", "root-exit", "control-eof", "existing-output"):
            report["cases"].append(observer_case(rejection, args.out / rejection, binaries["sampler"], binaries["fixture"], args.bun, native, threaded, clock, rejection=rejection))
        require(all(case["passed"] for case in report["cases"]), "one or more native probes failed; raw/diagnostic data retained")
        report["complete"] = True
    except Exception as error:
        report["error"] = {"type": type(error).__name__, "message": str(error)}
        raise
    finally:
        save(args.out / "summary.json", report)


if __name__ == "__main__":
    main()
