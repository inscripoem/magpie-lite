#!/usr/bin/env python3
"""Independent verification of unchanged-module Go/3a09 refusal evidence."""
import argparse
import hashlib
import json
from pathlib import Path

GO = '362b4683bee4964a23abb4a5d621a93e7ba721ca611620fe702411ca380163e1'
CURRENT = '3a09ef59312a71529033a72437b2a429bb853baf780b1a4f61d3e870910817ff'
BUN = 'a83d263767d839e4d2649ca8e35d07159c7afc99afdc96d731ced29e056dda0c'
HOST = '126add51950508571124cd1b410c1bae4d4bb46f8b7a5e65b73126b70529befc'
SPECS = ['@fixture/opencode-fake@1.2.3', '@fixture/opencode-renew@1.2.3']


def require(ok, why):
    if not ok:
        raise ValueError(why)


def read(path):
    return json.loads(path.read_bytes())


def inspect(folder, mode, binary):
    value = read(folder / 'result.json')
    require(value['binarySHA256'] == binary and value['bunSHA256'] == BUN, mode + ': binary pin differs')
    events = [json.loads(line) for line in (folder / 'bun-rpc.jsonl').read_text().splitlines()]
    starts = [e for e in events if e['event'] == 'start']
    require(len(starts) == 1 and {e['actualBunPID'] for e in events} == {starts[0]['actualBunPID']}, mode + ': host is not unique')
    require(starts[0]['binarySHA256'] == BUN and starts[0]['scripts']['host.js'] == HOST, mode + ': Bun/host changed')
    requests = [e['message'] for e in events if e['event'] == 'request']
    init = [r for r in requests if r['method'] == 'init']
    require(len(init) == 1 and [row['spec'] for row in init[0]['params']['plugins']] == SPECS, mode + ': wrong actual plugins')
    expired = [e for e in events if e['event'] == 'notification' and e['message'].get('event') == 'signIn'
               and e['message'].get('provider') == 'renewco' and e['message'].get('account') == 'renewco#2'
               and e['message'].get('said') == 'expired']
    require(len(expired) == 1, mode + ': real expired notification missing/duplicated')
    refusal = value['refusal']
    require(refusal['response']['status'] == 401 and len(refusal['vendor']) == 1, mode + ': real refusal absent')
    vendor = refusal['vendor'][0]
    require(vendor['authorization'] == 'Bearer synthetic-renew-two' and vendor['path'] == '/v1/chat/completions'
            and vendor['body']['model'] == 'renew-1' and vendor['vendorStatus'] == 401, mode + ': wrong vendor target')
    require((folder / 'renewals.log').read_text().splitlines() == ['r-gone-two'], mode + ': refresh was not actually refused once')
    require(read(folder / 'final-plugin-auth.json') == read(folder / 'plugin-auth.expired.json'), mode + ': refused auth was rewritten')
    before = read(folder / 'logins.boot.json') if mode == 'go' else None
    after = read(folder / 'logins.after-refusal.json')
    require(after == value['finalLogins'] and len(after) == 4, mode + ': actual persisted state differs from report')
    require(all(not row.get('lapsed') for row in after if row['home'] != 'renewco#2'), mode + ': other account changed')
    pid = starts[0]['actualBunPID']
    require(value['actualBun']['pid'] == pid and value['actualBun']['pidAbsentAfterStop'], mode + ': host cleanup not established')
    return value, before, after, pid


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    args = parser.parse_args()
    root = args.archive.resolve()
    go, before, go_after, go_pid = inspect(root / 'go', 'go', GO)
    current, _, current_after, current_pid = inspect(root / '3a09', '3a09', CURRENT)
    require(go['status'] == 'passed' and current['status'] == 'failed' and
            current['error'] == 'FAIL: actual 3a09 did not persist the original Go rejected OAuth sign-in state',
            'the actual current failure is not the targeted red')
    blob = (root / 'go/logins.boot.json').read_bytes()
    require(current['goLoginInputSHA256'] == hashlib.sha256(blob).hexdigest(), 'the exact Go login input was not preserved')
    require(current['beforeAccounts'] == go['beforeAccounts'] and current['afterAccounts'] == go['afterAccounts'],
            'original public account IDs/pins/rows changed')
    require(current_after == before, '3a09 changed another persisted login field')
    by_slot = {row['home']: row for row in before}
    for row in go_after:
        initial = by_slot[row['home']]
        require({k: v for k, v in row.items() if k != 'lapsed'} == initial, 'Go changed unrelated persisted login fields')
    expected_lapse = "two@renew's RenewCo sign-in has expired — sign in again"
    require(go['targetLapsed'] == expected_lapse and current['targetLapsed'] == '', 'target persistence difference absent')
    go_error = go['refusal']['response']['value']['error']
    current_error = current['refusal']['response']['value']['error']
    require(go_error['message'] == 'RenewCo: synthetic expired OAuth credential (HTTP 401, invalid_api_key)' and
            current_error['message'] == 'synthetic expired OAuth credential', 'the second error-body red disappeared')
    require({k: v for k, v in go_error.items() if k != 'message'} ==
            {k: v for k, v in current_error.items() if k != 'message'}, 'error fields other than message unexpectedly differ')
    print(json.dumps({'status': 'verified-real-red', 'actualBunPIDs': [go_pid, current_pid],
        'unchangedModules': True, 'sameOriginalGoLoginBytes': True, 'sameFourOriginalPins': True,
        'refusal': 'one actual r-gone-two hook and one correctly scoped private vendor401 on each runtime',
        'differences': ['3a09 omitted original Go persisted lapsed state', '3a09 omitted provider/status/code error message qualification'],
        'warmActualLoadRPCs': {'go': len(go['warmLoadRPCs']), 'current3a09': len(current['warmLoadRPCs'])},
        'otherPersistedAccountsUnchanged': True, 'resources': 'not measured'}, indent=2))


if __name__ == '__main__':
    main()
