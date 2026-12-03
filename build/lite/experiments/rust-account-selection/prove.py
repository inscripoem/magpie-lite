#!/usr/bin/env python3
"""Exchange synthetic account selection between the real Go and Rust APIs."""
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import fcntl
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import shutil
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import time
from urllib.error import HTTPError

REPO = Path(os.environ.get('MAGPIE_LITE_REPO', Path(__file__).resolve().parents[4])).resolve()
sys.path.insert(0, str(REPO / 'build/lite/experiments/native-provider-roster/lite-native-provider-contract'))
sys.path.insert(0, str(REPO / 'build/lite'))
from provider_contract import WebAPI, benchmark, providers, wait

AGENT = 'plugin:fakeco'
MODEL = 'fakeco/fake-1'


def active(api):
    row = providers(api.call('/api/providers?wait=1'))['fakeco']
    account = row['account']
    return account['user']


def set_other(api, action, user):
    return api.call('/api/login/' + action, {'agent': AGENT, 'user': user})


def check_stream(vendor, address, key):
    with vendor.account_lock:
        vendor.account_requests.clear()
    result = benchmark.request('http://' + address, MODEL)
    with vendor.account_lock:
        assert vendor.account_requests == {key: 1}, 'mock vendor received a different credential'
    return result


@contextmanager
def backend(args, env, home, binary, name, web=False):
    run_env = dict(env)
    address = benchmark.free_address()
    run_env['MAGPIE_ADDR'] = address
    if web:
        address_web = benchmark.free_address()
        run = ['web', '--addr', address_web, '--no-open']
        run_env['MAGPIE_BUN'] = str(args.bun)
        key = run_env['MAGPIE_WEB_KEY']
    else:
        address_web = address
        run = ['serve']
        key = run_env['MAGPIE_LITE_RUST_ROSTER_KEY']
        # The measured fixture writes its compiled-in, transient plugin host
        # inputs once per launch. Only that generated directory is recreated.
        output = home / 'config/magpie/rust-gateway-fixture'
        if output.exists():
            shutil.rmtree(output)
    with (args.out.parent / f'{name}.log').open('w') as log:
        process = subprocess.Popen([str(binary), *run], env=run_env, stdout=log, stderr=log,
                                   start_new_session=True)
        try:
            model, = benchmark.ready(process, 'http://' + address, [MODEL.rsplit('/', 1)[-1]])
            assert model == MODEL, model
            api = WebAPI(address_web)
            wait('loopback web session', lambda: api.read('/?k=' + key))
            wait('actual account list', lambda: active(api))
            yield api, address
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def disk_rows(data):
    return {r['home']: r for r in json.loads(data) if r['agent'] == AGENT}


def untouched_fields(data):
    # Compare raw key/value tokens including spelling, number representation,
    # nested structure and spaces within values, using a separate parser.
    source = data.decode()
    decode = json.JSONDecoder().raw_decode
    pos = source.index('[') + 1
    result = []
    while (source := source[pos:].lstrip())[0] != ']':
        row, at = [], 1
        while (object_part := source[at:].lstrip())[0] != '}':
            key, key_end = decode(object_part)
            value_part = object_part[key_end:].lstrip()[1:].lstrip()
            _, end = decode(value_part)
            member_end = len(object_part) - len(value_part) + end
            if key not in ('first', 'on'):
                row.append(object_part[:member_end])
            at = len(source) - len(object_part[member_end:].lstrip()) + 1
            if object_part[member_end:].lstrip()[0] == '}':
                break
        result.append(row)
        _, row_end = decode(source)
        rest = source[row_end:].lstrip()
        if rest[0] == ']':
            break
        pos = len(source) - len(rest) + 1
    return result


