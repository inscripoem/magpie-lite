"""Validate Mach CPU units against two native process CPU clocks before use."""
import ctypes
import os
import resource
import time


class Timebase(ctypes.Structure):
    _fields_ = [("numer", ctypes.c_uint32), ("denom", ctypes.c_uint32)]


class Clock:
    def __init__(self, native):
        self.native = native
        self.proc = native.Reader().proc
        system = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
        system.mach_timebase_info.argtypes = [ctypes.POINTER(Timebase)]
        system.mach_timebase_info.restype = ctypes.c_int
        ratio = Timebase()
        if system.mach_timebase_info(ctypes.byref(ratio)) or not ratio.numer or not ratio.denom:
            raise RuntimeError("the native Mach timebase is unavailable")
        self.numer, self.denom = int(ratio.numer), int(ratio.denom)

    def nanoseconds(self, ticks):
        return int(ticks) * self.numer // self.denom

    def raw(self):
        row = self.native.Rusage()
        if self.proc.proc_pid_rusage(os.getpid(), 0, ctypes.byref(row)):
            raise OSError(ctypes.get_errno(), "CPU calibration rusage read failed")
        return int(row.user), int(row.system)

    def observation(self):
        before = time.process_time_ns()
        usage = resource.getrusage(resource.RUSAGE_SELF)
        user, system = self.raw()
        after = time.process_time_ns()
        return {"process_before_ns": before, "process_after_ns": after,
                "getrusage_cpu_seconds": usage.ru_utime + usage.ru_stime,
                "user_mach_ticks": user, "system_mach_ticks": system}

    def calibrate(self):
        before = self.observation()
        start = time.process_time_ns()
        while time.process_time_ns() - start < 200_000_000:
            pass
        after = self.observation()
        ticks = sum(after[name] - before[name] for name in ("user_mach_ticks", "system_mach_ticks"))
        converted = self.nanoseconds(ticks)
        lower = after["process_before_ns"] - before["process_after_ns"]
        upper = after["process_after_ns"] - before["process_before_ns"]
        usage = (after["getrusage_cpu_seconds"] - before["getrusage_cpu_seconds"]) * 1e9
        # Bracket the non-simultaneous reads and allow 3%/5ms of CPU accounting lag.
        tolerance = max(5_000_000, upper * .03)
        valid = (ticks > 0 and lower >= 190_000_000 and upper >= lower
                 and lower - tolerance <= converted <= upper + tolerance
                 and abs(converted - usage) <= tolerance)
        return {"valid": valid, "counter_unit": "Mach absolute-time ticks",
                "timebase_numer": self.numer, "timebase_denom": self.denom,
                "target_process_cpu_ns": 200_000_000, "before": before, "after": after,
                "delta_mach_ticks": ticks, "converted_cpu_ns": converted,
                "process_cpu_lower_ns": lower, "process_cpu_upper_ns": upper,
                "getrusage_cpu_ns": usage, "tolerance_ns": tolerance}
