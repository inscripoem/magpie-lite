#!/usr/bin/env python3
"""Transparent, functional-only observation of the unchanged Bun RPC host.

The generated launcher supplies only the pinned executable and an output path.
This is deliberately excluded from timing/resource measurements.
"""
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading


METHODS = {'init', 'providers', 'load', 'fetch', 'keepSignedIn'}


def run(real, target):
    args = sys.argv[1:]
    if not any(Path(arg).name == 'host.js' or
               (Path(arg).name.startswith('host-') and Path(arg).suffix == '.js') for arg in args):
        os.execv(real, [real, *args])
    process = subprocess.Popen([real, *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=None)
    lock, pending = threading.Lock(), {}
    with open(target, 'a', encoding='utf-8', buffering=1) as log:
        def record(value):
            with lock:
                log.write(json.dumps({'actualBunPID': process.pid, **value},
                                     ensure_ascii=False, separators=(',', ':')) + '\n')

        scripts = {}
        for arg in args:
            path = Path(arg)
            for name in ('host', 'opens'):
                if (path.name == name + '.js' or path.name.startswith(name + '-')) and path.is_file():
                    scripts[name + '.js'] = hashlib.sha256(path.read_bytes()).hexdigest()
        record({'event': 'start', 'binary': real,
                'binarySHA256': hashlib.sha256(Path(real).read_bytes()).hexdigest(),
                'scripts': scripts})

        def observe(line, direction):
            value = json.loads(line)
            if direction == 'in':
                method = value.get('method')
                if method in METHODS:
                    pending[value['id']] = method
                    record({'event': 'request', 'method': method, 'message': value})
            elif value.get('id') in pending:
                method = pending[value['id']]
                if 'result' in value or 'error' in value:
                    record({'event': 'response', 'method': method, 'message': value})
                    del pending[value['id']]
            elif value.get('event') in {'auth', 'signIn'}:
                record({'event': 'notification', 'message': value})

        def copy(source, dest, direction):
            line = bytearray()
            try:
                while data := os.read(source, 65536):
                    line.extend(data)
                    while (end := line.find(b'\n')) >= 0:
                        raw = bytes(line[:end])
                        del line[:end + 1]
                        try:
                            observe(raw, direction)
                        except (KeyError, ValueError) as error:
                            record({'event': 'observation-error', 'direction': direction, 'error': str(error)})
                    if len(line) > 33554432:
                        raise RuntimeError('the functional tap received an oversized RPC line')
                    view = memoryview(data)
                    while view:
                        view = view[os.write(dest, view):]
            except (BrokenPipeError, OSError):
                pass
            finally:
                if direction == 'in':
                    process.stdin.close()

        def terminate(signum, frame):
            if process.poll() is None:
                process.send_signal(signum)

        signal.signal(signal.SIGTERM, terminate)
        signal.signal(signal.SIGINT, terminate)
        writer = threading.Thread(target=copy, args=(0, process.stdin.fileno(), 'in'), daemon=True)
        writer.start()
        copy(process.stdout.fileno(), 1, 'out')
        status = process.wait()
        record({'event': 'exit', 'status': status})
    raise SystemExit(status)
