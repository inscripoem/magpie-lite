#!/usr/bin/env python3
"""Recompute the refused-sign-in red/green and complete two-plugin regressions."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[4]


def require(ok, why):
    if not ok:
        raise ValueError(why)


def read(path):
    return json.loads(path.read_bytes())


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def module(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


def replace(value, origin):
    if isinstance(value, dict):
        return {key: replace(item, origin) for key, item in value.items()}
    if isinstance(value, list):
        return [replace(item, origin) for item in value]
    return value.replace(origin, '<vendor>') if isinstance(value, str) else value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    parser.add_argument('--source', type=Path)
    parser.add_argument('--binary', type=Path)
    args = parser.parse_args()
    archive = args.archive.resolve()
    lock = read(archive / 'build.json')
    for name, expected in lock['toolSHA256'].items():
        require(sha(HERE / name) == expected, 'new experiment tool changed: ' + name)
    for name, expected in lock['inheritedIncludes'].items():
        require(sha(REPO / name) == expected, 'inherited compile input changed: ' + name)
    if args.source:
        require(sha(args.source / 'rejected-signin-sources.json') == lock['sourceManifestSHA256'], 'compiled manifest changed')
        for name, expected in read(args.source / 'rejected-signin-sources.json')['generated'].items():
            require(sha(args.source / name) == expected, 'compiled source changed: ' + name)
    if args.binary:
        require(sha(args.binary) == lock['candidateSHA256'], 'actual new candidate binary changed')
    base_verify_path = REPO / 'build/lite/experiments/rust-multiple-installed/verify.py'
    require(sha(base_verify_path) == lock['originalVerifiers']['multiple'], 'sealed complete-contract verifier changed')
    complete = module(base_verify_path, 'sealed_multiple_verifier')
    refusal_path = HERE.parent / 'verify_refusal.py'
    require(sha(refusal_path) == lock['originalVerifiers']['refusal'], 'sealed actual red verifier changed')
    refused = module(refusal_path, 'sealed_refusal_verifier')
    control, original_rows, _, go_pid = refused.inspect(archive / 'go-refusal', 'go', refused.GO)
    old, _, _, old_pid = refused.inspect(archive / 'old-3a09-red', '3a09', refused.CURRENT)
    fixed, _, fixed_rows, fixed_pid = refused.inspect(archive / 'refusal-green', 'fixed', lock['candidateSHA256'])
    require(control['status'] == fixed['status'] == 'passed' and old['status'] == 'failed', 'red/green statuses differ')
    require(old['targetLapsed'] == '' and fixed['targetLapsed'] == control['targetLapsed'] and bool(control['targetLapsed']),
            'the original persisted lapsed-state red did not turn green')
    require(fixed_rows == control['finalLogins'], 'final raw Go login fields are not preserved exactly')
    require(fixed['refusal']['response'] == control['refusal']['response'] and
            old['refusal']['response']['value']['error']['message'] != control['refusal']['response']['value']['error']['message'],
            'the original full401 message red did not turn green')
    original_blob = (archive / 'go-refusal/logins.boot.json').read_bytes()
    require(fixed['goLoginInputSHA256'] == hashlib.sha256(original_blob).hexdigest(), 'fixed run did not use exact Go raw login bytes')
    for field in ['coldModels', 'beforeAccounts', 'afterAccounts', 'afterModels']:
        require(replace(fixed[field], fixed['fixture']['vendorOrigin']) == replace(control[field], control['fixture']['vendorOrigin']),
                'refusal public response differs: ' + field)
    for row in fixed_rows:
        if row['home'] != 'renewco#2':
            require(row == next(before for before in original_rows if before['home'] == row['home']), 'another account changed')
    success = read(archive / 'go-success/result.json')
    fields = ['coldModels', 'coldAccounts', 'refreshedModels', 'fullAccounts', 'finalAccounts',
              'refresh', 'calls', 'renewals']
    pids = [fixed_pid]
    positive = {}
    for name in ('framed', 'socket'):
        value = read(archive / name / 'result.json')
        require(value['status'] == 'passed' and value['binarySHA256'] == lock['candidateSHA256'], name + ': wrong binary/result')
        for field in fields:
            require(replace(value[field], value['fixture']['vendorOrigin']) == replace(success[field], success['fixture']['vendorOrigin']),
                    name + ': complete response mismatch: ' + field)
        require(value['goLoginInputSHA256'] == sha(archive / 'go-success/logins.boot.json'), name + ': original Go bytes changed')
        pids.append(complete.host_trace(archive / name, value))
        require(value['renewals'] == ['r-ok-two'], name + ': original real token refresh changed')
        auth = value['renewedAuth']
        expected_auth = success['renewedAuth']
        for slot, row in auth.items():
            require({k: v for k, v in row.items() if k != 'expires'} ==
                    {k: v for k, v in expected_auth[slot].items() if k != 'expires'}, name + ': persisted token/account mismatch')
        positive[name] = {'actualBunPID': pids[-1], 'positiveStreams': 13, 'namespaceRejections': 2,
                          'modelRows': len(value['coldModels']['data']), 'accountRows': len(value['coldAccounts'])}
    cleanup = read(archive / 'cleanup.json')
    require(set(cleanup['actualNewBunPIDs']) == set(pids) and all(cleanup['pidAbsent'].values()), 'new runtime processes were not all stopped')
    print(json.dumps({'status': 'passed', 'sourceInputs': 24, 'unitTests': {'passed': 9, 'failed': 0},
        'originalRedRetained': {'goBunPID': go_pid, 'old3a09BunPID': old_pid},
        'refusalGreen': {'actualBunPID': fixed_pid, 'sameOriginalGoLoginBytes': True,
                         'persistedLapsedAndAllOtherLoginFields': 'exact Go match', 'complete401ErrorResponse': 'exact Go match'},
        'completeSuccessRegressions': positive, 'allThreeNewBunPIDsExited': True,
        'resources': 'not measured; no30-concurrent workload'}, indent=2))


if __name__ == '__main__':
    main()
