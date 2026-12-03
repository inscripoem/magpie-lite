"""Linux-only, exclusive child ownership for one benchmark run.

No unsafe signal fallback: require subreaper and pidfds before spawning.
"""
import ctypes
import hashlib
import os
from pathlib import Path
import signal
import subprocess
import sys
import time


def basic(pid):
    fields = Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()
    return {'pid': pid, 'state': fields[0], 'ppid': int(fields[1]), 'pgrp': int(fields[2]), 'born': int(fields[19])}


def census():
    rows = {}
    for item in Path('/proc').iterdir():
        if not item.name.isdigit():
            continue
        try:
            rows[int(item.name)] = basic(int(item.name))
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            pass
    return rows


def identity(path):
    value = path.stat()
    return value.st_dev, value.st_ino


class Scope:
    def __init__(self, home, bun, gateway, host_sha):
        if sys.platform != 'linux' or not hasattr(os, 'pidfd_open') or not hasattr(signal, 'pidfd_send_signal'):
            raise RuntimeError('this benchmark requires Linux subreaper and pidfd APIs')
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.prctl(36, 1, 0, 0, 0) != 0:  # PR_SET_CHILD_SUBREAPER
            raise OSError(ctypes.get_errno(), 'cannot enable child subreaper')
        flag = ctypes.c_int()
        if libc.prctl(37, ctypes.byref(flag), 0, 0, 0) != 0 or flag.value != 1:
            raise RuntimeError('child subreaper activation was not verified')
        fd = os.pidfd_open(os.getpid())
        try:
            signal.pidfd_send_signal(fd, 0)
        finally:
            os.close(fd)
        self.driver = os.getpid()
        if any(row['ppid'] == self.driver for row in census().values()):
            raise RuntimeError('unexplained pre-existing benchmark-driver child; no application started')
        self.home, self.bun, self.gateway = home, identity(bun), identity(gateway)
        self.host_sha, self.root, self.root_born = host_sha, None, None
        self.known, self.uncertain, self.signals = {}, [], []

    def register(self, process):
        row = basic(process.pid)
        if row['ppid'] != self.driver:
            raise RuntimeError('the gateway is not this exclusive driver child')
        self.root, self.root_born = process.pid, row['born']
        self.known[self.root] = {**row, 'role': 'gateway'}

    def describe(self, row):
        if row['state'] == 'Z':
            return {**self.known.get(row['pid'], {}), **row,
                    'role': self.known.get(row['pid'], {}).get('role', 'owned-exited-child')}
        raw = Path(f"/proc/{row['pid']}/environ").read_bytes()
        # Read only this owned process; retain only two noncredential markers.
        marker = {}
        for item in raw.split(b'\0'):
            name, _, value = item.partition(b'=')
            if name in (b'HOME', b'XDG_CONFIG_HOME'):
                marker[name.decode()] = value.decode()
        if marker != {'HOME': str(self.home), 'XDG_CONFIG_HOME': str(self.home / 'config')}:
            raise RuntimeError('owned candidate does not match this run HOME/XDG marker')
        exe = Path(f"/proc/{row['pid']}/exe")
        inode = identity(exe)
        role = 'gateway' if row['pid'] == self.root and inode == self.gateway else 'owned-gateway-clone' if inode == self.gateway else 'bun' if inode == self.bun else None
        if role is None:
            raise RuntimeError('unattributable child executable; refusing to signal it')
        meta = {**row, 'role': role, 'markerVerified': True, 'exe': str(exe.resolve()), 'exeDeviceInode': inode}
        if role == 'bun':
            args = Path(f"/proc/{row['pid']}/cmdline").read_bytes().split(b'\0')
            scripts = [Path(arg.decode()) for arg in args if arg and
                       (Path(arg.decode()).name == 'host.js' or Path(arg.decode()).name.startswith('host-'))]
            if scripts:
                if len(scripts) != 1 or not scripts[0].is_relative_to(self.home) or hashlib.sha256(scripts[0].read_bytes()).hexdigest() != self.host_sha:
                    raise RuntimeError('actual Bun host does not match this run source/private HOME')
                meta['hostSHA256'] = self.host_sha
            elif b'--version' not in args:
                raise RuntimeError('unexplained Bun invocation; refusing to signal it')
            else:
                meta['role'] = 'owned-bun-version-probe'
        return meta

    def collect(self):
        rows = census()
        pending = [pid for pid, row in rows.items() if row['ppid'] == self.driver]
        if self.root in rows and rows[self.root]['born'] == self.root_born:
            pending.append(self.root)
        seen = set()
        while pending:
            pid = pending.pop()
            if pid in seen or pid not in rows:
                continue
            seen.add(pid)
            row = rows[pid]
            pending.extend(child for child, data in rows.items() if data['ppid'] == pid)
            if self.root_born is None or row['born'] < self.root_born:
                self.uncertain.append({'pid': pid, 'reason': 'child predates registered gateway'})
                continue
            try:
                self.known[pid] = self.describe(row)
            except (FileNotFoundError, ProcessLookupError):
                continue
            except Exception as error:
                self.uncertain.append({'pid': pid, 'born': row['born'], 'reason': str(error)})
        return rows

    def send(self, pid, record, sig):
        try:
            fd = os.pidfd_open(pid)
        except ProcessLookupError:
            return
        try:
            row = basic(pid)
            if row['born'] != record['born'] or row['state'] == 'Z':
                return
            if row['ppid'] != self.driver and row['ppid'] not in self.known:
                raise RuntimeError('owned child ancestry changed before pidfd signal')
            self.describe(row)  # recheck birth/ancestry/marker/exe/host after pidfd_open
            signal.pidfd_send_signal(fd, sig)
            self.signals.append({'pid': pid, 'born': row['born'], 'signal': sig, 'pidfd': True})
        except (FileNotFoundError, ProcessLookupError):
            pass
        except Exception as error:
            self.uncertain.append({'pid': pid, 'reason': str(error)})
        finally:
            os.close(fd)

    def stop(self, process):
        crashed = process.poll() is not None
        deadline = time.monotonic() + 4
        kill_at = time.monotonic() + 2
        survivors = {}
        while True:
            rows = self.collect()
            survivors = {pid: row for pid, row in self.known.items() if pid in rows and
                         rows[pid]['born'] == row['born'] and rows[pid]['state'] != 'Z'}
            for pid, row in survivors.items():
                self.send(pid, row, signal.SIGKILL if time.monotonic() >= kill_at else signal.SIGTERM)
            for pid, row in list(self.known.items()):
                if pid != self.root and pid in rows and rows[pid]['born'] == row['born'] and rows[pid]['state'] == 'Z' and rows[pid]['ppid'] == self.driver:
                    try:
                        os.waitpid(pid, os.WNOHANG)
                    except ChildProcessError:
                        pass
            try:
                process.wait(timeout=.01)
            except subprocess.TimeoutExpired:
                pass
            if not survivors or time.monotonic() >= deadline:
                break
            time.sleep(.01)
        rows = self.collect()
        remaining = [row for row in rows.values() if row['ppid'] == self.driver]
        live = {pid: row['born'] for pid, row in self.known.items() if pid in rows and rows[pid]['born'] == row['born'] and rows[pid]['state'] != 'Z'}
        certain = not self.uncertain and not remaining
        return {'rootExitedBeforeCleanup': crashed, 'knownPIDBirths': {str(pid): row['born'] for pid, row in self.known.items()},
                'liveVerifiedIdentities': live, 'ownershipCertain': certain, 'uncertain': self.uncertain,
                'remainingDriverChildren': remaining, 'subreaper': True, 'pidfdOnly': True,
                'runMarker': self.home.name, 'identities': list(self.known.values()), 'signals': self.signals,
                'allExited': certain and not live}
