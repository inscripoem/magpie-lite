#!/usr/bin/env python3
"""Compare exact reply payloads and separately recorded usage for two Go builds."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
from urllib.request import Request

VENDOR_MODEL = 'fixture-upstream-accounting'
ERROR_TEXT = 'synthetic late accounting error'
USAGE = {
    'prompt_tokens': 91, 'completion_tokens': 13, 'total_tokens': 104,
    'prompt_tokens_details': {'cached_tokens': 17},
    'completion_tokens_details': {'reasoning_tokens': 5},
}
EXPECTED_USAGE = {'in': 74, 'out': 13, 'cache_read': 17, 'cache_write': 0, 'reasoning': 5}
RECORD_FIELDS = ('provider', 'model', 'req', 'served', 'response_id', 'status',
                 'err', 'err_type', 'stop', *EXPECTED_USAGE)
ROUTE_FIELDS = ('provider', 'model', 'status', 'error', 'done', 'tokens', 'out', 'reasoning', 'usage')


def packed(value):
    return json.dumps(value, separators=(',', ':'), ensure_ascii=False).encode('utf-8')


def event(payload, end=b'\r\n\r\n'):
    return b'data: ' + packed(payload) + end


def fixture_parts(response_id, failed):
    fields = {'id': response_id, 'object': 'chat.completion.chunk', 'model': VENDOR_MODEL}
    intro = b': synthetic transport and accounting\r\n' + event({
        **fields, 'choices': [{'index': 0, 'delta': {'content': '逐字保留 \"quoted\"\n'}, 'finish_reason': None}],
    })
    if failed:
        return intro, event({'error': {'message': ERROR_TEXT, 'type': 'server_error'}}, end=b'')
    return intro, event({**fields, 'choices': [{'index': 0, 'delta': {}, 'finish_reason': 'stop'}]}) + event({
        **fields, 'choices': [], 'usage': USAGE,
    }) + b'data: [DONE]\r\n\r\n'


def expected_names(parts, model):
    before = b'"model":' + packed(VENDOR_MODEL)
    after = b'"model":' + packed(model)
    return b''.join(parts).replace(before, after)


def wire_without_keepalives(wire):
    # Only the gateway's own exact SSE heartbeat is timing-dependent.
    return b''.join(line for line in wire.splitlines(keepends=True)
                    if line not in (b': keepalive\n', b': keepalive\r\n'))


def get_json(bench, base, path):
    with bench.OPENER.open(base + path, timeout=10) as response:
        return json.load(response)


def read_record(bench, base, response_id):
    until = time.monotonic() + 8
    while time.monotonic() < until:
        ledger = get_json(bench, base, '/v1/magpie/usage/requests?period=all&limit=20')
        matching = [row for row in ledger['rows'] if row.get('response_id') == response_id]
        if len(matching) > 1:
            raise RuntimeError(f'usage recorded {response_id} more than once')
        if matching:
            record = matching[0]
            route_id = record.get('route_id')
            if not route_id:
                raise RuntimeError('usage row is missing its route id')
            trace = get_json(bench, base, '/v1/magpie/trace')
            route = next((row for row in trace['routes'] if row['id'] == route_id and row['done']), None)
            if route is not None:
                usage_fields = {k: record.get(k) for k in RECORD_FIELDS}
                route_fields = {k: route.get(k) for k in ROUTE_FIELDS}
                return usage_fields, route_fields
        time.sleep(.05)
    raise RuntimeError(f'gateway never published usage/route for {response_id}')


def run_check(bench, binary, bun, transfer, directory):
    directory.mkdir(parents=True, exist_ok=False)

    class Vendor(bench.Vendor):
        def do_POST(self):
            self.rfile.read(int(self.headers.get('Content-Length', '0')))
            if self.headers.get('Authorization', '').removeprefix('Bearer ') not in (*bench.FAKE_KEYS, bench.ALT_KEY):
                self.send_error(403, 'expected one of the synthetic plugin accounts')
                return
            case = self.server.case
            if case is None:
                self.send_error(503, 'no fixture request expected')
                return
            prefix, suffix, first_read = case
            self.server.posts += 1
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream')
            self.send_header('Content-Length', str(len(prefix) + len(suffix)))
            self.end_headers()
            try:
                # Cut a JSON line between writes; allow the client to observe
                # its complete content before sending the ending frame.
                for before, after in ((0, 23), (23, len(prefix))):
                    self.wfile.write(prefix[before:after])
                    self.wfile.flush()
                if first_read.wait(timeout=8):
                    self.wfile.write(suffix)
                    self.wfile.flush()
                else:
                    self.close_connection = True
            except (BrokenPipeError, ConnectionResetError):
                pass

    with bench.ThreadingHTTPServer(('127.0.0.1', 0), Vendor) as vendor, \
            tempfile.TemporaryDirectory(prefix='magpie-lite-bench-') as tmp, \
            (directory/'gateway.log').open('w+') as log:
        vendor.daemon_threads = True
        vendor.case = None
        vendor.posts = 0
        thread = threading.Thread(target=vendor.serve_forever, daemon=True)
        thread.start()
        upstream = f'http://127.0.0.1:{vendor.server_port}'
        address = bench.free_address()
        base = 'http://' + address
        home = Path(tmp)
        env = bench.environment(home)
        env.pop('MAGPIE_NO_STATS', None)
        env.update(MAGPIE_ADDR=address, MAGPIE_BUN=str(bun), FAKE_BASE=upstream+'/v1',
                   FAKE_API=upstream+'/v1', GOMAXPROCS='4', MAGPIE_DRAIN='0',
                   HTTP_PROXY=upstream, HTTPS_PROXY=upstream, http_proxy=upstream,
                   https_proxy=upstream, NO_PROXY='127.0.0.1,localhost', no_proxy='127.0.0.1,localhost',
                   MAGPIE_LITE_NATIVE_UPLOAD_REPORT=str(directory/'carrier.log'))
        if transfer != 'control':
            env['MAGPIE_LITE_NATIVE_UPLOAD'] = transfer
        config = Path(env['XDG_CONFIG_HOME'])/'magpie'
        config.mkdir(parents=True)
        (config/'settings.json').write_bytes(packed({'noStats': False}))
        (config/'plugins.json').write_bytes(packed({'plugins': [
            {'spec': str(bench.FAKE_PLUGIN)}, {'spec': str(bench.SECOND_PLUGIN)},
        ]}))
        (config/'plugin-auth.json').write_bytes(packed({
            'fakeco'+suffix: {'type': 'api', 'key': 'synthetic-key'+suffix}
            for suffix in ('', '#second', '#third')
        } | {'lite-fixture-alt': {'type': 'api', 'key': bench.ALT_KEY}}))
        app = subprocess.Popen([str(binary), 'serve'], env=env, stdout=log, stderr=log)
        results = []
        try:
            providers = ('fakeco', 'lite-fixture-alt')
            models = bench.ready(app, base, ['fake-1', 'lite-fixture-alt-1'])
            for model, provider in zip(models, providers, strict=True):
                member = f"{provider}/{model.rsplit('/', 1)[-1]}"
                for failed in (False, True):
                    case_name = f'{provider}-{"late-error" if failed else "usage"}'
                    response_id = 'fixture-' + case_name
                    parts = fixture_parts(response_id, failed)
                    first_read = threading.Event()
                    vendor.case = (*parts, first_read)
                    request = Request(base + '/v1/chat/completions',
                        data=packed({'model': model, 'stream': True, 'stream_options': {'include_usage': True},
                                     'messages': [{'role': 'user', 'content': 'synthetic accounting fixture'}]}),
                        headers={'Content-Type': 'application/json', 'X-Magpie-Response-Model': 'member'})
                    with bench.OPENER.open(request, timeout=12) as response:
                        first = response.read(1)
                        first_read.set()
                        if response.status != 200 or not first:
                            raise RuntimeError(f'{case_name}: full HTTP response with initial content required')
                        wire = first + response.read()
                    (directory/(case_name+'.sse')).write_bytes(wire)
                    normalized = wire_without_keepalives(wire)
                    if normalized != expected_names(parts, member):
                        raise RuntimeError(f'{case_name}: wire bytes differ from the expected member rewrite; see saved SSE')
                    usage, route = read_record(bench, base, response_id)
                    if usage['provider'] != provider or usage['status'] != 200 or route['status'] != 200:
                        raise RuntimeError(f'{case_name}: wrong account route or ledger status {usage}, {route}')
                    if failed:
                        if usage['err'] != ERROR_TEXT or usage['err_type'] != 'server_error' or route['error'] != ERROR_TEXT:
                            raise RuntimeError(f'{case_name}: late error not kept by original accounting')
                    elif any(usage[key] != v for key, v in EXPECTED_USAGE.items()) or usage['err'] or route['error']:
                        raise RuntimeError(f'{case_name}: wrong usage or unexpected error {usage}, {route}')
                    results.append({'case': case_name, 'response_sha256': hashlib.sha256(normalized).hexdigest(),
                                    'usage': usage, 'route': route})
            if vendor.posts != len(results):
                raise RuntimeError(f'unexpected vendor request count {vendor.posts} for {len(results)} responses')
            notices = directory/'carrier.log'
            events = notices.read_text().splitlines() if notices.is_file() else []
            expected_uploads = 0 if transfer == 'control' else len(results)
            if events.count('opened') != expected_uploads or events.count('complete') != expected_uploads:
                raise RuntimeError(f'{transfer}: wrong carrier completion path {events}')
            return results
        finally:
            vendor.case = None
            if app.poll() is None:
                app.terminate()
                try:
                    app.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    app.kill()
                    app.wait(timeout=5)
            vendor.shutdown()
            thread.join(timeout=2)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', type=Path, default=Path(__file__).resolve().parents[4])
    parser.add_argument('--baseline', type=Path, required=True)
    parser.add_argument('--candidate', type=Path, required=True)
    parser.add_argument('--bun', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--transfer', choices=('control', 'iterator', 'socket'), default='iterator')
    args = parser.parse_args()
    sys.path.insert(0, str(args.repo.resolve()/'build/lite'))
    import benchmark as bench

    work = args.out.resolve()
    work.mkdir(parents=True, exist_ok=False)
    output = {}
    for name, binary in (('baseline', args.baseline), ('candidate', args.candidate)):
        output[name] = run_check(bench, binary.resolve(strict=True), args.bun.resolve(strict=True), args.transfer, work/name)
        (work/'result.json').write_text(json.dumps(output, indent=2) + '\n')
    if output['baseline'] != output['candidate']:
        raise RuntimeError(f'wire, usage or routing differed; see {work/"result.json"}')
    print(f'{args.transfer}: {len(output["candidate"])} wire and accounting comparisons passed')


if __name__ == '__main__':
    main()
