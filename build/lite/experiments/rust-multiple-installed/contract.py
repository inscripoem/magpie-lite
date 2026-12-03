#!/usr/bin/env python3
"""Two unchanged upstream plugins, four accounts, real B6 Go/Rust gateways.

Only synthetic credentials and private loopback vendors are used. This first
gate is a functional differential, not a resource benchmark or a general
compatibility claim. All evidence is retained in a new output directory.
"""
import argparse
from contextlib import contextmanager
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace


HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
OLD = HERE.parent / 'rust-installed-provider/provider_differential.py'
OLD_SHA = '52d23cda01efbd47071c200d35b984040e08c7b96d3f851e86a255ac0a6e81f8'
GO_SHA = '362b4683bee4964a23abb4a5d621a93e7ba721ca611620fe702411ca380163e1'
B77_SHA = 'b77e99093aac7ffae62e79ea55945406c0f5c353a2f29ba54e219e7b341a22c5'
BUN_SHA = 'a83d263767d839e4d2649ca8e35d07159c7afc99afdc96d731ced29e056dda0c'
RENEW_SOURCE = 'internal/plugin/testdata/renew/index.js'
RENEW_SHA = '6bff446afea6d96c26a963d4fe2c1cbbfbca6d93559e58b750f0c2970633a893'
RENEW_PACKAGE = '@fixture/opencode-renew'
RENEW_SPEC = RENEW_PACKAGE + '@1.2.3'
RENEW_AUTH = {
    'renewco': {'type': 'oauth', 'refresh': 'r-ok-one', 'access': 'synthetic-renew-one',
                'expires': 9000000000000000, 'accountId': 'one@renew'},
    'renewco#2': {'type': 'oauth', 'refresh': 'r-ok-two', 'access': 'synthetic-renew-two',
                  'expires': 9000000000000000, 'accountId': 'two@renew'},
}
PROVIDERS = {'fakeco', 'renewco'}


def require(ok, why):
    if not ok:
        raise RuntimeError(why)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


require(sha(OLD) == OLD_SHA, 'the reused installed-provider helpers changed')
spec = importlib.util.spec_from_file_location('installed_provider_b6', OLD)
base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def seed(config):
    base.seed(REPO, config)
    package = config / 'plugins/node_modules' / RENEW_PACKAGE
    (package / 'lib').mkdir(parents=True)
    source = base.source_file(REPO, RENEW_SOURCE)
    require(len(source) == 2178 and hashlib.sha256(source).hexdigest() == RENEW_SHA,
            'the second module differs from upstream B6 RenewPlugin')
    (package / 'lib/provider.js').write_bytes(source)
    (package / 'package.json').write_bytes(base.encode({
        'name': RENEW_PACKAGE, 'version': '1.2.3', 'type': 'module',
        'exports': {'./server': {'import': './lib/provider.js'}},
    }))
    (config / 'plugins.json').write_bytes(base.encode({'plugins': [{'spec': base.SPEC}, {'spec': RENEW_SPEC}]}))
    auth = {slot: {'type': 'api', 'key': key} for key, slot in base.ACCOUNTS.items()}
    auth.update(RENEW_AUTH)
    (config / 'plugin-auth.json').write_bytes(base.encode(auth))
    return auth


class Vendor(base.Vendor):
    def do_POST(self):
        # Both real plugin fetches must actually reach this endpoint. A fixed
        # invalid URL in RenewCo's config is not accepted as a successful call.
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        auth = self.headers.get('Authorization', '')
        record = {'path': self.path, 'authorization': auth, 'body': body,
                  'plugin_model': self.headers.get('x-plugin-model'),
                  'plugin_models': self.headers.get('x-models')}
        with self.server.lock:
            self.server.calls.append(record)
        model = body.get('model')
        if self.path != base.CHAT or model not in {'fake-1', 'fake-after', 'renew-1'}:
            self.send_error(503, 'unexpected private fixture endpoint or model')
            return
        allowed = {'few', 'many-4567'} if model.startswith('fake-') else {
            'synthetic-renew-one', 'synthetic-renew-two', 'a-1'}
        if auth.removeprefix('Bearer ') not in allowed:
            self.send_error(403, 'unexpected synthetic account credential')
            return
        chunk = {'id': 'multiple-fixture-1', 'object': 'chat.completion.chunk', 'created': 1700000000,
                 'model': model, 'choices': [{'index': 0, 'delta': {'role': 'assistant',
                    'content': 'two actual installed plugins'}, 'finish_reason': None}]}
        end = {**chunk, 'choices': [{'index': 0, 'delta': {}, 'finish_reason': 'stop'}]}
        self.reply(b'data: ' + base.encode(chunk) + b'\n\ndata: ' + base.encode(end)
                   + b'\n\ndata: [DONE]\n\n', 'text/event-stream')


