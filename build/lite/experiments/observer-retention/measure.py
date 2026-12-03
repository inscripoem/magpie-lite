#!/usr/bin/env python3
"""Pair Go + Bun process trees with two unmasked local plugins and OTLP on."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import benchmark as bench

PRIVATE = 'lite-probe-private-marker'
REAL = 'ordinary synthetic prompt without identities or credentials\n'
GROUPS = ('fixture-open-a', 'fixture-open-b')
FAKE = ('fakeco/fake-1', 'lite-fixture-alt/lite-fixture-alt-1')


def prompt(number, body_size):
    prefix = f'{PRIVATE} fixture entry {number:02d}\n'
    text = prefix + (REAL * ((body_size // len(REAL)) + 1))[:body_size - len(prefix)]
    return text


class Collector(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        payload = self.rfile.read(int(self.headers['Content-Length']))
        if self.path != '/v1/traces' or PRIVATE.encode() in payload:
            with self.server.lock:
                self.server.errors.append(f'unexpected trace path or private body: {self.path}')
            self.send_error(400)
            return
        inspected = []
        for rs in json.loads(payload)['resourceSpans']:
            for ss in rs['scopeSpans']:
                for span in ss['spans']:
                    attrs = {a['key']: a['value'] for a in span['attributes']}
                    item = attrs.get('langfuse.observation.input', {}).get('stringValue', '')
                    if item:
                        inspected.append({'bytes': len(item.encode()),
                                          'sample': 'fixture entry ' in item,
                                          'output': bool(attrs.get('langfuse.observation.output'))})
        with self.server.lock:
            self.server.traces += 1
            self.server.bodies.extend(inspected)
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        self.wfile.write(b'{}')


class Vendor(bench.Vendor):
    def do_POST(self):
        body = self.rfile.read(int(self.headers['Content-Length']))
        req = json.loads(body)
        text = req['messages'][-1]['content']
        prefix = text.split('\n', 1)[0]
        token = int(prefix.rsplit(' ', 1)[-1])
        expected = self.server.expected[token]
        key = self.headers.get('Authorization', '').removeprefix('Bearer ')
        allowed = (key in bench.FAKE_KEYS) if token % 2 == 0 else key == bench.ALT_KEY
        if not allowed or hashlib.sha256(text.encode()).hexdigest() != expected:
            self.send_error(400, 'unexpected synthetic body or account')
            return
        with self.server.account_lock:
            self.server.tokens.add(token)
        from io import BytesIO
        saved = self.rfile
        try:
            self.rfile = BytesIO(body)
            super().do_POST()
        finally:
            self.rfile = saved


def send(base, index, body_size, barrier=None):
    body = json.dumps({'model': f'group/{GROUPS[index % 2]}', 'stream': True,
                       'messages': [{'role': 'user', 'content': prompt(index, body_size)}]},
                      separators=(',', ':')).encode()
    if barrier:
        barrier.wait(timeout=30)
    start = time.monotonic()
    req = urllib.request.Request(base + '/v1/chat/completions', data=body,
                   headers={'Content-Type': 'application/json'})
    digest, events, done = hashlib.sha256(), 0, False
    with bench.OPENER.open(req, timeout=120) as response:
        first = response.read(1)
        first_byte = time.monotonic() - start
        buffer = first + response.readline()
        while buffer:
            if buffer.startswith(b'data:'):
                data = buffer[5:].strip()
                if data == b'[DONE]':
                    done = True
                else:
                    for choice in json.loads(data).get('choices', []):
                        content = choice.get('delta', {}).get('content')
                        if content:
                            digest.update(content.encode())
                            events += 1
            buffer = response.readline()
    if not done or events != bench.EVENTS or digest.hexdigest() != bench.EXPECTED_HASH:
        raise RuntimeError(f'unverified stream {index}: {events=}, {done=}')
    return {'first_byte_ms': first_byte * 1000, 'total_ms': (time.monotonic() - start) * 1000,
            'request_bytes': len(body)}


def run(binary, bun, root, concurrency, size, settle, want_bodies, run_id):
    upstream = ThreadingHTTPServer(('127.0.0.1', 0), Vendor)
    upstream.account_lock = threading.Lock()
    upstream.account_requests = {}
    upstream.expected = {i: hashlib.sha256(prompt(i, size).encode()).hexdigest()
                         for i in range(concurrency + 2)}
    upstream.tokens = set()
    collector = ThreadingHTTPServer(('127.0.0.1', 0), Collector)
    collector.lock = threading.Lock()
    collector.errors, collector.bodies, collector.traces = [], [], 0
    for server in (upstream, collector):
        threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with tempfile.TemporaryDirectory(prefix='home-', dir=root) as tmp:
            home = Path(tmp)
            env = bench.environment(home)
            addr = bench.free_address()
            vendor = f'http://127.0.0.1:{upstream.server_port}'
            env.update(MAGPIE_ADDR=addr, MAGPIE_BUN=str(bun), FAKE_BASE=vendor + '/v1',
                       FAKE_API=vendor + '/v1', GOMAXPROCS='4', MAGPIE_DRAIN='0',
                       HTTP_PROXY=vendor, HTTPS_PROXY=vendor, http_proxy=vendor, https_proxy=vendor,
                       NO_PROXY='127.0.0.1,localhost', no_proxy='127.0.0.1,localhost',
                       MAGPIE_OTEL_ENABLED='true', MAGPIE_OTEL_METRICS='false',
                       MAGPIE_OTEL_SESSIONS='false', MAGPIE_OTEL_BODIES=str(want_bodies).lower(),
                       MAGPIE_OTEL_BODIES_WHOLE='false',
                       MAGPIE_OTEL_ENDPOINT=f'http://127.0.0.1:{collector.server_port}')
            config = Path(env['XDG_CONFIG_HOME']) / 'magpie'
            config.mkdir(parents=True)
            accounts = dict(zip(('fakeco', 'fakeco#second', 'fakeco#third', 'lite-fixture-alt'),
                                (*bench.FAKE_KEYS, bench.ALT_KEY)))
            configs = {
                'settings': {'redact': True, 'redactModelOff': True, 'redactWords': [PRIVATE]},
                'providers': {'providers': [], 'groups': [
                    {'id': ident, 'name': ident, 'members': [model], 'redact': 'off'}
                    for ident, model in zip(GROUPS, FAKE)]},
                'plugins': {'plugins': [{'spec': str(path)} for path in (bench.FAKE_PLUGIN, bench.SECOND_PLUGIN)]},
                'plugin-auth': {name: {'type': 'api', 'key': key} for name, key in accounts.items()},
            }
            for name, value in configs.items():
                (config / (name + '.json')).write_text(json.dumps(value))
            log_path = root / (run_id + '.log')
            with log_path.open('w') as log:
                process = subprocess.Popen([str(binary), 'serve'], env=env, stdout=log, stderr=log)
                sampler = bench.Sampler(process.pid)
                try:
                    base = 'http://' + addr
                    bench.ready(process, base, ['fake-1', 'lite-fixture-alt-1'])
                    sampler.stage = 'warmup'
                    for index in range(2):
                        send(base, index, size)
                    sampler.stage = 'idle'
                    time.sleep(2)
                    sampler.stage = 'load'
                    barrier = threading.Barrier(concurrency)
                    with ThreadPoolExecutor(max_workers=concurrency) as pool:
                        results = [pool.submit(send, base, index, size, barrier)
                                   for index in range(2, concurrency + 2)]
                        latencies = [f.result() for f in results]
                    post = []
                    remaining = settle
                    while remaining:
                        elapsed = settle - remaining
                        duration = min(10, remaining)
                        name = f'settle-{elapsed}-{elapsed + duration}'
                        sampler.stage = name
                        time.sleep(duration)
                        post.append({'elapsed_seconds': elapsed + duration, **sampler.metrics(name)})
                        remaining -= duration
                    deadline = time.monotonic() + 15
                    while time.monotonic() < deadline:
                        with collector.lock:
                            traced = len(collector.bodies) >= concurrency + 2 if want_bodies else collector.traces > 0
                        if traced:
                            break
                        time.sleep(.25)
                    if collector.errors or not traced:
                        raise RuntimeError(f'missing sanitized OTLP traces: {collector.traces}, {collector.bodies}, {collector.errors}')
                    if want_bodies and any(not b['sample'] or not b['output'] for b in collector.bodies):
                        raise RuntimeError(f'missing exported input/output fields: {collector.bodies}')
                    if not want_bodies and collector.bodies:
                        raise RuntimeError('bodies exported when disabled')
                    if upstream.tokens != set(range(concurrency + 2)):
                        raise RuntimeError(f'missing exact provider request hashes: {upstream.tokens}')
                    with bench.OPENER.open(base + '/v1/magpie/heap', timeout=60) as response:
                        stats = json.loads(response.headers['X-Magpie-Heap-Stats'])
                        (root / (run_id + '.pb.gz')).write_bytes(response.read())
                    return {'concurrency': concurrency, 'startup_idle': sampler.metrics('idle'),
                            'load': sampler.metrics('load'), 'post_load_idle': post,
                            'post_gc_heap': stats, 'requests': latencies,
                            'verified_input_and_streams': len(upstream.tokens),
                            'verified_exported_previews': len(collector.bodies),
                            'export_posts': collector.traces, 'accounts': upstream.account_requests}
                finally:
                    if process.poll() is None:
                        process.terminate()
                        try:
                            process.wait(timeout=15)
                        except subprocess.TimeoutExpired:
                            process.kill()
                            process.wait()
                    sampler.finish()
    finally:
        for server in (collector, upstream):
            server.shutdown()
            server.server_close()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--control', type=Path, required=True)
    p.add_argument('--candidate', type=Path)
    p.add_argument('--bun', type=Path, required=True)
    p.add_argument('--size', type=int, default=2 << 20)
    p.add_argument('--concurrency', type=int, nargs='+', default=[5, 30])
    p.add_argument('--settle', type=int, default=50)
    p.add_argument('--trials', type=int, default=3)
    p.add_argument('--without-bodies', action='store_true')
    p.add_argument('--out', type=Path, required=True)
    a = p.parse_args()
    a.out.parent.mkdir(parents=True, exist_ok=True)
    binaries = {'control': a.control.resolve()}
    if a.candidate:
        binaries['candidate'] = a.candidate.resolve()
    result = {'measured_at_utc': datetime.now(timezone.utc).isoformat(), 'platform': platform.platform(),
              'concurrency': a.concurrency, 'prompt_content_bytes': a.size, 'pause_ms': 0,
              'post_load_idle_seconds': a.settle, 'otel_captured_bodies': not a.without_bodies,
              'response_content_bytes': bench.EVENTS * len(bench.TEXT), 'gomaxprocs': 4,
              'bun': {'version': subprocess.check_output([str(a.bun), '--version'], text=True).strip(),
                      'sha256': bench.digest_file(a.bun)},
              'binaries': {name: {'sha256': bench.digest_file(path), 'bytes': path.stat().st_size}
                           for name, path in binaries.items()}, 'runs': []}
    for trial in range(a.trials):
        pair = list(binaries.items())
        if trial % 2:
            pair.reverse()
        for concurrency in a.concurrency:
            for variant, path in pair:
                run_id = f'{a.out.stem}-{concurrency}-{trial + 1}-{variant}'
                print(run_id, flush=True)
                row = run(path, a.bun.resolve(), a.out.parent, concurrency, a.size, a.settle,
                          not a.without_bodies, run_id)
                result['runs'].append({'variant': variant, 'trial': trial + 1, **row})
                a.out.write_text(json.dumps(result, indent=2) + '\n')
                print('  PSS peak / settled / post-GC heap (MiB)',
                      *(round(n / 2**20, 2) for n in (row['load']['peak_pss_bytes'],
                        (row['post_load_idle'] or [row['startup_idle']])[-1]['median_pss_bytes'],
                        row['post_gc_heap']['liveHeap'])), flush=True)


if __name__ == '__main__':
    main()
