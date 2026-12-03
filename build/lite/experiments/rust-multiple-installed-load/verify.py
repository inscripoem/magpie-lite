#!/usr/bin/env python3
"""Independent verification of raw four-account preflight or five-pair results.

No imports from the runtime launcher, vendor/client implementation or sampler.
"""
import argparse
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
from statistics import median

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
PAIR_ORDER = [('go', 'rust'), ('rust', 'go'), ('go', 'rust'), ('rust', 'go'), ('go', 'rust')]
BIN = {'go': '362b4683bee4964a23abb4a5d621a93e7ba721ca611620fe702411ca380163e1',
       'rust': '4896d6059449cc32aaae576a760b8f2436b51e7d9522b2af66f8f7868c593e85'}
BUN = 'a83d263767d839e4d2649ca8e35d07159c7afc99afdc96d731ced29e056dda0c'
HOST = {'go': '126add51950508571124cd1b410c1bae4d4bb46f8b7a5e65b73126b70529befc',
        'rust': 'be1178a2cff738dcf55f1b70b7d1f86e61a6b209381b9c0d599d25965818a88f'}
REF = REPO / 'docs/checks/2026-12-03/rust-multiple-installed/go'
REF_SHA = '57ef101f0c3084ae698711e33c2721c28d70d15f12db066cabcf56b5c5ee2c5d'
LOGIN_SHA = 'd0c839c762b94e36235eee2ccec1a676e88dab832dc509494ce6fc53edc44cdb'
EXPIRES = 4102444800000
TEXT = ('0123456789abcdef' * 256).encode()


def require(ok, why):
    if not ok:
        raise ValueError(why)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode()


def identities():
    require(sha(REF / 'result.json') == REF_SHA and sha(REF / 'logins.boot.json') == LOGIN_SHA,
            'sealed actual Go reference changed')
    rows = read(REF / 'result.json')['coldAccounts']
    by_user = {(row['provider'], row['user']): row for row in rows}
    result = {}
    for role, provider, user, slot, credential, model in [
        ('fake-few', 'fakeco', 'API key', 'fakeco', 'few', 'fakeco/fake-1'),
        ('renew-one', 'renewco', 'one@renew', 'renewco', 'synthetic-renew-one', 'renewco/renew-1'),
        ('fake-many', 'fakeco', 'API key (2)', 'fakeco#2', 'many-4567', 'fakeco/fake-1'),
        ('renew-two', 'renewco', 'two@renew', 'renewco#2', 'synthetic-renew-two', 'renewco/renew-1')]:
        row = by_user[provider, user]
        result[role] = {'provider': provider, 'slot': slot, 'credential': credential, 'model': model,
                        'pin': row['pin'], 'id': row['id'], 'user': user}
    return result


def wire_hash(model, count):
    common = {'id': 'fixture-1', 'object': 'chat.completion.chunk', 'created': 1700000000, 'model': model}
    content = {**common, 'choices': [{'index': 0, 'delta': {'content': TEXT.decode()}, 'finish_reason': None}]}
    finish = {**common, 'choices': [{'index': 0, 'delta': {}, 'finish_reason': 'stop'}]}
    value = hashlib.sha256()
    frame = b'data: ' + encode(content) + b'\n\n'
    for _ in range(count):
        value.update(frame)
    value.update(b'data: ' + encode(finish) + b'\n\ndata: [DONE]\n\n')
    return value.hexdigest()


def verify_flows(value, planned, flows, calls, count, bindings):
    require(len(planned) == len(flows) == len(calls) == count, 'wrong number of planned/actual full streams')
    expected = {job['message']: job for job in planned}
    require(len(expected) == count and Counter(call['message'] for call in calls) == Counter(expected.keys()),
            'vendor ledger contains duplicate/missing/unexpected jobs')
    require(Counter(flow['message'] for flow in flows) == Counter(expected.keys()), 'client stream ledger differs')
    for job in planned:
        binding = bindings[job['role']]
        require(all(job[key] == binding[key] for key in binding), 'job changed an original Go identity/model/credential')
    for flow in flows:
        job = expected[flow['message']]
        require(all(flow[key] == job[key] for key in ('role', 'slot', 'provider', 'model', 'pin')), 'stream used a wrong original pin/namespace')
        events = job['event_count']
        require(flow['content_events'] == events and flow['finish_events'] == flow['terminal_events'] == 1,
                'a full stream did not have exactly its content, finish and DONE events')
        require(flow['text_sha256'] == hashlib.sha256(TEXT * events).hexdigest()
                and flow['wire_sha256'] == wire_hash(job['model'], events), 'full plaintext/wire hash differs')
        require(0 <= flow['first_byte_ms'] <= flow['total_ms'], 'invalid stream timing')
    for call in calls:
        job = expected[call['message']]
        require(call['authorization'] == 'Bearer ' + job['credential'] and call['model'] == job['model'].split('/', 1)[1]
                and call['path'] == '/v1/chat/completions', 'actual vendor received wrong credential/model/endpoint')
        require(call['request']['stream'] is True and call['request']['messages'] == [{'role': 'user', 'content': job['message']}],
                'the actual request body changed')
        if job['provider'] == 'fakeco':
            models = ['fake-1'] if job['role'] == 'fake-few' else sorted(['fake-1', 'fake-before', 'fake-claude', 'fake-gemini'])
            require(call['plugin_model'] == 'fake-1' and call['plugin_models'] == models, 'FakeCo model/loader scope changed')
        else:
            require(call['plugin_model'] is None and call['plugin_models'] is None, 'RenewCo leaked FakeCo headers/loader scope')