@contextmanager
def launch(args, origin, report, *, reference=None):
    sys.path.insert(0, str(REPO / 'build/lite'))
    from benchmark import free_address
    from sandbox import environment
    with tempfile.TemporaryDirectory(prefix='magpie-lite-bench-') as folder:
        home = Path(folder).resolve()
        env = environment(home)
        config = Path(env['XDG_CONFIG_HOME']) / 'magpie'
        config.mkdir(parents=True, exist_ok=True)
        seed(config)
        if reference is not None:
            login = (reference / 'logins.boot.json').read_bytes()
            (config / 'logins.json').write_bytes(login)
            report['goLoginInputSHA256'] = hashlib.sha256(login).hexdigest()
        trace = args.out / 'bun-rpc.jsonl'
        shim = home / 'bun-observer'
        shim.write_text('#!/usr/bin/env python3\nimport sys\nsys.path.insert(0, '
                        + repr(str(HERE)) + ')\nfrom bun_tap import run\nrun('
                        + repr(str(args.bun.resolve())) + ', ' + repr(str(trace)) + ')\n')
        shim.chmod(0o700)
        key, nonce = secrets.token_hex(16), secrets.token_hex(16)
        address, web = free_address(), free_address()
        while address == web:
            web = free_address()
        renew_log = home / 'renewals.log'
        env.update(MAGPIE_ADDR=address, MAGPIE_BUN=str(shim), GOMAXPROCS='4', MAGPIE_DRAIN='0',
                   FAKE_BASE=origin + '/v1', FAKE_API=origin + '/v1', FAKE_MODELS=origin + '/models',
                   FAKE_MODELS_LOG=str(home / 'models-hooks.log'), RENEW_LOG=str(renew_log),
                   HTTP_PROXY=origin, HTTPS_PROXY=origin, http_proxy=origin, https_proxy=origin,
                   NO_PROXY='127.0.0.1,localhost', no_proxy='127.0.0.1,localhost')
        if args.mode == 'go':
            env['MAGPIE_WEB_KEY'] = key
            command = [str(args.binary.resolve()), 'web', '--addr', web, '--no-open']
        else:
            env.update(MAGPIE_LITE_RUST_FIXTURE='1', MAGPIE_LITE_RUST_PROVIDER_COMPAT='1',
                       MAGPIE_LITE_RUST_COMPAT_HOST=args.transport,
                       MAGPIE_LITE_RUST_CATALOG=str(args.catalog.resolve()),
                       MAGPIE_LITE_RUST_HOST=str(args.host.resolve()), MAGPIE_LITE_RUST_ROSTER_KEY=key,
                       MAGPIE_LITE_RUST_ROSTER_NONCE=nonce, MAGPIE_LITE_RUST_PERSIST_ACCOUNTS='1')
            if args.transport == 'socket':
                env['MAGPIE_LITE_NATIVE_UPLOAD'] = 'socket'
            command = [str(args.binary.resolve()), 'serve']
            web = address
        report['fixture'] = {'plugins': [base.SPEC, RENEW_SPEC], 'accounts': 4,
                             'vendorOrigin': origin, 'syntheticCredentialsOnly': True}
        report['binarySHA256'], report['bunSHA256'] = sha(args.binary), sha(args.bun)
        with (args.out / 'gateway.log').open('w+') as log:
            process = subprocess.Popen(command, env=env, stdout=log, stderr=log, start_new_session=True)
            try:
                yield SimpleNamespace(process=process, gateway=base.Client(address), admin=base.Client(web),
                                      key=key, home=home, config=config, renew_log=renew_log, origin=origin)
            finally:
                base.stop(process)
                log.seek(0)
                text = log.read().replace(key, '[fixture key]').replace(nonce, '[fixture nonce]')
                log.seek(0)
                log.write(text)
                log.truncate()
                for name in ('plugin-auth.json', 'logins.json'):
                    path = config / name
                    if path.exists():
                        (args.out / ('final-' + name)).write_bytes(path.read_bytes())
                if renew_log.exists():
                    (args.out / 'renewals.log').write_bytes(renew_log.read_bytes())


