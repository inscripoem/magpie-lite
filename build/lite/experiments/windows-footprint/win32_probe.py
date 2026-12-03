"""Windows process membership and resident-memory counters for a single fixture."""

from contextlib import contextmanager
import ctypes as C
from pathlib import Path
import os
import subprocess
import time

from membership import EDGE, Process, owned_edge_profile, role, select, windows_path


DWORD = C.c_uint32
HANDLE = C.c_void_p
BOOL = C.c_int32
SIZE_T = C.c_size_t
INVALID_HANDLE_VALUE = HANDLE(-1).value
QUERY_LIMITED = 0x1000
SYNCHRONIZE = 0x00100000
TERMINATE = 0x0001
WAIT_TIMEOUT = 258
ERROR_INVALID_PARAMETER = 87
ERROR_NO_MORE_FILES = 18
ERROR_MORE_DATA = 234


class ProcessEntry(C.Structure):
    _fields_ = [("size", DWORD), ("usage", DWORD), ("pid", DWORD),
                ("heap", SIZE_T), ("module", DWORD), ("threads", DWORD),
                ("parent", DWORD), ("priority", C.c_int32), ("flags", DWORD),
                ("exe", C.c_wchar * 260)]


class MemoryCounters(C.Structure):
    _fields_ = [("cb", DWORD), ("faults", DWORD)] + [(n, SIZE_T) for n in (
        "peak_working_set", "working_set", "peak_paged_pool", "paged_pool",
        "peak_nonpaged_pool", "nonpaged_pool", "pagefile", "peak_pagefile",
        "private_commit", "private_working_set")]+[("shared_commit", C.c_uint64)]


class JobBasicLimits(C.Structure):
    _fields_ = [("process_time", C.c_int64), ("job_time", C.c_int64), ("flags", DWORD),
                ("min_ws", SIZE_T), ("max_ws", SIZE_T), ("active_process_limit", DWORD),
                ("affinity", SIZE_T), ("priority", DWORD), ("scheduling", DWORD)]


class JobLimits(C.Structure):
    _fields_ = [("basic", JobBasicLimits), ("io", C.c_uint64 * 6),
                ("per_process_limit", SIZE_T), ("job_limit", SIZE_T),
                ("peak_process_used", SIZE_T), ("peak_job_used", SIZE_T)]


class UnicodeString(C.Structure):
    _fields_ = [("length", C.c_uint16), ("capacity", C.c_uint16), ("buffer", C.c_void_p)]


def bind(dll, name, result, *args):
    f = getattr(dll, name)
    f.argtypes = args
    f.restype = result
    return f


def failure(api):
    err = C.WinError(C.get_last_error())
    err.add_note(api)
    return err


def remaining_ms(deadline):
    return max(0, int((deadline - time.monotonic()) * 1000))