def memory_metrics(rows, root):
    result = {'samples': len(rows), 'max_processes': max(len(row['processes']) for row in rows)}
    for field in ('pss_bytes', 'rss_bytes'):
        totals = [sum(proc[field] for proc in row['processes']) for row in rows]
        result['peak_' + field], result['median_' + field] = max(totals), median(totals)
    times = {}
    for row in rows:
        for proc in row['processes']:
            key = proc['pid'], proc['born']
            first, last = times.get(key, (proc['cpu_s'], proc['cpu_s']))
            times[key] = first, max(last, proc['cpu_s'])
    result['sampled_cpu_s'] = sum(last - first for first, last in times.values())
    return result


def verify_samples(value, samples, measured):
    require(samples and all(row['snapshot_begin'] <= row['snapshot_end'] == row['time'] for row in samples), 'invalid snapshot boundaries')
    require(all(a['snapshot_end'] <= b['snapshot_begin'] for a, b in zip(samples, samples[1:])), 'snapshots overlap or reorder')
    actual = value['actualBun']
    require(actual['binarySHA256'] == BUN and actual['hostSHA256'] == HOST[value['mode']], 'actual Bun/source pin changed')
    steady = [row for row in samples if row['stage'] in ('idle', 'load')]
    roots = set()
    for row in steady:
        require(len(row['processes']) == 2, 'an application/helper child was excluded or added during steady sampling')
        bun = [proc for proc in row['processes'] if proc['pid'] == actual['pid']]
        require(len(bun) == 1 and bun[0]['born'] == actual['born'] and bun[0]['name'] == 'bun', 'actual Bun identity changed')
        roots.add(next((proc['pid'], proc['born']) for proc in row['processes'] if proc['pid'] != actual['pid']))
    require(len(roots) == 1, 'gateway identity changed during measurement')
    root, born = next(iter(roots))
    cleanup = value['cleanup']
    require(cleanup['allExited'] and not cleanup['rootExitedBeforeCleanup'] and not cleanup['liveVerifiedIdentities'], 'a runtime crashed or leaked')
    require(cleanup['ownershipCertain'] and cleanup['subreaper'] and cleanup['pidfdOnly'] and
            not cleanup['uncertain'] and not cleanup['remainingDriverChildren'], 'orphan ownership/cleanup was not proven')
    require(all(item['pidfd'] for item in cleanup['signals']), 'an unsafe signal fallback was used')
    require(cleanup['runMarker'].startswith('magpie-lite-bench-'), 'private run marker missing')
    require(cleanup['knownPIDBirths'][str(root)] == born and cleanup['knownPIDBirths'][str(actual['pid'])] == actual['born'],
            'cleanup did not bind both sampled application identities')
    order = ['startup', 'warmup', 'idle', 'load', 'rest']
    timing = value['sampleTiming']
    for index, stage in enumerate(order):
        info = timing[stage]
        rows = [row for row in samples if row['stage'] == stage]
        require(info['end'] >= info['begin'] and info['samples'] == len(rows), 'phase boundary/sample count differs')
        if index + 1 < len(order):
            require(info['end'] == timing[order[index + 1]]['begin'], 'phase boundaries are not contiguous')
        points = [info['begin'], *[row['snapshot_begin'] for row in rows], info['end']]
        gap = max((max(0, b - a) for a, b in zip(points, points[1:])), default=0)
        duration = max((row['snapshot_end'] - row['snapshot_begin'] for row in rows), default=0)
        require(math.isclose(info['maxSampleStartGapSeconds'], gap, abs_tol=1e-12) and
                math.isclose(info['maxSnapshotDurationSeconds'], duration, abs_tol=1e-12), 'actual phase sampling gaps differ')
        if measured:
            observed = value['memory'][stage]
            if not rows:
                require(observed == {'samples': 0} and stage not in ('idle', 'load'), 'missing required memory samples')
                continue
            recomputed = memory_metrics(rows, root)
            for key, expected in recomputed.items():
                require(math.isclose(observed[key], expected, abs_tol=1e-9), 'phase whole-tree memory/CPU differs: ' + stage + '/' + key)
    return root