def main():
    parser = ArgumentParser(description=__doc__)
    for option in ('go', 'rust', 'bun', 'catalog', 'out'):
        parser.add_argument('--' + option, required=True, type=Path)
    args = parser.parse_args()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    checks = {'goBinary': str(args.go), 'goSha256': benchmark.digest_file(args.go),
              'rustSha256': benchmark.digest_file(args.rust), 'stages': {}}
    stage = checks['stages']
    with TemporaryDirectory(prefix='magpie-lite-bench-') as temp, ThreadingHTTPServer(('127.0.0.1', 0), benchmark.Vendor) as vendor:
        home = Path(temp).resolve()
        vendor.daemon_threads = True
        vendor.account_requests = {}
        vendor.account_lock = threading.Lock()
        thread = threading.Thread(target=vendor.serve_forever, daemon=True)
        thread.start()
        try:
            env = benchmark.environment(home)
            config = home / 'config/magpie'
            config.mkdir(parents=True)
            settings = config / 'settings.json'
            auth = config / 'plugin-auth.json'
            plugins = config / 'plugins.json'
            logins = config / 'logins.json'
            settings.write_text('{"noStats":true}\n')
            slots = dict(zip(('fakeco', 'fakeco#second', 'fakeco#third', 'lite-fixture-alt'),
                             (*benchmark.FAKE_KEYS, benchmark.ALT_KEY)))
            auth.write_text(json.dumps({slot: {'type': 'api', 'key': key} for slot, key in slots.items()}))
            plugins.write_text(json.dumps({'plugins': [{'spec': str(path)} for path in
                                                (benchmark.FAKE_PLUGIN, benchmark.SECOND_PLUGIN)]}))
            proxy = f'http://127.0.0.1:{vendor.server_port}'
            env.update(FAKE_BASE=proxy + '/v1', FAKE_API=proxy + '/v1', MAGPIE_BUN=str(args.bun),
                       MAGPIE_PLUGIN_CATALOG='off', MAGPIE_DRAIN='0', GOMAXPROCS='4',
                       HTTP_PROXY=proxy, HTTPS_PROXY=proxy, ALL_PROXY=proxy,
                       http_proxy=proxy, https_proxy=proxy, all_proxy=proxy,
                       NO_PROXY='127.0.0.1,localhost', no_proxy='127.0.0.1,localhost', DO_NOT_TRACK='1',
                       MAGPIE_WEB_KEY=secrets.token_hex(16), MAGPIE_LITE_RUST_FIXTURE='1',
                       MAGPIE_LITE_RUST_CATALOG=str(args.catalog), MAGPIE_LITE_NATIVE_UPLOAD='socket',
                       MAGPIE_LITE_NATIVE_UPLOAD_REPORT=str(home / 'upload.events'),
                       MAGPIE_LITE_RUST_ROSTER_KEY=secrets.token_hex(16),
                       MAGPIE_LITE_RUST_ROSTER_NONCE=secrets.token_hex(16),
                       MAGPIE_LITE_RUST_PERSIST_ACCOUNTS='1')
            with backend(args, env, home, args.go, 'go-first', web=True) as (api, address):
                names = {slot: row['user'] for slot, row in disk_rows(logins.read_bytes()).items()}
                assert set(names) == {'fakeco', 'fakeco#second', 'fakeco#third'}
                third, second = names['fakeco#third'], names['fakeco#second']
                set_other(api, 'off', third)
                set_other(api, 'switch', third)
                assert active(api) == third
                check_stream(vendor, address, slots['fakeco#third'])
            first_go = logins.read_bytes()
            before_other = {f: f.read_bytes() for f in (settings, auth, plugins)}
            saved_go = disk_rows(first_go)['fakeco#third']
            assert saved_go['first'] is True and not saved_go.get('on', False)
            stage['go_switch_and_actual_route'] = {'slot': 'fakeco#third', 'selectedButStoredOff': True}

            # Simulate data from a future version without changing known identities.
            opaque = b'"futureOpaque" : {"large":18446744073709551617342,"escaped":"\\u2603","nested":{"first":false}},'
            assert first_go.count(b'{\n') >= 4
            logins.write_bytes(first_go.replace(b'{\n', b'{' + opaque + b'\n'))
            with backend(args, env, home, args.rust, 'rust-first') as (api, address):
                assert active(api) == third
                check_stream(vendor, address, slots['fakeco#third'])
                stage['rust_after_go_restart_and_actual_route'] = {'slot': 'fakeco#third'}
                saved = logins.read_bytes()
                try:
                    set_other(api, 'switch', 'a name absent from the fixture')
                except HTTPError as bad:
                    assert bad.code == 400 and logins.read_bytes() == saved
                else:
                    raise AssertionError('unknown account switched')
                with (config / 'logins.json.lock').open('rb+') as lock, ThreadPoolExecutor(1) as pool:
                    fcntl.flock(lock, fcntl.LOCK_EX)
                    try:
                        change = pool.submit(set_other, api, 'switch', second.upper())
                        time.sleep(0.15)
                        assert not change.done(), 'Rust wrote without the original lock'
                        newer = saved.replace(opaque, opaque + b'"newerOpaque": [1e100, -0, {"on":"untouched"}],', 1)
                        sibling = logins.with_suffix('.fixture')
                        sibling.write_bytes(newer)
                        sibling.chmod(0o600)
                        sibling.replace(logins)
                    finally:
                        fcntl.flock(lock, fcntl.LOCK_UN)
                    change.result(timeout=10)
                assert active(api) == second
                changed = logins.read_bytes()
                after = disk_rows(changed)
                assert after['fakeco#second']['first'] and not after['fakeco#third'].get('first', False)
                assert after['fakeco#third']['on'] is True
                assert untouched_fields(changed) == untouched_fields(newer)
                assert changed.count(opaque) == newer.count(opaque) and b'"newerOpaque": [1e100' in changed
                assert (config / 'logins.json.bak').read_bytes() == newer
                assert logins.stat().st_mode & 0o777 == 0o600
                check_stream(vendor, address, slots['fakeco#second'])
                stage['rust_switch_and_actual_route'] = {'slot': 'fakeco#second', 'oldOn': True,
                    'sameLock': True, 'readAfterLock': True, 'rawFieldsPreserved': True, 'lastGoodBackup': True}
            with backend(args, env, home, args.rust, 'rust-restart') as (api, address):
                assert active(api) == second and logins.read_bytes() == changed
                check_stream(vendor, address, slots['fakeco#second'])
                stage['rust_restart_and_actual_route'] = {'slot': 'fakeco#second'}
            with backend(args, env, home, args.go, 'go-restart', web=True) as (api, address):
                assert active(api) == second
                check_stream(vendor, address, slots['fakeco#second'])
                stage['go_after_rust_restart_and_actual_route'] = {'slot': 'fakeco#second'}
            assert all(f.read_bytes() == value for f, value in before_other.items())
            assert {k: r['id'] for k, r in disk_rows(logins.read_bytes()).items()} == {k: r['id'] for k, r in after.items()}
            checks['untouchedFiles'] = [f.name for f in before_other]
            checks['passed'] = True
        finally:
            vendor.shutdown()
            thread.join(2)
    text = json.dumps(checks, indent=2) + '\n'
    args.out.write_text(text)
    print(text, end='')


if __name__ == '__main__':
    main()
