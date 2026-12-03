#!/usr/bin/env python3
"""Independently verify archived two-plugin evidence or its exact source inputs."""
import argparse
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
EXPECTED_ACCOUNTS = {('fakeco', 'fakeco'), ('fakeco', 'fakeco#2'),
                     ('renewco', 'renewco'), ('renewco', 'renewco#2')}
SPECS = ['@fixture/opencode-fake@1.2.3', '@fixture/opencode-renew@1.2.3']
HOSTS = {'framed': '126add51950508571124cd1b410c1bae4d4bb46f8b7a5e65b73126b70529befc',
         'socket': 'be1178a2cff738dcf55f1b70b7d1f86e61a6b209381b9c0d599d25965818a88f'}


def require(ok, why):
    if not ok:
        raise ValueError(why)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read(path):
    return json.loads(Path(path).read_bytes())


def replace(value, port):
    if isinstance(value, dict):
        return {key: replace(item, port) for key, item in value.items()}
    if isinstance(value, list):
        return [replace(item, port) for item in value]
    return value.replace(port, '<vendor>') if isinstance(value, str) else value


def source_inputs(source, binary):
    lock = read(HERE / 'source-lock.json')
    for name, expected in lock['experimentFiles'].items():
        require(sha(HERE / name) == expected, 'experiment input drift: ' + name)
    for name, expected in lock['externalIncludes'].items():
        require(sha(REPO / name) == expected, 'inherited include input drift: ' + name)
    require(sha(source / 'multiple-installed-sources.json') == lock['compiledSourceManifestSHA256'],
            'the actual compiled source manifest differs')
    generated = read(source / 'multiple-installed-sources.json')['generated']
    for name, expected in generated.items():
        require(sha(source / name) == expected, 'compiled input drift: ' + name)
    if binary:
        require(sha(binary) == lock['candidateBinarySHA256'], 'the compiled candidate binary differs')
    return {'status': 'passed', 'compiledInputs': len(generated),
            'inheritedIncludes': len(lock['externalIncludes']), 'binaryChecked': bool(binary)}


def host_trace(folder, value):
    events = [json.loads(line) for line in (folder / 'bun-rpc.jsonl').read_text().splitlines()]
    starts = [event for event in events if event['event'] == 'start']
    require(len(starts) == 1 and {event['actualBunPID'] for event in events} == {starts[0]['actualBunPID']},
            folder.name + ': more than one actual Bun host')
    require(starts[0]['actualBunPID'] == value['actualBun']['pid'], folder.name + ': observed PID differs')
    require(starts[0]['binarySHA256'] == value['bunSHA256'], folder.name + ': observed Bun binary differs')
    require(starts[0]['scripts']['host.js'] == HOSTS[value['transport']], folder.name + ': host/carrier drift')
    replies = {e['message']['id']: e['message'] for e in events if e['event'] == 'response'}
    requests = [e['message'] for e in events if e['event'] == 'request']
    init = [r for r in requests if r['method'] == 'init']
    require(len(init) == 1 and [row['spec'] for row in init[0]['params']['plugins']] == SPECS,
            folder.name + ': both installed modules were not actually initialized')
    require([row['spec'] for row in replies[init[0]['id']]['result']['plugins']] == SPECS,
            folder.name + ': actual Bun did not load both packages')
    origin = value['fixture']['vendorOrigin']
    scoped = set()
    for request in requests:
        if request['method'] == 'load':
            pair = (request['params']['provider'], request['params']['account'])
            require(pair in EXPECTED_ACCOUNTS, folder.name + ': loader crossed an account namespace')
            scoped.add(pair)
            result = replies[request['id']]['result']
            require(result['baseURL'] == origin + '/v1' and result['fetch'] is True,
                    folder.name + ': actual loader changed the endpoint/fetch')
        if request['method'] == 'fetch':
            params = request['params']
            require((params['provider'], params['account']) in EXPECTED_ACCOUNTS,
                    folder.name + ': fetch crossed an account namespace')
            require(params['url'] == origin + '/v1/chat/completions', folder.name + ': fetch left loopback')
    require(scoped == EXPECTED_ACCOUNTS, folder.name + ': some account loader was never called')
    notifications = [e['message'] for e in events if e['event'] == 'notification']
    require(any(n.get('event') == 'auth' and n.get('provider') == 'renewco' and
                n.get('account') == 'renewco#2' and n.get('again') is True for n in notifications),
            folder.name + ': real host did not report saving its OAuth refresh')
    require(any(n.get('event') == 'signIn' and n.get('account') == 'renewco#2' and
                n.get('said') == 'renewed' for n in notifications), folder.name + ': renewal event missing')
    return starts[0]['actualBunPID']


