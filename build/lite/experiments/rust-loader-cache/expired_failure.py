#!/usr/bin/env python3
"""Unchanged B6 RenewPlugin permanent rejection: actual Go versus actual 3a09.

This is a fresh, functional-only experiment. It never changes the measured
two-plugin candidate, module sources, historical locks or raw evidence.
"""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import time

HERE = Path(__file__).resolve().parent
FROZEN = HERE.parent / 'rust-multiple-installed/contract.py'
FROZEN_SHA = 'edf6b3ccb1cf5b29f20daa8f22f057ab23619d6914e550a034e0a10a1aebb049'
CANDIDATE_SHA = '3a09ef59312a71529033a72437b2a429bb853baf780b1a4f61d3e870910817ff'


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


require(sha(FROZEN) == FROZEN_SHA, 'the reused frozen two-plugin harness changed')
spec = importlib.util.spec_from_file_location('frozen_multiple_installed', FROZEN)
multi = importlib.util.module_from_spec(spec)
spec.loader.exec_module(multi)


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


class Vendor(multi.Vendor):
    def do_POST(self):
        if not self.server.reject_second or self.headers.get('Authorization') != 'Bearer synthetic-renew-two':
            return super().do_POST()
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        request = {'path': self.path, 'authorization': self.headers.get('Authorization'),
                   'body': body, 'plugin_model': self.headers.get('x-plugin-model'),
                   'plugin_models': self.headers.get('x-models'), 'vendorStatus': 401}
        with self.server.lock:
            self.server.calls.append(request)
        if self.path != multi.base.CHAT or body.get('model') != 'renew-1':
            self.send_error(503, 'wrong synthetic refusal endpoint/model')
            return
        payload = multi.base.encode({'error': {'message': 'synthetic expired OAuth credential',
                    'type': 'authentication_error', 'code': 'invalid_api_key'}})
        self.send_response(401)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def trace(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def actual_host(args, report):
    events = trace(args.out / 'bun-rpc.jsonl')
    starts = [event for event in events if event['event'] == 'start']
    require(len(starts) == 1, 'the actual runtime did not start exactly one Bun host')
    pid = starts[0]['actualBunPID']
    require({event['actualBunPID'] for event in events} == {pid}, 'the providers used multiple Bun hosts')
    require(starts[0]['binarySHA256'] == multi.BUN_SHA and
            starts[0]['scripts']['host.js'] == multi.base.HOST_SHA, 'the actual Bun/host bytes changed')
    inits = [event['message'] for event in events if event['event'] == 'request' and event['method'] == 'init']
    require(len(inits) == 1 and [row['spec'] for row in inits[0]['params']['plugins']] ==
            [multi.base.SPEC, multi.RENEW_SPEC], 'the original two installed packages were not loaded')
    expired = [event['message'] for event in events if event['event'] == 'notification' and
               event['message'].get('event') == 'signIn' and event['message'].get('provider') == 'renewco' and
               event['message'].get('account') == 'renewco#2' and event['message'].get('said') == 'expired']
    require(len(expired) == 1, 'the original Renew hook did not emit one actual expired notification')
    report['actualBun'] = {'pid': pid, 'singleHost': True, 'expiredEvents': expired,
                          'pidAbsentAfterStop': not Path('/proc/' + str(pid)).exists()}
    require(report['actualBun']['pidAbsentAfterStop'], 'the experiment left its real Bun process running')


def login_rows(path):
    rows = json.loads(path.read_bytes())
    require(isinstance(rows, list) and len(rows) == 4, 'the real login roster changed shape')
    require({row['home'] for row in rows} == {'fakeco', 'fakeco#2', 'renewco', 'renewco#2'},
            'the real login roster crossed namespaces')
    return rows


def target_lapse(rows):
    return next(row for row in rows if row['agent'] == 'plugin:renewco' and row['home'] == 'renewco#2').get('lapsed', '')


def run_case(args, live, server, report):
    def ready():
        value = multi.models(live.gateway)
        return {row['id'].split('/', 1)[0] for row in value['data']} == multi.PROVIDERS and value
    report['coldModels'] = multi.base.wait(live.process, 'both actual providers', ready)
    before = multi.accounts(live.gateway)
    report['beforeAccounts'] = before
    if args.mode == 'go':
        (args.out / 'logins.boot.json').write_bytes((live.config / 'logins.json').read_bytes())
    else:
        reference = json.loads((args.reference / 'result.json').read_bytes())
        require(before == reference['beforeAccounts'], 'the original Go fields/IDs/pins changed')
    initial = login_rows(live.config / 'logins.json')
    require(all(not row.get('lapsed') for row in initial), 'the fresh actual accounts were already lapsed')
    fake = multi.base.account_map({'object': 'list', 'data': [row for row in before if row['provider'] == 'fakeco']})
    by_user = {row['user']: row for row in before}
    selected = [(fake['few'], 'fakeco/fake-1', 'few'),
                (fake['many-4567'], 'fakeco/fake-1', 'many-4567'),
                (by_user['one@renew'], 'renewco/renew-1', 'synthetic-renew-one'),
                (by_user['two@renew'], 'renewco/renew-1', 'synthetic-renew-two')]
    for repeat in range(2):
        for row, model, credential in selected:
            multi.chat(live, server, report, 'warm:' + str(repeat) + ':' + row['pin'], model, row['pin'], credential)
    warm = trace(args.out / 'bun-rpc.jsonl')
    report['warmLoadRPCs'] = [event['message']['params'] for event in warm
                            if event['event'] == 'request' and event['method'] == 'load']
    auth_path = live.config / 'plugin-auth.json'
    auth = json.loads(auth_path.read_bytes())
    auth['renewco#2']['refresh'] = 'r-gone-two'
    auth['renewco#2']['expires'] = int(time.time() * 1000) - 60000
    staged = live.config / 'refusal-stage.json'
    staged.write_bytes(multi.base.encode(auth))
    os.replace(staged, auth_path)
    (args.out / 'plugin-auth.expired.json').write_bytes(auth_path.read_bytes())
    server.reject_second = True
    with server.lock:
        start = len(server.calls)
    response = live.gateway.request(multi.base.CHAT, {'model': 'renewco/renew-1', 'stream': True,
                   'messages': [{'role': 'user', 'content': 'private original Renew refusal'}]}, by_user['two@renew']['pin'])
    with server.lock:
        received = list(server.calls[start:])
    report['refusal'] = {'response': response, 'vendor': received}
    require(response['status'] >= 400 and len(received) == 1,
            'the target request was not actually refused by exactly one private vendor call')
    require(received[0]['authorization'] == 'Bearer synthetic-renew-two' and received[0]['vendorStatus'] == 401
            and received[0]['path'] == multi.base.CHAT and received[0]['body']['model'] == 'renew-1',
            'the refused request used the wrong account/endpoint/model')
    require(live.renew_log.read_text().splitlines() == ['r-gone-two'],
            'the original refresh hook was not called exactly once with the refusal token')
    require(json.loads(auth_path.read_bytes()) == auth, 'a refused refresh changed real persisted auth')
    if args.mode == 'go':
        def marked():
            rows = login_rows(live.config / 'logins.json')
            return target_lapse(rows) and rows
        final = multi.base.wait(live.process, 'actual Go persisted the rejected sign-in', marked, timeout=8)
    else:
        final = login_rows(live.config / 'logins.json')
    report['finalLogins'] = final
    report['targetLapsed'] = target_lapse(final)
    report['afterAccounts'] = multi.accounts(live.gateway)
    report['afterModels'] = multi.models(live.gateway)
    report['renewals'] = live.renew_log.read_text().splitlines()
    (args.out / 'logins.after-refusal.json').write_bytes((live.config / 'logins.json').read_bytes())
    require(all(not row.get('lapsed') for row in final if row['home'] != 'renewco#2'),
            'the refusal changed another provider/account sign-in state')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=['go', 'current'])
    parser.add_argument('--binary', type=Path, required=True)
    parser.add_argument('--bun', type=Path, required=True)
    parser.add_argument('--catalog', type=Path, required=True)
    parser.add_argument('--host', type=Path, required=True)
    parser.add_argument('--reference', type=Path)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    args.transport = 'framed'
    require(sha(args.binary) == (multi.GO_SHA if args.mode == 'go' else CANDIDATE_SHA), 'actual binary pin changed')
    require(sha(args.bun) == multi.BUN_SHA and sha(args.host) == multi.base.HOST_SHA, 'Bun/host pin changed')
    require(args.mode == 'go' or args.reference is not None, 'current candidate needs the actual Go control')
    args.out = args.out.resolve()
    require(not args.out.exists(), 'use a new output directory; do not overwrite raw evidence')
    args.out.mkdir(parents=True)
    report = {'mode': args.mode, 'transport': args.transport, 'status': 'running',
              'profile': 'unchanged B6 FakeCo+RenewCo; real r-gone refresh and loopback 401',
              'harnessSHA256': sha(Path(__file__).resolve()), 'frozenHelperSHA256': FROZEN_SHA}
    error = None
    try:
        with multi.base.local_vendor(Vendor) as (server, origin):
            server.reject_second = False
            with multi.launch(args, origin, report, reference=args.reference) as live:
                run_case(args, live, server, report)
        actual_host(args, report)
        if args.mode == 'current':
            control = json.loads((args.reference / 'result.json').read_bytes())
            require(control['status'] == 'passed' and bool(control['targetLapsed']),
                    'actual Go has not established the expected refused sign-in state')
            report['goExpectedLapsed'] = control['targetLapsed']
            report['goOriginalLoginSHA256'] = sha(args.reference / 'logins.boot.json')
            require(report['targetLapsed'] == control['targetLapsed'],
                    'FAIL: actual 3a09 did not persist the original Go rejected OAuth sign-in state')
        report['status'] = 'passed'
    except BaseException as exc:
        report.update(status='failed', error=str(exc))
        error = exc
    finally:
        save(args.out / 'result.json', report)
    print(json.dumps({'status': report['status'], 'result': str(args.out / 'result.json'), 'error': report.get('error')}))
    if error is not None:
        raise error


if __name__ == '__main__':
    main()