class Windows:
    def __init__(self):
        k = C.WinDLL("kernel32", use_last_error=True)
        n = C.WinDLL("ntdll", use_last_error=True)
        s = C.WinDLL("shell32", use_last_error=True)
        v = C.WinDLL("version", use_last_error=True)
        self.open = bind(k, "OpenProcess", HANDLE, DWORD, BOOL, DWORD)
        self.close = bind(k, "CloseHandle", BOOL, HANDLE)
        self.wait = bind(k, "WaitForSingleObject", DWORD, HANDLE, DWORD)
        self.times = bind(k, "GetProcessTimes", BOOL, HANDLE, *([C.c_void_p] * 4))
        self.session = bind(k, "ProcessIdToSessionId", BOOL, DWORD, C.POINTER(DWORD))
        self.memory = bind(k, "K32GetProcessMemoryInfo", BOOL, HANDLE, C.POINTER(MemoryCounters), DWORD)
        self.current = bind(k, "GetCurrentProcess", HANDLE)
        self.exit_code = bind(k, "GetExitCodeProcess", BOOL, HANDLE, C.POINTER(DWORD))
        self.image = bind(k, "QueryFullProcessImageNameW", BOOL, HANDLE, DWORD, C.c_wchar_p, C.POINTER(DWORD))
        self.create_snapshot = bind(k, "CreateToolhelp32Snapshot", HANDLE, DWORD, DWORD)
        self.snapshot_first = bind(k, "Process32FirstW", BOOL, HANDLE, C.POINTER(ProcessEntry))
        self.snapshot_next = bind(k, "Process32NextW", BOOL, HANDLE, C.POINTER(ProcessEntry))
        self.create_job = bind(k, "CreateJobObjectW", HANDLE, C.c_void_p, C.c_wchar_p)
        self.set_job = bind(k, "SetInformationJobObject", BOOL, HANDLE, C.c_int, C.c_void_p, DWORD)
        self.query_job = bind(k, "QueryInformationJobObject", BOOL, HANDLE, C.c_int, C.c_void_p,
                              DWORD, C.POINTER(DWORD))
        self.assign_job = bind(k, "AssignProcessToJobObject", BOOL, HANDLE, HANDLE)
        self.in_job = bind(k, "IsProcessInJob", BOOL, HANDLE, HANDLE, C.POINTER(BOOL))
        self.end_job = bind(k, "TerminateJobObject", BOOL, HANDLE, C.c_uint)
        self.end_process = bind(k, "TerminateProcess", BOOL, HANDLE, C.c_uint)
        self.resume = bind(k, "ResumeThread", DWORD, HANDLE)
        self.ntquery = bind(n, "NtQueryInformationProcess", C.c_int32, HANDLE, C.c_int,
                            C.c_void_p, DWORD, C.POINTER(DWORD))
        self.argv = bind(s, "CommandLineToArgvW", C.POINTER(C.c_wchar_p), C.c_wchar_p, C.POINTER(C.c_int))
        self.local_free = bind(k, "LocalFree", HANDLE, HANDLE)
        self.version_size = bind(v, "GetFileVersionInfoSizeW", DWORD, C.c_wchar_p, C.POINTER(DWORD))
        self.version_block = bind(v, "GetFileVersionInfoW", BOOL, C.c_wchar_p, DWORD, DWORD, C.c_void_p)
        self.version_value = bind(v, "VerQueryValueW", BOOL, C.c_void_p, C.c_wchar_p,
                                  C.POINTER(C.c_void_p), C.POINTER(C.c_uint))
        self.versions = {}

    def session_of(self, pid):
        session = DWORD()
        if not self.session(pid, C.byref(session)):
            if C.get_last_error() == ERROR_INVALID_PARAMETER:
                return None
            raise failure("ProcessIdToSessionId")
        return session.value

    def snapshot(self):
        handle = self.create_snapshot(2, 0)
        if handle in (None, INVALID_HANDLE_VALUE):
            raise failure("CreateToolhelp32Snapshot")
        try:
            row = ProcessEntry(size=C.sizeof(ProcessEntry))
            if not self.snapshot_first(handle, C.byref(row)):
                raise failure("Process32FirstW")
            entries = {}
            while True:
                entries[row.pid] = (row.parent, row.exe)
                if not self.snapshot_next(handle, C.byref(row)):
                    if C.get_last_error() != ERROR_NO_MORE_FILES:
                        raise failure("Process32NextW")
                    return entries
        finally:
            self.close(handle)

    def open_pid(self, pid, access=QUERY_LIMITED | SYNCHRONIZE):
        handle = self.open(access, False, pid)
        if not handle and C.get_last_error() != ERROR_INVALID_PARAMETER:
            err = failure("OpenProcess")
            err.add_note(f"discovered process PID {pid}")
            raise err
        return handle

    def running(self, handle, timeout_ms=0):
        state = self.wait(handle, timeout_ms)
        if state not in (0, WAIT_TIMEOUT):
            raise failure("WaitForSingleObject")
        return state == WAIT_TIMEOUT

    def terminate_and_wait(self, handle, deadline, description):
        # A process already terminating can return ERROR_ACCESS_DENIED before
        # Windows signals the handle. A confirmed exit still satisfies cleanup.
        error = None if self.end_process(handle, 1) else failure(f"TerminateProcess({description})")
        if not self.running(handle, remaining_ms(deadline)):
            return
        if error is not None:
            raise error
        raise RuntimeError(f"{description} did not stop")

    def clock(self, handle):
        # Native FILETIME holds two DWORDs. The memory representation also
        # decodes as one uint64 on supported little-endian Windows runners.
        created, exited, kernel, user = (C.c_uint64() for _ in range(4))
        if not self.times(handle, C.byref(created), C.byref(exited), C.byref(kernel), C.byref(user)):
            raise failure("GetProcessTimes")
        return created.value, (kernel.value + user.value) / 10_000_000

    def image_of(self, handle):
        buf = C.create_unicode_buffer(32768)
        size = DWORD(len(buf))
        if not self.image(handle, 0, buf, C.byref(size)):
            raise failure("QueryFullProcessImageNameW")
        return buf.value

    def args_of(self, handle):
        # ProcessCommandLineInformation returns a UNICODE_STRING pointing
        # into this output allocation. Check the range before decoding.
        buf = C.create_string_buffer(128 * 1024)
        size = DWORD()
        status = self.ntquery(handle, 60, buf, len(buf), C.byref(size))
        if status != 0:
            raise RuntimeError(f"ProcessCommandLineInformation returned NTSTATUS 0x{status & 0xffffffff:08x}")
        u = UnicodeString.from_buffer_copy(buf)
        start = C.addressof(buf)
        if not u.buffer or u.length % 2 or u.length < 2 or u.length > u.capacity:
            raise RuntimeError("invalid process command line length")
        if not start <= u.buffer <= start + len(buf) - u.length:
            raise RuntimeError("process command line points outside the result buffer")
        cmd = C.string_at(u.buffer, u.length).decode("utf-16-le", errors="strict")
        argc = C.c_int()
        parsed = self.argv(cmd, C.byref(argc))
        if not parsed:
            raise failure("CommandLineToArgvW")
        try:
            return tuple(parsed[i] for i in range(argc.value))
        finally:
            self.local_free(parsed)

    def stats(self, handle):
        row = MemoryCounters(cb=C.sizeof(MemoryCounters))
        if not self.memory(handle, C.byref(row), C.sizeof(row)):
            raise failure("GetProcessMemoryInfo(EX2)")
        return {"private_working_set_bytes": row.private_working_set,
                "private_commit_bytes": row.private_commit, "working_set_bytes": row.working_set}

    def file_version(self, image):
        if image in self.versions:
            return self.versions[image]
        unused = DWORD()
        size = self.version_size(image, C.byref(unused))
        if not 0 < size <= 1024 * 1024:
            raise RuntimeError("missing or oversized WebView2 file-version resource")
        buf = C.create_string_buffer(size)
        if not self.version_block(image, 0, len(buf), buf):
            raise failure("GetFileVersionInfoW")
        value, length = C.c_void_p(), C.c_uint()
        if not self.version_value(buf, "\\", C.byref(value), C.byref(length)):
            raise failure("VerQueryValueW")
        start = C.addressof(buf)
        if not value.value or length.value < 16 or not start <= value.value <= start + len(buf) - 16:
            raise RuntimeError("invalid VS_FIXEDFILEINFO pointer")
        signature, _, high, low = (DWORD * 4).from_address(value.value)
        if signature != 0xFEEF04BD:
            raise RuntimeError("unexpected VS_FIXEDFILEINFO signature")
        version = f"{high >> 16}.{high & 0xffff}.{low >> 16}.{low & 0xffff}"
        self.versions[image] = version
        return version

    def create_fixture_job(self):
        hjob = self.create_job(None, None)
        if not hjob:
            raise failure("CreateJobObjectW")
        try:
            limits = JobLimits()
            limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if not self.set_job(hjob, 9, C.byref(limits), C.sizeof(limits)):
                raise failure("SetInformationJobObject(ExtendedLimitInformation)")
        except BaseException:
            self.close(hjob)
            raise
        return hjob

    def job_members(self, hjob):
        for cap in (64, 256, 1024):
            buf = C.create_string_buffer(8 + cap * C.sizeof(SIZE_T))
            if self.query_job(hjob, 3, buf, len(buf), None):
                count = DWORD.from_buffer(buf, 4).value
                if count > cap:
                    raise RuntimeError("job reported more process IDs than fit")
                return set((SIZE_T * count).from_buffer(buf, 8))
            if C.get_last_error() != ERROR_MORE_DATA:
                raise failure("QueryInformationJobObject(BasicProcessIdList)")
        raise RuntimeError("fixture process count exceeded 1024")

    def is_in_job(self, handle, hjob):
        member = BOOL()
        if not self.in_job(handle, hjob, C.byref(member)):
            raise failure("IsProcessInJob")
        return bool(member.value)