def archive_evidence(archive):
    control = read(archive / 'go/result.json')
    require(control['status'] == 'passed', 'the actual Go control failed')
    cases = ['coldModels', 'coldAccounts', 'refreshedModels', 'fullAccounts', 'finalAccounts',
             'refresh', 'calls', 'renewals']
    pids = [host_trace(archive / 'go', control)]
    candidates = {}
    login = (archive / 'go/logins.boot.json').read_bytes()
    login_sha = hashlib.sha256(login).hexdigest()
    require(len(json.loads(login)) == 4, 'the original Go snapshot did not contain four real login rows')
    names = ['framed', 'socket']
    if (archive / 'socket-isolated').is_dir():
        names.append('socket-isolated')
    for name in names:
        candidate = read(archive / name / 'result.json')
        require(candidate['status'] == 'passed', name + ': candidate failed')
        require(candidate['goLoginInputSHA256'] == login_sha, name + ': the Go original login bytes changed')
        for key in cases:
            require(replace(candidate[key], candidate['fixture']['vendorOrigin']) ==
                    replace(control[key], control['fixture']['vendorOrigin']), name + ': ' + key + ' differs')
        def tokens(auth):
            return {slot: {key: value for key, value in row.items() if key != 'expires'}
                    for slot, row in auth.items()}
        require(tokens(candidate['renewedAuth']) == tokens(control['renewedAuth']), name + ': saved OAuth tokens differ')
        require(candidate['renewals'] == ['r-ok-two'], name + ': wrong/duplicate real refresh hook')
        pids.append(host_trace(archive / name, candidate))
        good = [call for call in candidate['calls'].values() if call['response']['status'] == 200]
        bad = [call for call in candidate['calls'].values() if call['response']['status'] >= 400]
        require(len(good) == 13 and len(bad) == 2 and all(not call['vendor'] for call in bad),
                name + ': expected 13 full real vendor streams and two pre-vendor namespace rejections')
        candidates[name] = {'positiveStreams': len(good), 'namespaceRejections': len(bad),
                            'modelRows': len(candidate['coldModels']['data']), 'accountRows': len(candidate['coldAccounts'])}
    red = read(archive / 'b77-red/result.json')
    require(red['status'] == 'expected-red' and red['cause'] == 'expected one preinstalled package fixture'
            and red['exitCode'] != 0 and red['vendorRequests'] == 0,
            'unmodified B77 did not demonstrate the real single-plugin rejection')
    envelope_red = read(archive / 'envelope-red/result.json')
    missing = sorted(set(control['coldModels']) - set(envelope_red['coldModels']))
    require(envelope_red['status'] == 'failed' and missing == ['first_id', 'has_more', 'last_id'],
            'the missing public model envelope was not reproduced before correction')
    return {'status': 'passed', 'exactFields': cases, 'normalization': 'only loopback vendor origin',
            'dynamicExpiry': 'range checked in live contract; saved token/account fields compared independently',
            'actualBunPIDs': pids, 'candidates': candidates,
            'expectedReds': ['unmodified B77 rejects two packages', 'initial overlay omitted three model envelope fields']}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path)
    parser.add_argument('--binary', type=Path)
    parser.add_argument('--archive', type=Path)
    args = parser.parse_args()
    require(args.source is not None or args.archive is not None, 'select --source or --archive')
    result = {}
    if args.source:
        result['inputs'] = source_inputs(args.source.resolve(), args.binary)
    if args.archive:
        result['evidence'] = archive_evidence(args.archive.resolve())
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