def models(client):
    value = client.json('/v1/models')
    require(all(row['id'].split('/', 1)[0] in PROVIDERS for row in value['data']),
            'the fresh fixture unexpectedly listed a third provider')
    return value


def accounts(client, full=False):
    value = client.json('/v1/magpie/accounts?models=' + ('full' if full else '1'))
    rows = value['data']
    require(len(rows) == 4 and {row['provider'] for row in rows} == PROVIDERS,
            'both real providers and all four accounts must be public')
    require(len({row['pin'] for row in rows}) == 4 and len({row['id'] for row in rows}) == 4,
            'public account IDs/pins collide across provider namespaces')
    return rows


def normalize(value, origin):
    # Preserve raw IDs/pins and all model fields. Only the fresh loopback port
    # changes between the independent actual gateway processes.
    return base.normalize(value, [(origin, '<vendor>')])


def chat(live, server, report, name, model, pin, credential):
    with server.lock:
        before = len(server.calls)
    response = live.gateway.request(base.CHAT, {'model': model, 'stream': True,
                       'messages': [{'role': 'user', 'content': 'private multi-plugin contract'}]}, pin)
    with server.lock:
        vendor = list(server.calls[before:])
    report.setdefault('calls', {})[name] = {'response': response, 'vendor': vendor}
    if credential is None:
        require(response['status'] >= 400 and not vendor, name + ' crossed provider account namespaces')
        return
    require(response['status'] == 200 and response['media'] == 'text/event-stream', name + ': no valid stream')
    require(response['value'].count('[DONE]') == 1, name + ': invalid stream termination')
    require(len(vendor) == 1 and vendor[0]['authorization'] == 'Bearer ' + credential,
            name + ': the actual plugin sent the wrong credential')
    # B6 FakeCo's fake-after is a public alias of vendor fake-1. Keep
    # the distinction, as the existing installed-provider differential does.
    vendor_model = 'fake-1' if model == 'fakeco/fake-after' else model.split('/', 1)[1]
    require(vendor[0]['path'] == base.CHAT and vendor[0]['body']['model'] == vendor_model,
            name + ': the actual plugin sent the wrong endpoint/model')
    require(all(event == '[DONE]' or event.get('model') == model for event in response['value']),
            name + ': the gateway did not preserve the public response model')


