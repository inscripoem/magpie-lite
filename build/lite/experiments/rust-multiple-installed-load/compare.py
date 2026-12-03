#!/usr/bin/env python3
"""Prepared Linux four-account/two-plugin load comparison; no default run.

inspect: static source/input review only. preflight: explicitly launch four
small streams. run: explicitly run the fixed five alternating30-stream pairs.
All application execution still requires the parent task's exclusive slot.
"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import secrets
import signal
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
PINS = {
    'go': '362b4683bee4964a23abb4a5d621a93e7ba721ca611620fe702411ca380163e1',
    'rust': '4896d6059449cc32aaae576a760b8f2436b51e7d9522b2af66f8f7868c593e85',
    'bun': 'a83d263767d839e4d2649ca8e35d07159c7afc99afdc96d731ced29e056dda0c',
    'catalog': '39bc367138d954d64ee61dafa3d591a8a7d638a28a84f58b9e160b1bd9da4f91',
    'rust_host': 'be1178a2cff738dcf55f1b70b7d1f86e61a6b209381b9c0d599d25965818a88f',
}
GO_HOST = '126add51950508571124cd1b410c1bae4d4bb46f8b7a5e65b73126b70529befc'
REFERENCE_SHA = '57ef101f0c3084ae698711e33c2721c28d70d15f12db066cabcf56b5c5ee2c5d'
LOGIN_SHA = 'd0c839c762b94e36235eee2ccec1a676e88dab832dc509494ce6fc53edc44cdb'
OAUTH_EXPIRES = 4102444800000  # 2100-01-01T00:00:00Z; within JS Date TimeClip.
PAIR_ORDER = [('go', 'rust'), ('rust', 'go'), ('go', 'rust'), ('rust', 'go'), ('go', 'rust')]


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def pinned_module(relative, expected, name):
    path = REPO / relative
    require(sha(path) == expected, 'a reused frozen helper changed: ' + relative)
    spec = importlib.util.spec_from_file_location(name, path)
    value = importlib.util.module_from_spec(spec)
    sys.modules[name] = value
    spec.loader.exec_module(value)
    return value


multi = pinned_module('build/lite/experiments/rust-multiple-installed/contract.py',
                      'edf6b3ccb1cf5b29f20daa8f22f057ab23619d6914e550a034e0a10a1aebb049', 'dual_contract')
old = pinned_module('build/lite/experiments/rust-installed-provider/compare.py',
                    '9003ea7d36d79351b97b242057fa467b900781b553fc9e2ad93c64a1eeb02529', 'single_load_helpers')
sys.path.insert(0, str(REPO / 'build/lite'))
require(sha(REPO / 'build/lite/benchmark.py') == '2a53024b2bfd732b7ebcc64d08732a129ac4c85072f0b32480e83d5f2d6a07be',
        'the standard TEXT/events/proc sampler helper changed')
import benchmark as bench
from sandbox import environment
from ownership import Scope

require(len(bench.TEXT.encode()) == 4096 and bench.EVENTS == 1024 and old.READ_SIZE == 16384 and old.READ_PAUSE == .005,
        'the standard30x4MiB slow-consumer contract changed')


def reference(path):
    require(sha(path / 'result.json') == REFERENCE_SHA and sha(path / 'logins.boot.json') == LOGIN_SHA,
            'the sealed actual Go reference/login bytes changed')
    value = json.loads((path / 'result.json').read_bytes())
    require(value['status'] == 'passed' and value['mode'] == 'go' and value['binarySHA256'] == PINS['go']
            and value['bunSHA256'] == PINS['bun'], 'use the actual fixed B6 Go two-plugin reference')
    rows = value['coldAccounts']
    require(len(rows) == 4 and all(row['on'] for row in rows), 'the original four accounts must all be enabled')
    fake = multi.base.account_map({'object': 'list', 'data': [row for row in rows if row['provider'] == 'fakeco']})
    by_user = {row['user']: row for row in rows if row['provider'] == 'renewco'}
    roster = [
        ('fake-few', 'fakeco', 'fakeco', 'few', fake['few'], 'fakeco/fake-1'),
        ('renew-one', 'renewco', 'renewco', 'synthetic-renew-one', by_user['one@renew'], 'renewco/renew-1'),
        ('fake-many', 'fakeco', 'fakeco#2', 'many-4567', fake['many-4567'], 'fakeco/fake-1'),
        ('renew-two', 'renewco', 'renewco#2', 'synthetic-renew-two', by_user['two@renew'], 'renewco/renew-1'),
    ]
    result = []
    for role, provider, slot, credential, row, model in roster:
        require(row['provider'] == provider and row['pin'] == provider + '/' + row['id'], 'the original Go pin is invalid')
        result.append({'role': role, 'provider': provider, 'slot': slot, 'credential': credential,
                       'id': row['id'], 'pin': row['pin'], 'model': model, 'user': row['user']})
    blob = (path / 'logins.boot.json').read_bytes()
    original = json.loads(blob)
    require(len(original) == 4 and {row['home'] for row in original} == {row['slot'] for row in result},
            'the original Go login blob must contain exactly the same four slots')
    return result, blob


def jobs(bindings, count, *, warmup=False):
    require(count in (4, 30), 'the preflight uses four; the standard load uses exactly30')
    prefix = 'warmup' if warmup else 'request'
    return [{**bindings[index % 4], 'message': f'synthetic dual B6 {prefix} {index:02d}'} for index in range(count)]


def expected_wire(model, count):
    event, finish = old.events(model, bench.TEXT)
    frame = b'data: ' + multi.base.encode(event) + b'\n\n'
    tail = b'data: ' + multi.base.encode(finish) + b'\n\ndata: [DONE]\n\n'
    value = hashlib.sha256()
    for _ in range(count):
        value.update(frame)
    value.update(tail)
    return value.hexdigest()


def verify_vendor(calls, planned):
    expected = {job['message']: job for job in planned}
    require(Counter(call['message'] for call in calls) == Counter(expected.keys()), 'duplicate, missing or unexpected actual vendor request')
    for call in calls:
        job = expected[call['message']]
        require(call['authorization'] == 'Bearer ' + job['credential'] and call['model'] == job['model'].split('/', 1)[1]
                and call['path'] == '/v1/chat/completions', 'actual plugin used a wrong credential/endpoint/model')
        if job['provider'] == 'fakeco':
            require(call['plugin_model'] == 'fake-1', 'FakeCo chat.headers did not observe the correct model')
            scope = ['fake-1'] if job['role'] == 'fake-few' else sorted(['fake-1', 'fake-before', 'fake-claude', 'fake-gemini'])
            require(call['plugin_models'] == scope, 'a FakeCo loader crossed account model scopes')
        else:
            require(call['plugin_model'] is None and call['plugin_models'] is None, 'RenewCo used FakeCo loader/header state')
    return dict(Counter(expected[call['message']]['role'] for call in calls))


def source_class(planned, event_count):
    by_message = {job['message']: job for job in planned}

    class Vendor(multi.base.Vendor):
        protocol_version = 'HTTP/1.1'

        def do_POST(self):
            size = int(self.headers.get('Content-Length', '0'))
            if not 0 < size <= 16384:
                self.send_error(403, 'unexpected synthetic request size')
                return
            request = json.loads(self.rfile.read(size))
            message = request.get('messages', [{}])[0].get('content')
            raw_models = self.headers.get('x-models')
            call = {'message': message, 'path': self.path, 'authorization': self.headers.get('Authorization'),
                    'model': request.get('model'), 'plugin_model': self.headers.get('x-plugin-model'),
                    'plugin_models': sorted(raw_models.split(',')) if raw_models is not None else None,
                    'request': request}
            with self.server.lock:
                self.server.calls.append(call)
            job = by_message.get(message)
            if job is None or request.get('stream') is not True or len(request.get('messages', [])) != 1:
                self.send_error(403, 'unexpected synthetic job/stream shape')
                return
            try:
                verify_vendor([call], [job])
            except RuntimeError:
                self.send_error(403, 'wrong synthetic account/endpoint/model/scope')
                return
            event, finish = old.events(request['model'], bench.TEXT)
            frame = b'data: ' + multi.base.encode(event) + b'\n\n'
            tail = b'data: ' + multi.base.encode(finish) + b'\n\ndata: [DONE]\n\n'
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream')
            count = job.get('event_count', event_count)
            self.send_header('Content-Length', str(count * len(frame) + len(tail)))
            self.end_headers()
            try:
                for _ in range(count):
                    self.wfile.write(frame)
                self.wfile.write(tail)
            except (BrokenPipeError, ConnectionResetError):
                pass
    return Vendor


class Sampler(bench.Sampler):
    def __init__(self, pid):
        self.boundaries = [{'stage': 'startup', 'time': time.monotonic()}]
        self.ended = None
        super().__init__(pid)

    def mark(self, stage):
        self.boundaries.append({'stage': stage, 'time': time.monotonic()})
        self.stage = stage

    def finish(self):
        super().finish()
        if self.ended is None:
            self.ended = time.monotonic()

    def timing(self):
        stages = {}
        for index, boundary in enumerate(self.boundaries):
            end = self.boundaries[index + 1]['time'] if index + 1 < len(self.boundaries) else self.ended
            rows = [row for row in self.rows if row['stage'] == boundary['stage']]
            starts = [row['snapshot_begin'] for row in rows]
            points = [boundary['time'], *starts, end]
            stages[boundary['stage']] = {'begin': boundary['time'], 'end': end, 'samples': len(rows),
                'maxSampleStartGapSeconds': max((max(0, b - a) for a, b in zip(points, points[1:])), default=0),
                'maxSnapshotDurationSeconds': max((r['snapshot_end'] - r['snapshot_begin'] for r in rows), default=0)}
        return stages

    def sample(self):
        try:
            while not self.stop.is_set():
                stage, begin = self.stage, time.monotonic()
                processes = bench.snapshot(self.pid)
                end = time.monotonic()
                for process in processes:
                    self.known[process['pid']] = process['born']
                self.rows.append({'time': end, 'snapshot_begin': begin, 'snapshot_end': end,
                                  'stage': stage, 'processes': processes})
                self.stop.wait(.1)
        except Exception as error:
            self.failure = error
            self.stop.set()


def check_auth(path, expected_sha):
    blob = path.read_bytes()
    require(hashlib.sha256(blob).hexdigest() == expected_sha, 'stable synthetic auth changed while measuring')
    auth = json.loads(blob)
    expiry = {slot: auth[slot]['expires'] for slot in ('renewco', 'renewco#2')}
    require(set(expiry.values()) == {OAUTH_EXPIRES}, 'actual runtime OAuth expiry differs or changed')
    return expiry


def stable_auth():
    auth = {slot: {'type': 'api', 'key': key} for key, slot in multi.base.ACCOUNTS.items()}
    auth.update(json.loads(json.dumps(multi.RENEW_AUTH)))
    for slot in ('renewco', 'renewco#2'):
        auth[slot]['expires'] = OAUTH_EXPIRES
    return multi.base.encode(auth)


def usage_evidence(config):
    path = config / 'usage.jsonl'
    if not path.exists():
        return {'usageJournalExists': False, 'coreParity': 'Rust prototype has no Go local request/usage persistence'}
    digest, lines = hashlib.sha256(), 0
    with path.open('rb') as file:
        for line in file:
            digest.update(line)
            lines += 1
    return {'usageJournalExists': True, 'bytes': path.stat().st_size,
            'sha256': digest.hexdigest(), 'lines': lines,
            'coreParity': 'Go local request/usage persistence is enabled; noStats only controls external telemetry'}


def cleanup(process, known, scope=None):
    if scope is None:
        raise RuntimeError('no verified subreaper/pidfd scope; refusing unsafe cleanup')
    return scope.stop(process)


def host_identity(process_pid, bun, expected_host):
    nodes = bench.snapshot(process_pid)
    children = [node for node in nodes if node['pid'] != process_pid]
    require(len(children) == 1, 'a steady run must include every child and exactly one actual Bun host')
    child = children[0]
    require(Path(f"/proc/{child['pid']}/exe").stat().st_ino == bun.stat().st_ino and
            Path(f"/proc/{child['pid']}/exe").stat().st_dev == bun.stat().st_dev, 'actual Bun ELF differs')
    argv = Path(f"/proc/{child['pid']}/cmdline").read_bytes().split(b'\0')
    scripts = [Path(arg.decode()) for arg in argv if arg and
               (Path(arg.decode()).name == 'host.js' or Path(arg.decode()).name.startswith('host-'))]
    require(len(scripts) == 1 and sha(scripts[0]) == expected_host, 'actual Bun host source differs')
    return {'pid': child['pid'], 'born': child['born'], 'binarySHA256': PINS['bun'],
            'hostSHA256': sha(scripts[0]), 'hostPath': str(scripts[0])}


@contextmanager
def launch(args, mode, directory, origin, login_blob, result):
    profile_nonce = secrets.token_hex(16)
    with tempfile.TemporaryDirectory(prefix=f'magpie-lite-bench-{profile_nonce}-') as folder:
        home = Path(folder).resolve()
        env = environment(home)
        config = Path(env['XDG_CONFIG_HOME']) / 'magpie'
        config.mkdir(parents=True, exist_ok=True)
        multi.seed(config)  # unchanged exact B6 modules/package manifests
        env.pop("MAGPIE_NO_STATS", None)
        (config / "settings.json").write_bytes(multi.base.encode({"noStats": False}))
        auth_path = config / 'plugin-auth.json'
        auth_path.write_bytes(stable_auth())
        (config / 'logins.json').write_bytes(login_blob)
        auth_sha = sha(auth_path)
        address = bench.free_address()
        key, nonce = secrets.token_hex(16), secrets.token_hex(16)
        renew_log, upload_log = home / 'renewals.log', directory / 'uploads.txt'
        env.update(MAGPIE_ADDR=address, MAGPIE_BUN=str(args.bun), GOMAXPROCS='4', MAGPIE_DRAIN='0',
            FAKE_BASE=origin + '/v1', FAKE_API=origin + '/v1', FAKE_MODELS=origin + '/models',
            FAKE_MODELS_LOG=str(home / 'models-hooks.log'), RENEW_LOG=str(renew_log),
            HTTP_PROXY=origin, HTTPS_PROXY=origin, http_proxy=origin, https_proxy=origin,
            NO_PROXY='127.0.0.1,localhost', no_proxy='127.0.0.1,localhost',
            MAGPIE_LITE_NATIVE_UPLOAD_REPORT=str(upload_log))
        if mode == 'go':
            command = [str(args.go), 'serve']
        else:
            env.update(MAGPIE_LITE_RUST_FIXTURE='1', MAGPIE_LITE_RUST_PROVIDER_COMPAT='1',
                MAGPIE_LITE_RUST_COMPAT_HOST='socket', MAGPIE_LITE_RUST_CATALOG=str(args.catalog),
                MAGPIE_LITE_RUST_HOST=str(args.rust_host), MAGPIE_LITE_RUST_ROSTER_KEY=key,
                MAGPIE_LITE_RUST_ROSTER_NONCE=nonce, MAGPIE_LITE_RUST_PERSIST_ACCOUNTS='1',
                MAGPIE_LITE_NATIVE_UPLOAD='socket')
            command = [str(args.rust), 'serve']
        result['initialState'] = {'goLoginSHA256': hashlib.sha256(login_blob).hexdigest(),
            'authSHA256': auth_sha, 'oauthExpires': OAUTH_EXPIRES,
            'authSource': 'sealed dual-contract seed plus only two2100 expiry replacements',
            'seedHelperSHA256': 'edf6b3ccb1cf5b29f20daa8f22f057ab23619d6914e550a034e0a10a1aebb049'}
        (directory / 'initial-plugin-auth.json').write_bytes(auth_path.read_bytes())
        (directory / 'initial-logins.json').write_bytes(login_blob)
        result['command'] = command
        result['extraWebService'] = False
        result['privacy'] = {'noStats': False, 'MAGPIE_NO_STATS': 'unset', 'DO_NOT_TRACK': env['DO_NOT_TRACK']}
        with (directory / 'gateway.log').open('w+') as log:
            process = sampler = scope = None
            known, errors, primary = {}, [], None
            try:
                scope = Scope(home, args.bun, getattr(args, mode), GO_HOST if mode == "go" else PINS["rust_host"])
                process = subprocess.Popen(command, env=env, stdout=log, stderr=log, start_new_session=True)
                scope.register(process)
                try:
                    known[process.pid] = bench.process_stat(process.pid)[1]
                except (FileNotFoundError, ProcessLookupError):
                    pass
                sampler = Sampler(process.pid)  # construction is inside the cleanup boundary
                sampler.known.update(known)
                yield SimpleNamespace(process=process, sampler=sampler, gateway=multi.base.Client(address),
                    config=config, auth_path=auth_path, auth_sha=auth_sha, renew_log=renew_log, upload_log=upload_log)
            except BaseException as error:
                primary = error
            finally:
                # No sampling, file-write or sanitization error may skip the
                # owned-process teardown, even when the gateway already exited.
                if sampler is not None:
                    try:
                        sampler.finish()
                    except BaseException as error:
                        errors.append(error)
                    try:
                        known.update(sampler.known)
                    except BaseException as error:
                        errors.append(error)
                if process is not None:
                    try:
                        for node in bench.snapshot(process.pid):
                            known[node['pid']] = node['born']
                    except BaseException as error:
                        errors.append(error)
                    try:
                        result['cleanup'] = cleanup(process, known, scope)
                    except BaseException as error:
                        errors.append(error)
                        result['cleanup'] = {'allExited': False, 'cleanupError': repr(error)}
                if sampler is not None:
                    try:
                        save(directory / 'samples.json', sampler.rows)
                        result['sampleTiming'] = sampler.timing()
                    except BaseException as error:
                        errors.append(error)
                try:
                    log.seek(0)
                    value = log.read().replace(key, '[fixture key]').replace(nonce, '[fixture nonce]')
                    log.seek(0)
                    log.write(value)
                    log.truncate()
                    for name in ('plugin-auth.json', 'logins.json'):
                        (directory / ('final-' + name)).write_bytes((config / name).read_bytes())
                    if renew_log.exists():
                        (directory / 'renewals.log').write_bytes(renew_log.read_bytes())
                except BaseException as error:
                    errors.append(error)
            if primary is not None:
                errors.insert(0, primary)
            if errors:
                result['executionErrors'] = [repr(error) for error in errors]
                if len(errors) == 1:
                    raise errors[0]
                raise BaseExceptionGroup('benchmark body/teardown/artifact failures', errors)


def request(job, gateway, gate, event_count, digest, pause=.005):
    # Same strict content/finish/DONE protocol as the frozen standard client;
    # pause is explicit so sequential warmups use the original no-pause policy.
    import urllib.request
    expected_content, expected_finish = old.events(job['model'], bench.TEXT)
    encoded = multi.base.encode({'model': job['model'], 'stream': True,
                                 'messages': [{'role': 'user', 'content': job['message']}]})
    req = urllib.request.Request(gateway.origin + multi.base.CHAT, data=encoded,
          headers={'Content-Type': 'application/json', 'X-Magpie-Account': job['pin']})
    gate.wait(timeout=30)
    start = time.monotonic()
    text_sha, wire_sha = hashlib.sha256(), hashlib.sha256()
    content_events = finish_events = terminal_events = 0
    with bench.OPENER.open(req, timeout=120) as response:
        require(response.status == 200 and response.headers.get_content_type() == 'text/event-stream', 'stream did not start as200 SSE')
        data = response.read(1)
        first_byte = time.monotonic()
        wire_sha.update(data)
        while True:
            part = response.read(16384)
            if not part:
                break
            wire_sha.update(part)
            data += part
            while b'\n' in data:
                line, data = data.split(b'\n', 1)
                line = line.removesuffix(b'\r')
                if not line or line.startswith(b':'):
                    continue
                require(line.startswith(b'data: ') and terminal_events == 0, 'unexpected/trailing SSE line')
                raw = line.removeprefix(b'data: ')
                if raw == b'[DONE]':
                    require(content_events == event_count and finish_events == 1, 'stream ended before all events')
                    terminal_events += 1
                    continue
                value = json.loads(raw)
                if value == expected_content:
                    require(content_events < event_count and finish_events == 0, 'extra/reordered content event')
                    content_events += 1
                    text_sha.update(value['choices'][0]['delta']['content'].encode())
                else:
                    require(value == expected_finish and finish_events == 0 and content_events == event_count,
                            'the gateway changed an SSE event')
                    finish_events += 1
            if pause:
                time.sleep(pause)
    require(not data and terminal_events == 1 and text_sha.hexdigest() == digest, 'missing valid end/text bytes')
    require(wire_sha.hexdigest() == expected_wire(job['model'], event_count), 'full public SSE wire SHA differs')
    return {'pin': job['pin'], 'first_byte_ms': (first_byte - start) * 1000,
        'total_ms': (time.monotonic() - start) * 1000, 'text_sha256': text_sha.hexdigest(),
        'wire_sha256': wire_sha.hexdigest(), 'content_events': content_events,
        'finish_events': finish_events, 'terminal_events': terminal_events,
        'role': job['role'], 'slot': job['slot'], 'provider': job['provider'], 'model': job['model'], 'message': job['message']}


def run_case(args, mode, directory, bindings, login_blob, event_count, count, *, measured):
    directory.mkdir()
    planned = jobs(bindings, count)
    warmup = [{**job, 'event_count': 1024} for job in jobs(bindings, 4, warmup=True)]
    for job in planned:
        job['event_count'] = event_count
    result = {'passed': False, 'mode': mode, 'measured': measured, 'transport': 'framed' if mode == 'go' else 'socket',
              'scope': 'complete candidate path; gateway implementation and transport both differ',
              'binarySHA256': PINS[mode], 'eventCount': event_count, 'contentBytesPerStream': 4096 * event_count,
              'planned': planned, 'warmupPlanned': warmup}
    text = hashlib.sha256()
    for _ in range(event_count):
        text.update(bench.TEXT.encode())
    primary = None
    try:
        with multi.base.local_vendor(source_class([*warmup, *planned], event_count)) as (vendor, origin):
            with launch(args, mode, directory, origin, login_blob, result) as live:
                def ready():
                    models = multi.models(live.gateway)
                    return {row['id'].split('/', 1)[0] for row in models['data']} == multi.PROVIDERS and models
                result['models'] = multi.base.wait(live.process, 'both actual provider catalogs', ready)
                accounts = multi.accounts(live.gateway)
                require({row['pin'] for row in accounts} == {row['pin'] for row in bindings}
                        and all(row['on'] for row in accounts), 'the four actual original Go pins differ')
                result['accounts'] = accounts
                result['actualBun'] = host_identity(live.process.pid, args.bun, GO_HOST if mode == 'go' else PINS['rust_host'])
                live.sampler.known[result['actualBun']['pid']] = result['actualBun']['born']
                result['actualOAuthExpiry'] = {'ready': check_auth(live.auth_path, live.auth_sha)}
                live.sampler.mark('warmup')
                no_gate = SimpleNamespace(wait=lambda timeout: None)
                warm_digest = hashlib.sha256(bench.TEXT.encode() * 1024).hexdigest()
                result['warmupFlows'] = [request(job, live.gateway, no_gate, 1024, warm_digest, pause=0) for job in warmup]
                with vendor.lock:
                    result['warmupVendorCalls'] = list(vendor.calls)
                verify_vendor(result['warmupVendorCalls'], warmup)
                result['actualOAuthExpiry']['afterWarmup'] = check_auth(live.auth_path, live.auth_sha)
                live.sampler.mark('idle')
                time.sleep(2)
                result['actualOAuthExpiry']['beforeLoad'] = check_auth(live.auth_path, live.auth_sha)
                gate = threading.Barrier(count)
                live.sampler.mark('load')
                with ThreadPoolExecutor(max_workers=count) as pool:
                    pending = [pool.submit(request, job, live.gateway, gate, event_count, text.hexdigest()) for job in planned]
                    result['flows'] = [future.result() for future in pending]
                live.sampler.mark('rest')
                result['actualOAuthExpiry']['afterLoad'] = check_auth(live.auth_path, live.auth_sha)
                require(not live.renew_log.exists() or not live.renew_log.read_bytes(), 'an OAuth refresh ran during the stable workload')
                result['renewals'] = []
                with vendor.lock:
                    all_calls = list(vendor.calls)
                verify_vendor(all_calls, [*warmup, *planned])
                result['vendorCalls'] = all_calls[len(warmup):]
                result['vendorCounts'] = verify_vendor(result['vendorCalls'], planned)
                time.sleep(1)
                live.sampler.finish()
                require(live.sampler.failure is None, 'complete process-tree sampling failed')
                old.verify_tree(multi.base, live.sampler, args.bun)
                require(host_identity(live.process.pid, args.bun, GO_HOST if mode == 'go' else PINS['rust_host']) == result['actualBun'],
                        'the actual Bun identity/source changed during the workload')
                if measured:
                    result['memory'] = {stage: live.sampler.metrics(stage)
                        if any(row['stage'] == stage for row in live.sampler.rows) else {'samples': 0}
                        for stage in ('startup', 'warmup', 'idle', 'load', 'rest')}
                    require(result['memory']['idle']['samples'] and result['memory']['load']['samples'], 'missing idle/load measurements')
                result['uploads'] = multi.base.verify_upload_events(live.upload_log, result['transport'], count + 4)
                result['localUsageEvidence'] = usage_evidence(live.config)
                result['compatibilityLimit'] = 'Rust lacks Go local request/usage persistence; measured Rust path is a restricted prototype lower bound'
        require(result['cleanup']['allExited'], 'a sampled actual gateway/Bun/helper process was left running')
        require(not result['cleanup']['rootExitedBeforeCleanup'], 'the gateway crashed before cleanup; run invalid even if descendants were stopped')
        result['passed'] = True
    except BaseException as error:
        primary = error
    finally:
        try:
            save(directory / 'load.json', result)
        except BaseException as error:
            if primary is not None:
                raise BaseExceptionGroup('benchmark failure and final result-write failure', [primary, error])
            raise
    if primary is not None:
        raise primary
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('action', choices=['inspect', 'preflight', 'run'])
    for name in ['go', 'rust', 'bun', 'catalog', 'rust-host', 'reference']:
        parser.add_argument('--' + name, dest=name.replace('-', '_'), type=Path, required=True)
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    for name in ['go', 'rust', 'bun', 'catalog', 'rust_host', 'reference']:
        setattr(args, name, getattr(args, name).resolve(strict=True))
    for name, expected in PINS.items():
        require(sha(getattr(args, name)) == expected, 'a fixed binary/catalog/carrier input differs: ' + name)
    bindings, login_blob = reference(args.reference)
    plan = jobs(bindings, 30)
    overview = {'status': 'prepared-inputs-only', 'accountCounts': dict(Counter(job['role'] for job in plan)),
                'providerCounts': dict(Counter(job['provider'] for job in plan)), 'oauthExpires': OAUTH_EXPIRES,
                'pairOrder': PAIR_ORDER, 'contentBytesPerStream': 4194304, 'readBytes': 16384, 'pauseSeconds': .005,
                'attribution': 'whole Go-framed path vs Rust-socket path; not a language-only comparison'}
    if args.action == 'inspect':
        print(json.dumps(overview, indent=2))
        return
    require(args.out is not None and not args.out.exists(), 'use a new output directory')
    args.out = args.out.resolve()
    args.out.mkdir(parents=True)
    save(args.out / 'plan.json', overview)
    summary = {'complete': False, 'action': args.action, 'pins': PINS, 'runs': []}
    main_error = None
    try:
        pairs = [('go', 'rust')] if args.action == 'preflight' else PAIR_ORDER
        measured = args.action == 'run'
        for number, modes in enumerate(pairs, 1):
            for mode in modes:
                folder = args.out / f'{number:02d}-{mode}'
                value = run_case(args, mode, folder, bindings, login_blob, 1024 if measured else 4,
                                 30 if measured else 4, measured=measured)
                summary['runs'].append({'pair': number, 'mode': mode, 'file': folder.name + '/load.json'})
                print(json.dumps({'pair': number, 'mode': mode, 'passed': value['passed'], 'actualBunPID': value['actualBun']['pid']}), flush=True)
        summary['complete'] = True
    except BaseException as error:
        main_error = error
    finally:
        try:
            save(args.out / 'summary.json', summary)
        except BaseException as error:
            if main_error is not None:
                raise BaseExceptionGroup('cohort failure and summary-write failure', [main_error, error])
            raise
    if main_error is not None:
        raise main_error


if __name__ == '__main__':
    main()