class FixtureJob:
    def __init__(self, api, cmd, env, cwd, log, profile, bun):
        self.api = api
        self.profile, self.bun = windows_path(str(profile)), str(bun)
        self.hjob = api.create_fixture_job()
        self.hprocess = None
        self.pid = None
        self.assigned = False
        self.root = None
        self.known = {}
        self.detached = {}
        try:
            self.launch(cmd, env, cwd, log)
            session = api.session_of(self.pid)
            born, _ = api.clock(self.hprocess)
            self.root = Process(self.pid, self.api.snapshot()[self.pid][0], born,
                                session, self.api.image_of(self.hprocess))
            if windows_path(self.root.image) != windows_path(cmd[0]):
                raise RuntimeError("fixture process started from an unexpected image")
        except BaseException:
            self.close()
            raise

    def launch(self, cmd, env, cwd, log):
        import _winapi
        import msvcrt

        # Open the measured application suspended. Assign the kill-on-close
        # job before any of its code can create Bun or a WebView2 child.
        thread = None
        try:
            with open(os.devnull, "rb") as nul:
                handles = [msvcrt.get_osfhandle(nul.fileno()), msvcrt.get_osfhandle(log.fileno())]
                saved = [os.get_handle_inheritable(h) for h in handles]
                try:
                    for h in handles:
                        os.set_handle_inheritable(h, True)
                    start = subprocess.STARTUPINFO(dwFlags=subprocess.STARTF_USESTDHANDLES,
                        hStdInput=handles[0], hStdOutput=handles[1], hStdError=handles[1],
                        lpAttributeList={"handle_list": handles})
                    hp, thread, pid, _ = _winapi.CreateProcess(cmd[0], subprocess.list2cmdline(cmd),
                        None, None, True, 4, env, str(cwd), start)  # CREATE_SUSPENDED
                    self.hprocess, self.pid = hp, pid
                finally:
                    for h, previous in zip(handles, saved):
                        os.set_handle_inheritable(h, previous)
            if not self.api.assign_job(self.hjob, self.hprocess):
                raise failure("AssignProcessToJobObject")
            self.assigned = True
            if self.api.resume(thread) != 1:
                raise failure("ResumeThread")
        finally:
            if thread:
                self.api.close(thread)

    def poll(self):
        if self.api.running(self.hprocess):
            return None
        code = DWORD()
        if not self.api.exit_code(self.hprocess, C.byref(code)):
            raise failure("GetExitCodeProcess")
        return code.value

    def sample(self):
        api = self.api
        entries = api.snapshot()
        scheduled = api.job_members(self.hjob)
        records, handles, job_members = {}, {}, set()

        def read(pid):
            if pid in handles:
                return
            parent, exe = entries.get(pid, (0, ""))
            h = api.open_pid(pid)
            handles[pid] = h
            if not h or not api.running(h):
                return
            try:
                born, _ = api.clock(h)
                if born < self.root.born:
                    return
                parent_session = api.session_of(pid)
                if parent_session != self.root.session:
                    return
                image = api.image_of(h)
                is_edge = Path(image).name.casefold() == EDGE
                argv = api.args_of(h) if is_edge else ()
                if not api.running(h):
                    return
                records[pid] = Process(pid, parent, born, parent_session, image, argv)
                if api.is_in_job(h, self.hjob):
                    job_members.add(pid)
            except (OSError, RuntimeError):
                if api.running(h):
                    raise

        try:
            edge_pids = {pid for pid, (_, exe) in entries.items() if exe.casefold() == EDGE
                         and api.session_of(pid) == self.root.session}
            for pid in scheduled | edge_pids | {self.root.pid}:
                read(pid)
            while True:
                selected = select(records.values(), self.root, job_members, self.profile, self.known)
                more = {pid for pid, (ppid, _) in entries.items() if ppid in selected and pid not in handles}
                if not more:
                    break
                for pid in more:
                    read(pid)
            rows = []
            for pid, affiliation in selected.items():
                p = records[pid]
                h = handles[pid]
                self.known[p.key] = p
                if affiliation != "job":
                    self.detached[p.key] = p
                try:
                    stat = api.stats(h)
                    born, cpu = api.clock(h)
                except OSError:
                    if not api.running(h):
                        continue
                    raise
                if born != p.born or not api.running(h):
                    continue
                kind = role(p, self.root, self.bun, self.profile)
                row = {"pid": pid, "born": born, "parent_pid": p.parent, "name": Path(p.image).name,
                       "role": kind, "affiliation": affiliation, "cpu_s": cpu, **stat}
                if kind == "webview-browser":
                    row["webview2_file_version"] = api.file_version(p.image)
                rows.append(row)
            return sorted(rows, key=lambda p: p["pid"])
        finally:
            for h in handles.values():
                if h:
                    api.close(h)

    def close(self):
        api = self.api
        deadline = time.monotonic() + 10
        try:
            if self.hjob and api.job_members(self.hjob):
                if not api.end_job(self.hjob, 1):
                    raise failure("TerminateJobObject")
            if self.hprocess and not self.assigned and api.running(self.hprocess):
                # Also handles a failure during job assignment.
                api.terminate_and_wait(self.hprocess, deadline, "fixture process")
            if self.hprocess and api.running(self.hprocess, remaining_ms(deadline)):
                raise RuntimeError("fixture process did not stop")
            while self.hjob and api.job_members(self.hjob):
                if time.monotonic() >= deadline:
                    raise RuntimeError("fixture job still has live processes after termination")
                time.sleep(.05)
            # Some WebView2 processes can start through a broker outside the
            # job. End only exact identities observed in this fixture.
            for p in self.detached.values():
                self.stop_detached(p.pid, p.born, deadline)
            self.verify_no_detached_profile(deadline)
        finally:
            if self.hprocess:
                api.close(self.hprocess)
                self.hprocess = None
            if self.hjob:
                api.close(self.hjob)
                self.hjob = None

    def stop_detached(self, pid, born, deadline):
        api = self.api
        probe = api.open_pid(pid)
        if not probe:
            return
        try:
            if not api.running(probe) or api.clock(probe)[0] != born:
                return
            # Keep the first handle to the proven identity alive until the
            # termination handle is opened and the birth time is checked.
            end = api.open_pid(pid, QUERY_LIMITED | SYNCHRONIZE | TERMINATE)
            if end:
                try:
                    if api.running(end) and api.clock(end)[0] == born:
                        api.terminate_and_wait(end, deadline, f"detached WebView2 PID {pid}")
                finally:
                    api.close(end)
        finally:
            api.close(probe)

    def verify_no_detached_profile(self, deadline):
        # A broker may have launched a new WebView2 right at teardown.
        # Diagnose a remaining exact-fixture browser before the temporary
        # directory is removed. Its exact profile proves it belongs here.
        if self.root is None:
            return
        api = self.api
        unexpected = []
        for pid, (parent, exe) in api.snapshot().items():
            if exe.casefold() != EDGE or api.session_of(pid) != self.root.session:
                continue
            h = api.open_pid(pid)
            if not h:
                continue
            try:
                if not api.running(h):
                    continue
                born, _ = api.clock(h)
                if born < self.root.born:
                    continue
                key = pid, born
                if key in self.known and key not in self.detached:
                    # Job membership can disappear before Windows signals a
                    # terminated child's handle. Its identity was already verified.
                    if api.running(h, remaining_ms(deadline)):
                        raise RuntimeError(f"job-owned WebView2 PID {pid} did not stop")
                    continue
                try:
                    argv = api.args_of(h)
                except RuntimeError:
                    if not api.running(h, remaining_ms(deadline)):
                        continue
                    raise
                if owned_edge_profile(Process(pid, parent, born, self.root.session, exe, argv), self.profile):
                    self.stop_detached(pid, born, deadline)
                    if key not in self.known:
                        unexpected.append(pid)
            finally:
                api.close(h)
        if unexpected:
            raise RuntimeError(f"unobserved WebView2 processes owned the fixture profile at teardown: {unexpected}")


@contextmanager
def running_fixture(api, cmd, env, cwd, log, profile, bun):
    job = FixtureJob(api, cmd, env, cwd, log, profile, bun)
    try:
        yield job
    finally:
        job.close()