def run_contract(args, live, server, report, reference):
    def ready():
        value = models(live.gateway)
        return {row['id'].split('/', 1)[0] for row in value['data']} == PROVIDERS and value
    cold = base.wait(live.process, 'both plugin catalogs', ready)
    before = accounts(live.gateway)
    report['coldModels'], report['coldAccounts'] = cold, before
    require(all(row['on'] for row in before), 'all four real slots must start enabled')
    if args.mode == 'go':
        (args.out / 'logins.boot.json').write_bytes((live.config / 'logins.json').read_bytes())
    else:
        original = json.loads((reference / 'result.json').read_bytes())
        require(before == original['coldAccounts'], 'original Go public account fields/IDs/pins changed')
    by_user = {row['user']: row for row in before}
    fake = base.account_map({'object': 'list', 'data': [row for row in before if row['provider'] == 'fakeco']})
    fake_few, fake_many = fake['few'], fake['many-4567']
    one, two = by_user['one@renew'], by_user['two@renew']
    for row, model, credential in ((fake_few, 'fakeco/fake-1', 'few'),
                                  (fake_many, 'fakeco/fake-1', 'many-4567'),
                                  (one, 'renewco/renew-1', 'synthetic-renew-one'),
                                  (two, 'renewco/renew-1', 'synthetic-renew-two')):
        for pin_kind in ('pin', 'id'):
            chat(live, server, report, row['provider'] + ':' + row['user'] + ':' + pin_kind,
                 model, row[pin_kind], credential)
    chat(live, server, report, 'renew-cannot-use-fake-qualified', 'renewco/renew-1', fake_few['pin'], None)
    chat(live, server, report, 'fake-cannot-use-renew-bare', 'fakeco/fake-1', one['id'], None)
    base.connect_admin(live.process, live.admin, live.key)
    refresh = live.admin.json(base.REFRESH, {'id': 'fakeco'})
    report['refresh'] = {'count': refresh['count'], 'provider': refresh['provider']['id'],
                         'models': sorted(row['id'] for row in refresh['provider']['models'])}
    require(report['refresh']['count'] == 4, 'FakeCo refresh did not run its real models hook')
    after = models(live.gateway)
    require('fakeco/fake-after' in {row['id'] for row in after['data']} and
            'renewco/renew-1' in {row['id'] for row in after['data']}, 'refresh discarded the other plugin')
    report['refreshedModels'], report['fullAccounts'] = after, accounts(live.gateway, full=True)
    chat(live, server, report, 'renew-survives-other-plugin-refresh', 'renewco/renew-1', two['pin'], 'synthetic-renew-two')
    chat(live, server, report, 'fake-new-model-after-refresh', 'fakeco/fake-after', fake_many['pin'], 'many-4567')
    # An external writer expires one synthetic OAuth token. The real host's
    # refresh implementation must run and persist its result; no RPC is faked.
    auth_path = live.config / 'plugin-auth.json'
    auth = json.loads(auth_path.read_bytes())
    auth['renewco#2']['expires'] = int(time.time() * 1000) - 60000
    staged = live.config / 'expired-stage.json'
    staged.write_bytes(base.encode(auth))
    os.replace(staged, auth_path)
    (args.out / 'plugin-auth.expired.json').write_bytes(auth_path.read_bytes())
    chat(live, server, report, 'expired-renew-real-refresh', 'renewco/renew-1', two['pin'], 'a-1')
    renewed = json.loads(auth_path.read_bytes())
    require(renewed['renewco#2']['access'] == 'a-1' and renewed['renewco#2']['refresh'] == 'r-ok-two+',
            'the real OAuth refresh did not persist its new synthetic credentials')
    require(renewed['renewco#2']['expires'] > int(time.time() * 1000) + 3500000,
            'the real OAuth refresh did not persist a fresh expiry')
    require(renewed['renewco'] == RENEW_AUTH['renewco'] and
            renewed['fakeco'] == auth['fakeco'] and renewed['fakeco#2'] == auth['fakeco#2'],
            'refresh mutated a different provider/account credential')
    require(live.renew_log.read_text().splitlines() == ['r-ok-two'], 'the refresh hook did not run exactly once')
    chat(live, server, report, 'renewed-token-reused', 'renewco/renew-1', two['pin'], 'a-1')
    chat(live, server, report, 'other-renew-account-stays-separate', 'renewco/renew-1', one['pin'], 'synthetic-renew-one')
    report['renewedAuth'] = renewed
    report['renewals'] = live.renew_log.read_text().splitlines()
    final_accounts = accounts(live.gateway)
    fields = lambda rows: [{k: v for k, v in row.items() if k != 'models'} for row in rows]
    require(fields(final_accounts) == fields(before), 'renewal changed original public accounts/pins')
    report['finalAccounts'] = final_accounts


def validate_trace(args, report):
    events = [json.loads(line) for line in (args.out / 'bun-rpc.jsonl').read_text().splitlines()]
    require(not any(e['event'] == 'observation-error' for e in events), 'Bun tap could not parse an RPC line')
    starts = [e for e in events if e['event'] == 'start']
    require(len(starts) == 1 and len({e['actualBunPID'] for e in events}) == 1,
            'the two providers did not share one actual Bun host')
    require(starts[0]['binarySHA256'] == BUN_SHA and starts[0]['scripts']['host.js'] == base.HOST_SHAS[args.transport],
            'the actual Bun executable or host changed')
    responses = {e['message']['id']: e['message'] for e in events if e['event'] == 'response'}
    init = [e for e in events if e['event'] == 'request' and e['method'] == 'init']
    require(len(init) == 1 and [x['spec'] for x in init[0]['message']['params']['plugins']] == [base.SPEC, RENEW_SPEC],
            'the actual host was not initialized with both installed packages')
    loads = []
    for event in events:
        if event['event'] == 'request' and event['method'] == 'load':
            req = event['message']
            answer = responses.get(req['id'])
            require(answer is not None and 'result' in answer, 'a real load RPC failed')
            require(answer['result']['baseURL'] == report['fixture']['vendorOrigin'] + '/v1' and
                    answer['result']['fetch'] is True, 'a real loader did not provide the private endpoint/fetch')
            loads.append({'provider': req['params']['provider'], 'account': req['params']['account'],
                          'result': answer['result']})
    require({(row['provider'], row['account']) for row in loads} >= {
        ('fakeco', 'fakeco'), ('fakeco', 'fakeco#2'), ('renewco', 'renewco'), ('renewco', 'renewco#2')},
        'the actual Go/Rust host did not load every account scope')
    report['actualBun'] = {'pid': starts[0]['actualBunPID'], 'singleHost': True, 'loads': loads,
                          'events': len(events), 'initialization': responses[init[0]['message']['id']]}