def verify_case(folder, measured, bindings):
    value = read(folder / 'load.json')
    require(value['passed'] and value['measured'] is measured and value['binarySHA256'] == BIN[value['mode']], 'wrong fixed binary/result mode')
    require(value['command'][1:] == ['serve'] and value['extraWebService'] is False, 'asymmetric web service/extra invocation')
    require(value['privacy'] == {'noStats': False, 'MAGPIE_NO_STATS': 'unset', 'DO_NOT_TRACK': '1'}, 'original standard privacy configuration differs')
    usage = value['localUsageEvidence']
    require(usage['usageJournalExists'] == (value['mode'] == 'go'), 'local usage capability evidence differs')
    if value['mode'] == 'go':
        require(usage['lines'] > 0 and usage['bytes'] > 0 and len(usage['sha256']) == 64, 'Go local usage was not observed')
    require('lower bound' in value['compatibilityLimit'], 'missing local usage/core compatibility limitation')
    require(sha(folder / 'initial-logins.json') == LOGIN_SHA and value['initialState']['goLoginSHA256'] == LOGIN_SHA,
            'actual runtime did not receive the frozen Go raw login bytes')
    auth = read(folder / 'initial-plugin-auth.json')
    require(auth == {
        'fakeco': {'type': 'api', 'key': 'few'}, 'fakeco#2': {'type': 'api', 'key': 'many-4567'},
        'renewco': {'type': 'oauth', 'refresh': 'r-ok-one', 'access': 'synthetic-renew-one', 'expires': EXPIRES, 'accountId': 'one@renew'},
        'renewco#2': {'type': 'oauth', 'refresh': 'r-ok-two', 'access': 'synthetic-renew-two', 'expires': EXPIRES, 'accountId': 'two@renew'}},
        'auth initialization differs from the unchanged synthetic API/OAuth source')
    require((folder / 'initial-plugin-auth.json').read_bytes() == (folder / 'final-plugin-auth.json').read_bytes()
            and sha(folder / 'initial-plugin-auth.json') == value['initialState']['authSHA256'], 'stable credentials changed')
    require(value['renewals'] == [] and (not (folder / 'renewals.log').exists() or not (folder / 'renewals.log').read_bytes()), 'OAuth was renewed')
    require(set(value['actualOAuthExpiry']) == {'ready', 'afterWarmup', 'beforeLoad', 'afterLoad'} and
            all(row == {'renewco': EXPIRES, 'renewco#2': EXPIRES} for row in value['actualOAuthExpiry'].values()), 'actual read expiry checks differ')
    original = read(REF / 'result.json')
    require(value['models'] == original['coldModels'] and value['accounts'] == original['coldAccounts'], 'public model/account fields differ from original Go')
    count, events = (30, 1024) if measured else (4, 4)
    require(value['eventCount'] == events and value['contentBytesPerStream'] == events * len(TEXT), 'load size differs')
    verify_flows(value, value['warmupPlanned'], value['warmupFlows'], value['warmupVendorCalls'], 4, bindings)
    require(all(job['event_count'] == 1024 for job in value['warmupPlanned']), 'warmup is not four full4MiB streams')
    verify_flows(value, value['planned'], value['flows'], value['vendorCalls'], count, bindings)
    require(all(job['event_count'] == events for job in value['planned']), 'formal/preflight stream size differs')
    wanted = {'fake-few': 8, 'fake-many': 7, 'renew-one': 8, 'renew-two': 7} if measured else dict.fromkeys(bindings, 1)
    require(Counter(job['role'] for job in value['planned']) == wanted and value['vendorCounts'] == wanted,
            'all four actual accounts did not receive the fixed distribution')
    log = folder / 'uploads.txt'
    uploads = log.read_text().splitlines() if log.exists() else []
    expected = count + 4 if value['mode'] == 'rust' else 0
    require(uploads.count('opened') == uploads.count('complete') == expected and len(uploads) == 2 * expected, 'actual native uploads changed')
    queued = 0
    for event in uploads:
        require(event in ('opened', 'complete'), 'unknown private upload event')
        queued += 1 if event == 'opened' else -1
        require(queued >= 0, 'private upload completed before being opened')
    root = verify_samples(value, read(folder / 'samples.json'), measured)
    return value, {'mode': value['mode'], 'rootPID': root, 'actualBunPID': value['actualBun']['pid'],
                   'warmupStreams': 4, 'loadStreams': count, 'allFourAccounts': True,
                   'actualAuthExpiry': EXPIRES, 'sampling': value['sampleTiming'], 'allExited': True}


