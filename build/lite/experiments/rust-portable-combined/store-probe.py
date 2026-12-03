#!/usr/bin/env python3
"""Check the OS locks and replacements of the synthetic store, without a gateway."""
from argparse import ArgumentParser
from contextlib import ExitStack, contextmanager
import hashlib
import json
import os
from pathlib import Path
from queue import Queue, Empty
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import time


OPAQUE = b'"future":{"large":18446744073709551617342,"escaped":"\\u2603"}'
BASE = (b'[{"agent":"plugin:fakeco","home":"fakeco","user":"First Fixture","id":"fixture-first",'
        b'"first":true,"on":false,"auth":null,' + OPAQUE + b'},'
        b'{"agent":"plugin:fakeco","home":"fakeco#second","user":"Second Fixture",'
        b'"id":"fixture-second","auth":null}]\n')
NEWER = BASE.replace(OPAQUE, OPAQUE + b',"added-between-locks":[1e100,-0]')
WINDOWS = os.name == 'nt'


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


if WINDOWS:
    import ctypes as c
    from ctypes import wintypes as w
    import msvcrt

    class Overlapped(c.Structure):
        _fields_ = [('internal', c.c_size_t), ('internal_high', c.c_size_t),
                    ('offset', w.DWORD), ('offset_high', w.DWORD), ('event', w.HANDLE)]

    kernel = c.WinDLL('kernel32', use_last_error=True)
    kernel.LockFileEx.argtypes = [w.HANDLE, w.DWORD, w.DWORD, w.DWORD, w.DWORD, c.POINTER(Overlapped)]
    kernel.LockFileEx.restype = w.BOOL
    kernel.UnlockFileEx.argtypes = [w.HANDLE, w.DWORD, w.DWORD, w.DWORD, c.POINTER(Overlapped)]
    kernel.UnlockFileEx.restype = w.BOOL
    kernel.CreateFileW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, c.c_void_p, w.DWORD, w.DWORD, w.HANDLE]
    kernel.CreateFileW.restype = w.HANDLE
    kernel.CloseHandle.argtypes = [w.HANDLE]
    kernel.CloseHandle.restype = w.BOOL

    @contextmanager
    def origin_lock(path, offset=0):
        with path.open('a+b') as stream:
            handle = msvcrt.get_osfhandle(stream.fileno())
            where = Overlapped(offset=offset)
            if not kernel.LockFileEx(handle, 3, 0, 1, 0, c.byref(where)):
                raise c.WinError(c.get_last_error())
            try:
                yield
            finally:
                if not kernel.UnlockFileEx(handle, 0, 1, 0, c.byref(where)):
                    raise c.WinError(c.get_last_error())

    @contextmanager
    def hold_destination(path):
        # Go's Windows steady test uses GENERIC_READ and FILE_SHARE_READ.
        handle = kernel.CreateFileW(str(path), 0x80000000, 1, None, 3, 0, None)
        if handle == c.c_void_p(-1).value:
            raise c.WinError(c.get_last_error())
        try:
            yield
        finally:
            kernel.CloseHandle(handle)
else:
    import fcntl

    @contextmanager
    def origin_lock(path):
        with path.open('a+b') as stream:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                yield
            finally:
                fcntl.flock(stream, fcntl.LOCK_UN)


def write_atomically(path, data):
    temporary = path.with_suffix('.test-new')
    temporary.write_bytes(data)
    os.replace(temporary, path)


def command(binary, case, action, **kwargs):
    return subprocess.run([str(binary), str(case), action], text=True,
                          capture_output=True, timeout=12, **kwargs)


@contextmanager
def switching(binary, case):
    with subprocess.Popen([str(binary), str(case), 'select'], text=True,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
        line = Queue()
        reader = Thread(target=lambda: line.put(process.stdout.readline()), daemon=True)
        reader.start()
        try:
            try:
                hello = line.get(timeout=3)
            except Empty as error:
                raise RuntimeError('the store driver did not reach the switch') from error
            require(hello.strip() == 'starting', 'the store driver failed before the switch')
            yield process
        finally:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=3)


def finish(process):
    output, error = process.communicate(timeout=12)
    require(process.returncode == 0 and output.strip() == '1', 'store switch failed: ' + error)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('binary', type=Path)
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    checks = {}
    with TemporaryDirectory(prefix='magpie-lite-account-platform-') as temporary:
        case = Path(temporary)
        path, backup, lock = (case / name for name in ('logins.json', 'logins.json.bak', 'logins.json.lock'))
        write_atomically(path, BASE)
        require(command(binary, case, 'read', check=True).stdout.strip() == '0', 'initial selection differs')
        if WINDOWS:
            with origin_lock(lock, offset=1):
                reply = command(binary, case, 'select', check=True)
                require(reply.stdout.splitlines() == ['starting', '1'], 'account store locked more than byte zero')
            checks['adjacent_byte_does_not_block'] = True
            write_atomically(path, BASE)
            backup.unlink()

        with ExitStack() as process_scope:
            # Hold Go's OS lock while a different process attempts to switch.
            with origin_lock(lock):
                process = process_scope.enter_context(switching(binary, case))
                time.sleep(0.15)
                require(process.poll() is None and path.read_bytes() == BASE,
                        'switch ran through the offset-zero flock or byte-range lock')
                write_atomically(path, NEWER)
            finish(process)
        raw = path.read_bytes()
        first, second = json.loads(raw)
        require(first['first'] is False and first['on'] is True and second['first'] is True,
                'the original side-login state did not survive switching')
        require(OPAQUE in raw and b'"added-between-locks":[1e100,-0]' in raw and backup.read_bytes() == NEWER,
                'the writer used a stale generation or altered an opaque field')
        require(command(binary, case, 'read', check=True).stdout.strip() == '1', 'restart did not read selection')
        if not WINDOWS:
            require(path.stat().st_mode & 0o777 == 0o600, 'private file mode differs')
        checks['source_lock_excludes_and_read_is_fresh'] = True
        checks['raw_fields_backup_and_restart'] = True

        if WINDOWS:
            write_atomically(path, BASE)
            backup.unlink()
            with ExitStack() as process_scope:
                with hold_destination(path):
                    process = process_scope.enter_context(switching(binary, case))
                    deadline = time.monotonic() + 0.35
                    while not backup.exists() and process.poll() is None and time.monotonic() < deadline:
                        time.sleep(0.01)
                    require(backup.exists() and process.poll() is None and path.read_bytes() == BASE,
                            'replacement did not wait on the reader without FILE_SHARE_DELETE')
                finish(process)
            checks['replacement_retries_after_a_reader'] = True

        valid_backup = backup.read_bytes()
        path.write_bytes(b'{broken-fixture')
        rejected = command(binary, case, 'select')
        require(rejected.returncode != 0 and path.read_bytes() == b'{broken-fixture'
                and backup.read_bytes() == valid_backup, 'failure replaced the current or backup file')
        checks['malformed_input_leaves_files'] = True

    result = {'platform': sys.platform, 'binarySha256': hashlib.sha256(binary.read_bytes()).hexdigest(),
              'checks': checks, 'passed': True}
    encoded = json.dumps(result, indent=2) + '\n'
    if args.out is not None:
        args.out.write_text(encoded, encoding='utf-8')
    print(encoded, end='')


if __name__ == '__main__':
    main()
