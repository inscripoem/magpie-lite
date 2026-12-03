"""Experimental native observer; import from the Python process owning both roots."""
from hashlib import file_digest
import json
import os
from pathlib import Path
import select
import statistics
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    with Path(path).open("rb") as source:
        return file_digest(source, "sha256").hexdigest()


def validate(path, *, clock_sync, markers):
    """Reject incomplete observations, lost deadlines, and unknown identities."""
    raw = Path(path).read_bytes()
    require(raw.endswith(b"\n"), "the native report is truncated")
    rows = [json.loads(line) for line in raw.splitlines()]
    require(len(rows) >= 3 and rows[0].get("type") == "header" and rows[-1].get("type") == "complete",
            "the native report has no complete header/sample/footer sequence")
    header, footer, samples = rows[0], rows[-1], rows[1:-1]
    require(header["version"] == 1 and samples and len(samples) == footer["samples"], "native sample count differs")
    numer, denom = header["timebase_numer"], header["timebase_denom"]
    require(type(numer) is int and type(denom) is int and numer > 0 and denom > 0, "invalid native timebase")
    require(type(header["period_ms"]) is int and 10 <= header["period_ms"] <= 1000
            and header["period_mach"] == (header["period_ms"] * 1_000_000 * denom + numer - 1) // numer,
            "native period does not match its timebase")
    require(type(header["max_samples"]) is int and 1 <= len(samples) <= header["max_samples"] <= 10000,
            "native sample bound differs")
    ns = lambda ticks: ticks * numer // denom
    require(len(clock_sync) == 3, "three actual native clock round trips are required")
    for i, clock in enumerate(clock_sync):
        require(clock["nonce"] == i and clock["numer"] == numer and clock["denom"] == denom
                and clock["before_ns"] <= ns(clock["mach"]) <= clock["after_ns"], "Mach/Python clocks did not agree")
    roots = header["roots"]
    require([r["role"] for r in roots] == ["rust", "tk_python"] and roots[0]["pid"] != roots[1]["pid"], "invalid native roots")
    image = lambda row: (row["device"], row["inode"])
    excluded = {header["helper_pid"], header["controller_pid"]}
    require(len(excluded) == 2 and not excluded & {r["pid"] for r in roots}, "observer/controller overlaps an application root")
    identities, cpu = {}, {}
    missed = 0
    for seq, sample in enumerate(samples):
        require(sample.get("type") == "sample" and sample["seq"] == seq, "lost or non-sample record")
        times = [sample[k] for k in ("deadline_mach", "begin_mach", "read_begin_mach", "read_end_mach", "end_mach")]
        require(all(type(t) is int and t >= 0 for t in times) and times == sorted(times), "invalid native observation times")
        require(sample["missed_deadlines"] == (times[1] - times[0]) // header["period_mach"], "deadline accounting differs")
        if seq:
            previous = samples[seq - 1]
            require(times[0] == previous["deadline_mach"] + (previous["missed_deadlines"] + 1) * header["period_mach"]
                    and times[1] >= previous["end_mach"], "native cadence is inconsistent")
        missed += sample["missed_deadlines"]
        processes = sample["processes"]
        pids = [p["pid"] for p in processes]
        require(3 <= len(pids) <= 128 and len(set(pids)) == len(pids) and not excluded & set(pids), "native application PID sets overlap")
        by_pid = {p["pid"]: p for p in processes}
        found, buns = set(), 0
        for p in processes:
            require(p["owner"] in (0, 1) and p["born"] > 0 and p["footprint"] > 0 and p["resident"] >= 0, "invalid process usage")
            owner = roots[p["owner"]]
            if p["pid"] == owner["pid"]:
                require(p["ppid"] == header["controller_pid"] and p["role"] == owner["role"]
                        and p["born"] == owner["born"] and image(p) == image(owner), "native root identity differs")
                found.add(p["owner"])
            elif image(p) == image(header["bun"]):
                require(p["owner"] == 0 and p["role"] == "bun", "Bun is outside the Rust tree")
                buns += 1
            else:
                require(p["role"] == owner["role"] + "_child", "unknown descendant attribution")
            visited, ancestor = set(), p
            while ancestor["pid"] != owner["pid"]:
                require(ancestor["pid"] not in visited and ancestor["ppid"] in by_pid, "unknown or cyclic descendant ancestry")
                visited.add(ancestor["pid"])
                ancestor = by_pid[ancestor["ppid"]]
                require(ancestor["owner"] == p["owner"], "descendant ancestry crosses application roots")
            identity = (p["born"], *image(p))
            require(identities.setdefault(p["pid"], identity) == identity, "a native PID changed birth or executable")
            counter = (p["user_mach"], p["system_mach"])
            require(all(type(c) is int and c >= 0 for c in counter)
                    and all(a <= b for a, b in zip(cpu.get(p["pid"], counter), counter)), "CPU counters moved backwards")
            cpu[p["pid"]] = counter
        require(found == {0, 1} and buns == 1, "native sample lost a root or the unique Bun")
        require(sample["physical_footprint_bytes"] == sum(p["footprint"] for p in processes)
                and sample["resident_bytes"] == sum(p["resident"] for p in processes), "native process sums differ")
    require(footer["stop_mach"] >= samples[-1]["end_mach"] and missed == footer["missed_deadlines_total"], "native completion counters differ")
    require(missed == 0, "requested sample deadlines were missed; preserve raw records as diagnostic data only")
    require(tuple(m["phase"] for m in markers) in (("idle", "stopped"), ("idle", "load", "stopped"), ("idle", "load", "rest", "stopped"))
            and all(a["ns"] <= b["ns"] for a, b in zip(markers, markers[1:])), "phase markers are incomplete")
    require(markers[0]["ns"] <= ns(samples[0]["begin_mach"])
            and markers[-1]["ns"] <= ns(footer["stop_mach"]), "phase markers leave the native time window")
    gaps = [ns(b["begin_mach"]) - ns(a["begin_mach"]) for a, b in zip(samples, samples[1:])]
    phases = {}
    for start, end in zip(markers, markers[1:]):
        overlapping = [s for s in samples if ns(s["end_mach"]) >= start["ns"] and ns(s["begin_mach"]) <= end["ns"]]
        if overlapping:
            phases[start["phase"]] = {"samples": len(overlapping), "peak_footprint_bytes": max(s["physical_footprint_bytes"] for s in overlapping)}
    return {"complete": True, "samples": len(samples), "sampled_peak_footprint_bytes": max(s["physical_footprint_bytes"] for s in samples),
            "median_gap_ns": statistics.median(gaps) if gaps else None, "maximum_gap_ns": max(gaps) if gaps else None,
            "missed_deadlines": missed, "phases_including_boundary_samples": phases,
            "helper_max_observed_footprint_bytes": max(s["helper_footprint_bytes"] for s in samples),
            "helper_user_cpu_before_footer_s": footer["helper_user_cpu_before_footer_s"],
            "helper_system_cpu_before_footer_s": footer["helper_system_cpu_before_footer_s"], "report_sha256": digest(path)}


class NativeSampler:
    """Own a single observer child. The application roots remain caller-owned."""
    def __init__(self, helper, helper_sha256, roots, bun, out, *, period_ms=100, max_samples=1000):
        require(sys.platform == "darwin" and os.getuid() != 0, "native macOS and an ordinary user are required")
        self.helper, self.out = Path(helper).resolve(strict=True), Path(out).resolve()
        require(digest(self.helper) == helper_sha256, "the sampler executable digest differs")
        require([r["role"] for r in roots] == ["rust", "tk_python"], "the two declared roots must be ordered")
        self.roots, self.bun = [dict(root) for root in roots], dict(bun)
        for declared in [*self.roots, self.bun]:
            path = Path(declared["image"]).resolve(strict=True)
            require(str(path) == declared["image"] and digest(path) == declared["sha256"], "a declared executable digest differs")
            stat = path.stat()
            declared.update(device=stat.st_dev, inode=stat.st_ino)
        require(type(period_ms) is int and 10 <= period_ms <= 1000 and type(max_samples) is int and 1 <= max_samples <= 10000,
                "observer limits are invalid")
        self.period_ms, self.max_samples = period_ms, max_samples
        self.clock_sync, self.markers, self.pending = [], [], b""
        self.process = self.stderr = None
        self.report = None

    def _line(self):
        deadline = time.monotonic() + 5
        while b"\n" not in self.pending:
            left = deadline - time.monotonic()
            require(left > 0 and select.select([self.process.stdout], [], [], left)[0], "native control response timed out")
            part = os.read(self.process.stdout.fileno(), 4096)
            require(part and len(self.pending) + len(part) <= 4096, "native control response is missing or oversized")
            self.pending += part
        line, self.pending = self.pending.split(b"\n", 1)
        return line.decode("ascii")

    def _command(self, command):
        data = command.encode("ascii") + b"\n"
        require(self.process.stdin.write(data) == len(data), "native control command was not written completely")

    def _control(self, failure=None):
        fd = os.open(str(self.out) + ".control.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as target:
            target.write(json.dumps({"clock_sync": self.clock_sync, "phase_markers": self.markers,
                                     "started_mach": getattr(self, "started_mach", None),
                                     "failure_type": failure, "validated_report": self.report}, indent=2) + "\n")

    def mark(self, phase):
        require(self.process is not None and self.process.poll() is None, "the native observer is not running")
        require(phase in ("idle", "load", "rest", "stopped") and phase not in {m["phase"] for m in self.markers}, "invalid or repeated phase")
        self.markers.append({"phase": phase, "ns": time.monotonic_ns()})

    def __enter__(self):
        require(self.process is None and self.report is None and not self.markers, "each observer is single-use")
        try:
            inputs = {"helper": str(self.helper), "helper_sha256": digest(self.helper),
                      "reviewed_source_sha256": {name: digest(HERE / name) for name in ("sampler.c", "sampler.py")},
                      "controller_python": sys.version, "controller_executable": sys.executable,
                      "monotonic_implementation": time.get_clock_info("monotonic").implementation,
                      "kernel": os.uname().release, "architecture": os.uname().machine,
                      "controller_pid": os.getpid(), "roots": self.roots, "bun": self.bun,
                      "period_ms": self.period_ms, "max_samples": self.max_samples}
            fd = os.open(str(self.out) + ".inputs.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w") as target:
                target.write(json.dumps(inputs, indent=2) + "\n")
            fd = os.open(str(self.out) + ".stderr", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            self.stderr = os.fdopen(fd, "wb")
            args = [str(self.helper), str(self.out), str(self.period_ms), str(self.max_samples), str(os.getpid())]
            for root in self.roots:
                args += [str(root["pid"]), str(root["born"]), root["image"]]
            args += [self.bun["image"]]
            self.process = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.stderr,
                                            bufsize=0, env={"PATH": "/usr/bin:/bin", "LANG": "C", "LC_ALL": "C"})
            require(self._line() == "ready", "the native observer did not initialize")
            for nonce in range(3):
                before = time.monotonic_ns()
                self._command(f"clock {nonce}")
                line = self._line().split()
                after = time.monotonic_ns()
                require(len(line) == 5 and line[:2] == ["clock", str(nonce)], "native clock response differs")
                mach, numer, denom = map(int, line[2:])
                require(numer > 0 and denom > 0 and before <= mach * numer // denom <= after, "native/Python monotonic clocks differ")
                self.clock_sync.append(dict(nonce=nonce, before_ns=before, after_ns=after, mach=mach, numer=numer, denom=denom))
            self.mark("idle")
            before_start = time.monotonic_ns()
            self._command("start")
            started = self._line().split()
            after_start = time.monotonic_ns()
            require(len(started) == 2 and started[0] == "started", "the native observer did not persist its first sample")
            self.started_mach = int(started[1])
            require(before_start <= self.started_mach * numer // denom <= after_start, "native start left the synchronized clock bracket")
            return self
        except BaseException as error:
            try: self._control(type(error).__name__)
            finally: self._close()
            raise

    def _close(self):
        if self.process is not None:
            if self.process.stdin is not None:
                self.process.stdin.close()
            if self.process.poll() is None:
                self.process.terminate()
                try: self.process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait(timeout=2)
            if self.process.stdout is not None:
                self.process.stdout.close()
        if self.stderr is not None:
            self.stderr.close()

    def __exit__(self, kind, error, _traceback):
        failure = type(error).__name__ if error is not None else None
        try:
            if kind is not None:
                return False
            self.mark("stopped")
            self._command("stop")
            require(self._line().startswith("complete "), "native observer did not complete")
            require(self.process.wait(timeout=5) == 0, "native observer failed")
            candidate = validate(self.out, clock_sync=self.clock_sync, markers=self.markers)
            records = [json.loads(line) for line in self.out.read_bytes().splitlines()]
            header = records[0]
            require(header["helper_pid"] == self.process.pid and header["controller_pid"] == os.getpid(), "observer identity differs")
            require(header["uid"] == os.getuid() and header["period_ms"] == self.period_ms
                    and header["max_samples"] == self.max_samples and records[1]["deadline_mach"] == self.started_mach,
                    "observer startup declarations differ")
            for observed, expected in zip(header["roots"], self.roots):
                require(all(observed[key] == expected[key] for key in ("role", "pid", "born", "image", "device", "inode")), "declared root differs")
            require(all(header["bun"][key] == self.bun[key] for key in ("image", "device", "inode")), "declared Bun differs")
            self.report = candidate
        except BaseException as error:
            failure = type(error).__name__
            raise
        finally:
            try: self._control(failure)
            finally: self._close()
