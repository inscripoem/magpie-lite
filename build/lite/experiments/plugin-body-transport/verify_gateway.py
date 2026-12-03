#!/usr/bin/env python3
"""Verify the upload trial through an actual isolated Magpie gateway."""
import argparse
import hashlib
import http.client
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / 'build/lite/experiments/bun-native-read'))
import parity as fixture
from benchmark import SECOND_PLUGIN

TEXT = (b'0123456789abcdef' * 256)


def read_events(response):
    digest = hashlib.sha256()
    events = 0
    done = False
    errors = []
    disconnect = None
    try:
        for line in response:
            if not line.startswith(b'data:'):
                continue
            item = line[5:].strip()
            if item == b'[DONE]':
                done = True
                continue
            value = json.loads(item)
            if value.get('error'):
                errors.append(value['error'])
            for choice in value.get('choices', []):
                content = choice.get('delta', {}).get('content')
                if content:
                    digest.update(content.encode())
                    events += 1
    except (http.client.IncompleteRead, ConnectionResetError, ConnectionAbortedError) as e:
        disconnect = type(e).__name__
    return {'events': events, 'done': done, 'sha256': digest.hexdigest(),
            'errors': errors, 'disconnect': disconnect}


def verify_complete(report, expected):
    digest = hashlib.sha256()
    for _ in range(expected):
        digest.update(TEXT)
    if (report['events'] != expected or not report['done'] or report['errors'] or report['disconnect']
            or report['sha256'] != digest.hexdigest()):
        raise RuntimeError(f'stream changed: {report}')


def stop_gateway(app):
    if app.poll() is not None:
        return
    try:
        if sys.platform == 'win32':
            taskkill = Path(os.environ['SystemRoot']) / 'System32' / 'taskkill.exe'
            subprocess.run([str(taskkill), '/PID', str(app.pid), '/T', '/F'],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=8)
        else:
            app.terminate()
        app.wait(timeout=8)
    except (OSError, subprocess.TimeoutExpired):
        if app.poll() is None:
            app.kill()
        app.wait(timeout=8)


def check(binary, bun, root, variant):
    report = {}
    address = fixture.free_address()
    path = root / (variant + '.route.log')
    path.unlink(missing_ok=True)
    with tempfile.TemporaryDirectory(dir=root, prefix=f'{variant}-') as temp:
        home = Path(temp)
        env = fixture.environment(home)
        config = Path(env['XDG_CONFIG_HOME']) / 'magpie'
        config.mkdir(parents=True)
        (config / 'plugins.json').write_text(json.dumps({'plugins': [{'spec': str(SECOND_PLUGIN)}]}))
        (config / 'plugin-auth.json').write_text(json.dumps({
            'lite-fixture-alt': {'type': 'api', 'key': 'synthetic-alternate-key'},
        }))
        if variant != 'control':
            env['MAGPIE_LITE_NATIVE_UPLOAD'] = 'iterator'
        with fixture.vendor() as (server, url), (root / (variant + '.app.log')).open('w+') as log:
            env.update(MAGPIE_ADDR=address, MAGPIE_BUN=str(bun), FAKE_BASE=url + '/v1',
                       GOMAXPROCS='4', MAGPIE_DRAIN='0', MAGPIE_LITE_NATIVE_UPLOAD_REPORT=str(path),
                       HTTP_PROXY=url, HTTPS_PROXY=url, NO_PROXY='127.0.0.1,localhost')
            app = subprocess.Popen([str(binary), 'serve'], env=env, stdout=log, stderr=log)
            try:
                model, = fixture.ready(app, 'http://' + address, ['lite-fixture-alt-1'])
                work = server.work = fixture.Work('gateway-abort')
                con, stream = fixture.gateway_request(address, model)
                if len(stream.read(2048)) != 2048 or not work.started.is_set():
                    raise RuntimeError('no real data before disconnect')
                # The upstream has sent some body, but must stop advancing
                # when the downstream client stops reading.
                stalled_at = fixture.wait_for_pressure(work)
                if con.sock:
                    con.sock.shutdown(socket.SHUT_RDWR)
                stream.close()
                con.close()
                if not work.done.wait(8) or not work.failed or work.written >= work.size:
                    raise RuntimeError('client disconnect failed to stop its upstream')
                report['cancel'] = {'stalled_at': stalled_at, 'sent_before_disconnect': work.written,
                                    'advertised_bytes': work.size, 'upstream_stopped': True}

                broken = server.work = fixture.Work('truncated')
                broken.block = fixture.SSE
                broken.count = 3
                broken.size = len(broken.block) * broken.count
                broken.declared = broken.size + (1 << 20)
                broken.sse = True
                end = fixture.END
                fixture.END = b''
                try:
                    con, stream = fixture.gateway_request(address, model)
                    with stream:
                        report['truncated'] = read_events(stream)
                    con.close()
                    report['truncated']['upstream_declared'] = broken.declared
                    if report['truncated']['events'] != broken.count:
                        raise RuntimeError(f'truncated reply changed its complete frames: {report["truncated"]}')
                    if not broken.done.wait(4):
                        raise RuntimeError('truncated sender did not close')
                    log.flush()
                    failure_text = Path(log.name).read_text()
                    messages = [line.split('connection lost mid-reply', 1)[1].strip()
                                for line in failure_text.splitlines() if 'connection lost mid-reply' in line]
                    if len(messages) != 1:
                        raise RuntimeError('gateway did not record its mid-reply upstream failure')
                    report['truncated']['gateway_failure'] = messages[0]
                finally:
                    fixture.END = end

                complete = server.work = fixture.Work('paused-sse')
                con, stream = fixture.gateway_request(address, model)
                with stream:
                    report['complete'] = read_events(stream)
                con.close()
                verify_complete(report['complete'], complete.count)
                report['complete']['upstream_bytes'] = complete.size

                next_work = server.work = fixture.Work('gateway-after-abort')
                con, stream = fixture.gateway_request(address, model)
                with stream:
                    report['recovered'] = read_events(stream)
                con.close()
                verify_complete(report['recovered'], next_work.count)
            except Exception:
                log.flush()
                log.seek(0)
                print(log.read()[-5000:], file=sys.stderr)
                raise
            finally:
                stop_gateway(app)
        touched = path.read_text().splitlines() if path.exists() else []
        needed = (0, 0) if variant == 'control' else (4, 2)
        seen = touched.count('opened'), touched.count('complete')
        if seen != needed:
            raise RuntimeError(f'wanted {needed} opened/complete uploads, got {seen}: {touched}')
        report['upload_opens'], report['complete_uploads'] = seen
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('binary', type=Path)
    p.add_argument('--bun', type=Path, required=True)
    p.add_argument('--out', type=Path, required=True)
    a = p.parse_args()
    output = a.out.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    report = {}
    for variant in ('control', 'iterator'):
        print('verifying', variant, flush=True)
        report[variant] = check(a.binary.resolve(), a.bun.resolve(), output.parent, variant)
        output.write_text(json.dumps(report, indent=2) + '\n')
    for case in ('complete', 'truncated', 'recovered'):
        if report['control'][case] != report['iterator'][case]:
            raise RuntimeError(f'{case} differs: {report["control"][case]} vs {report["iterator"][case]}')
    print('Gateway backpressure, disconnect, >100 MiB SSE, truncation and recovery matched', flush=True)


if __name__ == '__main__':
    main()