def differential(report, reference):
    original = json.loads((reference / 'result.json').read_bytes())
    keys = ['coldModels', 'coldAccounts', 'refreshedModels', 'fullAccounts', 'finalAccounts',
            'refresh', 'calls', 'renewals']
    for key in keys:
        expected = normalize(original[key], original['fixture']['vendorOrigin'])
        actual = normalize(report[key], report['fixture']['vendorOrigin'])
        require(actual == expected, key + ' differs from actual B6 Go')
    # The real hook gives a wall-clock expiry. Compare all other auth bytes and
    # independently validate its future expiry above rather than replace tokens.
    def token_fields(auth):
        return {slot: {k: v for k, v in row.items() if k != 'expires'} for slot, row in auth.items()}
    require(token_fields(report['renewedAuth']) == token_fields(original['renewedAuth']),
            'the persisted real refresh credentials differ from actual B6 Go')
    report['differential'] = {'passed': True, 'exactFields': keys,
                              'auth': 'all token/account fields; fresh expiry independently range-checked'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=['go', 'red', 'rust'])
    parser.add_argument('--binary', type=Path, required=True)
    parser.add_argument('--binary-sha256')
    parser.add_argument('--bun', type=Path, required=True)
    parser.add_argument('--catalog', type=Path, required=True)
    parser.add_argument('--host', type=Path, required=True)
    parser.add_argument('--reference', type=Path)
    parser.add_argument('--transport', choices=['framed', 'socket'], default='framed')
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    require(sha(args.bun) == BUN_SHA, 'the actual Bun binary changed')
    require(sha(args.host) == base.HOST_SHAS[args.transport], 'the original B6 host/carrier changed')
    require(sha(args.binary) == {'go': GO_SHA, 'red': B77_SHA}.get(args.mode, args.binary_sha256),
            'the actual gateway binary differs from its explicit pin')
    require(args.mode == 'go' or args.reference is not None, 'candidate needs actual Go snapshots')
    args.out = args.out.resolve()
    require(not args.out.exists(), 'use a new output directory')
    args.out.mkdir(parents=True)
    report = {'mode': args.mode, 'status': 'running', 'transport': args.transport}
    try:
        with base.local_vendor(Vendor) as (server, origin):
            with launch(args, origin, report, reference=args.reference) as live:
                if args.mode == 'red':
                    status = live.process.wait(timeout=10)
                    require(status != 0, 'unmodified B77 unexpectedly accepted two installed plugins')
                    log = (args.out / 'gateway.log').read_text()
                    require('expected one preinstalled package fixture' in log,
                            'B77 failed for a reason other than the actual single-plugin guard')
                    report.update(status='expected-red', cause='expected one preinstalled package fixture',
                                  exitCode=status, vendorRequests=len(server.calls))
                    require(not server.calls, 'the rejected B77 fixture unexpectedly reached a vendor')
                else:
                    run_contract(args, live, server, report, args.reference)
                    validate_trace(args, report)
                    if args.mode == 'rust':
                        differential(report, args.reference)
                    report['status'] = 'passed'
    except BaseException as error:
        report.update(status='failed', error=str(error))
        raise
    finally:
        write(args.out / 'result.json', report)
    print(json.dumps({'status': report['status'], 'result': str(args.out / 'result.json')}))


if __name__ == '__main__':
    main()