def verify(root):
    summary = read(root / 'summary.json')
    require(summary['complete'], 'the planned cohort did not finish')
    measured = summary['action'] == 'run'
    require(summary['action'] in ('run', 'preflight'), 'unexpected cohort mode')
    expected = [(index, mode) for index, modes in enumerate(PAIR_ORDER if measured else [('go', 'rust')], 1) for mode in modes]
    require([(row['pair'], row['mode']) for row in summary['runs']] == expected, 'the fixed pair schedule changed or was cherry-picked')
    actual_folders = {path.name for path in root.iterdir() if path.is_dir() and path.name[:2].isdigit()}
    require(actual_folders == {f'{number:02d}-{mode}' for number, mode in expected}, 'unrecorded/missing run directory')
    bindings = identities()
    results, checked = [], []
    for row in summary['runs']:
        require(row['file'] == f"{row['pair']:02d}-{row['mode']}/load.json", 'run points at other evidence')
        value, proof = verify_case(root / Path(row['file']).parent, measured, bindings)
        results.append(value)
        checked.append(proof)
    return results, {'status': 'passed', 'kind': 'five-pair-measured' if measured else 'four-account-preflight-only',
                     'runs': checked, 'streams': sum(row['loadStreams'] for row in checked),
                     'warmupStreams': 4 * len(checked), 'absoluteContinuousPeakClaim': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    parser.add_argument('--report', type=Path)
    args = parser.parse_args()
    root = args.root.resolve()
    rows, proof = verify(root)
    if args.report:
        require(proof['kind'] == 'five-pair-measured', 'never verify a preflight as formal performance')
        report = read(args.report)
        summary = read(root / 'summary.json')
        grouped = {mode: [row for row in rows if row['mode'] == mode] for mode in ('go', 'rust')}
        for mode, values in grouped.items():
            group = report['groups'][mode]
            require(group['runs'] == 5 and group['verifiedLoadStreams'] == 150 and group['verifiedWarmupStreams'] == 20,
                    'formal summary stream/run counts differ')
            for stage in ('startup', 'warmup', 'idle', 'load', 'rest'):
                available = [row['memory'][stage] for row in values if row['memory'][stage].get('samples')]
                got = group['phases'][stage]
                require(got['runsWithSamples'] == len(available), 'summary dropped unavailable phase data')
                if not available:
                    continue
                for field in ('pss_bytes', 'rss_bytes'):
                    peaks = [row['peak_' + field] for row in available]
                    require(got[field]['runSampledPeaks'] == peaks, 'summary changed individual phase peaks')
                    for label, expected in [('medianPeak', median(peaks)), ('maxPeak', max(peaks))]:
                        units = got[field][label]
                        require(units['bytes'] == expected and units['MB'] == expected / 1000000 and
                                units['MiB'] == expected / 1048576, 'summary phase median/max/unit conversion differs')
                require(math.isclose(got['sampledCpuMedianSeconds'], median(row['sampled_cpu_s'] for row in available), abs_tol=1e-9),
                        'summary sampled CPU median differs')
            flows = [flow for value in values for flow in value['flows']]
            for field, label in [('first_byte_ms', 'pooledP95FirstByteMs'), ('total_ms', 'pooledP95TotalMs')]:
                expected = sorted(flow[field] for flow in flows)[math.ceil(.95 * len(flows)) - 1]
                require(group[label] == expected, 'summary pooledP95 differs')
        pairs = {}
        for entry, row in zip(summary['runs'], rows):
            pairs.setdefault(entry['pair'], {})[entry['mode']] = row
        deltas = [pairs[i]['rust']['memory']['load']['peak_pss_bytes'] - pairs[i]['go']['memory']['load']['peak_pss_bytes'] for i in range(1, 6)]
        require(report['pairedLoadPssDeltaRustMinusGoBytes'] == deltas and
                report['medianPairedLoadPssDeltaRustMinusGo']['bytes'] == median(deltas), 'summary paired load PSS changes differ')
        proof['reportIndependentlyRecomputed'] = True
    print(json.dumps(proof, indent=2))


if __name__ == '__main__':
    main()
