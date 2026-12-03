#!/usr/bin/env python3
"""Small offline guards for the benchmark, with no actual gateway or Bun."""
from copy import deepcopy
from email.message import Message
import io
import importlib.util
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import ownership

spec = importlib.util.spec_from_file_location('dual_load_guards', Path(__file__).with_name('compare.py'))
load = importlib.util.module_from_spec(spec)
spec.loader.exec_module(load)


def bindings():
    values = []
    for role, provider, slot, credential, model in [
        ('fake-few', 'fakeco', 'fakeco', 'few', 'fakeco/fake-1'),
        ('renew-one', 'renewco', 'renewco', 'synthetic-renew-one', 'renewco/renew-1'),
        ('fake-many', 'fakeco', 'fakeco#2', 'many-4567', 'fakeco/fake-1'),
        ('renew-two', 'renewco', 'renewco#2', 'synthetic-renew-two', 'renewco/renew-1')]:
        values.append({'role': role, 'provider': provider, 'slot': slot, 'credential': credential,
                       'model': model, 'pin': provider + '/guard-' + role, 'id': 'guard-' + role})
    return values


def ledger(planned):
    rows = []
    for job in planned:
        models = ['fake-1'] if job['role'] == 'fake-few' else sorted(['fake-1', 'fake-before', 'fake-claude', 'fake-gemini'])
        rows.append({'message': job['message'], 'authorization': 'Bearer ' + job['credential'],
                     'path': '/v1/chat/completions', 'model': job['model'].split('/', 1)[1],
                     'plugin_model': 'fake-1' if job['provider'] == 'fakeco' else None,
                     'plugin_models': models if job['provider'] == 'fakeco' else None})
    return rows


class Reply(io.BytesIO):
    status = 200

    def __init__(self, body):
        super().__init__(body)
        self.headers = Message()
        self.headers['Content-Type'] = 'text/event-stream'


class Guards(unittest.TestCase):
    def test_runtime_identity_entrypoint_is_available_to_actual_preflight(self):
        self.assertTrue(callable(load.host_identity))
        self.assertTrue(callable(load.usage_evidence))
        self.assertTrue(callable(load.Scope))

    def launch_faults(self, *, constructor=False, multiple=False):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        directory = Path(folder.name) / 'out'
        directory.mkdir()
        args = SimpleNamespace(go=Path('/owned/fake-gateway'), bun=Path('/owned/fake-bun'))
        process = SimpleNamespace(pid=100)
        sampler = SimpleNamespace(known={100: 11, 200: 22}, rows=[], timing=lambda: {})
        sampler.finish = lambda: None
        if multiple:
            def bad_finish():
                raise RuntimeError('finishfault')
            sampler.finish = bad_finish
        def seed(config):
            (config / 'plugin-auth.json').write_bytes(b'{}')
        def write(path, value):
            if multiple and path.name == 'samples.json':
                raise OSError(28, 'samplefault ENOSPC')
        cleaned = []
        def clean(actual, known, scope):
            cleaned.append(dict(known))
            if multiple:
                raise RuntimeError('cleanupfault')
            return {'allExited': True}
        def construct(pid):
            if constructor:
                raise RuntimeError('constructionfault')
            return sampler
        result = {}
        fake_scope = SimpleNamespace(register=lambda process: None)
        with patch.object(load, 'Scope', return_value=fake_scope), \
             patch.object(load.multi, 'seed', seed), patch.object(load.subprocess, 'Popen', return_value=process), \
             patch.object(load, 'Sampler', construct), patch.object(load.bench, 'process_stat', return_value=('S', 11, 0, 1)), \
             patch.object(load.bench, 'snapshot', return_value=[{'pid': 100, 'born': 11}, {'pid': 200, 'born': 22}]), \
             patch.object(load, 'cleanup', clean), patch.object(load, 'save', write):
            try:
                with load.launch(args, 'go', directory, 'http://127.0.0.1:1', b'[]', result):
                    if multiple:
                        raise ValueError('validationfault')
            except BaseException as error:
                return error, cleaned, result
        self.fail('fault injection unexpectedly passed')

    def test_sampler_constructor_failure_still_reaps_verified_descendants(self):
        error, cleaned, result = self.launch_faults(constructor=True)
        self.assertIn('constructionfault', str(error))
        self.assertEqual(cleaned, [{100: 11, 200: 22}])
        self.assertTrue(result['cleanup']['allExited'])

    def test_primary_sampler_enospc_and_cleanup_errors_all_remain_visible(self):
        error, cleaned, result = self.launch_faults(multiple=True)
        def leaves(value):
            if isinstance(value, BaseExceptionGroup):
                return [text for child in value.exceptions for text in leaves(child)]
            return [repr(value)]
        errors = ' '.join(leaves(error))
        for expected in ('validationfault', 'finishfault', 'samplefault', 'cleanupfault'):
            self.assertIn(expected, errors)
        self.assertEqual(len(cleaned), 1)
        self.assertFalse(result['cleanup']['allExited'])

    def test_sealed_reference_and_raw_login_sha_are_both_required(self):
        actual = load.REPO / 'docs/checks/2026-12-03/rust-multiple-installed/go'
        load.reference(actual)
        for changed in ('result.json', 'logins.boot.json'):
            with tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                for name in ('result.json', 'logins.boot.json'):
                    raw = (actual / name).read_bytes()
                    (root / name).write_bytes(raw + (b' ' if name == changed else b''))
                with self.assertRaisesRegex(RuntimeError, 'sealed actual Go'):
                    load.reference(root)

    def test_expiry_is_actually_read_within_date_range_and_unchanged(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'plugin-auth.json'
            path.write_bytes(load.stable_auth())
            self.assertEqual(set(load.check_auth(path, load.sha(path)).values()), {4102444800000})
            wrong = json.loads(path.read_bytes())
            wrong['renewco#2']['expires'] = 9000000000000000
            path.write_bytes(load.multi.base.encode(wrong))
            with self.assertRaisesRegex(RuntimeError, 'actual runtime OAuth expiry'):
                load.check_auth(path, load.sha(path))

    def test_crashed_root_does_not_leave_a_verified_bun_running(self):
        states = {200: {'pid': 200, 'state': 'S', 'born': 22, 'ppid': 1000, 'pgrp': 200}}
        def stat(pid):
            if pid not in states:
                raise FileNotFoundError(pid)
            return states[pid]
        scope = ownership.Scope.__new__(ownership.Scope)
        scope.root, scope.driver = 100, 1000
        scope.home = Path('/private/magpie-lite-bench-guard')
        scope.known = {200: dict(states[200])}
        scope.uncertain, scope.signals = [], []
        scope.collect = lambda: dict(states)
        scope.describe = lambda row: row
        process = SimpleNamespace(pid=100, poll=lambda: 1, wait=lambda timeout: 1)
        with patch.object(ownership, 'basic', stat), patch.object(load.os, 'pidfd_open', return_value=99), \
             patch.object(ownership.signal, 'pidfd_send_signal', side_effect=lambda fd, sig: states.pop(200, None)) as send, \
             patch.object(load.os, 'close'):
            result = load.cleanup(process, {}, scope)
        self.assertTrue(result['rootExitedBeforeCleanup'])
        self.assertTrue(result['allExited'])
        send.assert_called_once()
        self.assertTrue(result['signals'][0]['pidfd'])

    def test_pid_reuse_never_signals_an_unrelated_replacement(self):
        def stat(pid):
            if pid == 200:
                return {'pid': 200, 'state': 'S', 'born': 23, 'ppid': 1000, 'pgrp': 200}
            raise FileNotFoundError(pid)
        scope = ownership.Scope.__new__(ownership.Scope)
        scope.uncertain, scope.signals = [], []
        with patch.object(ownership, 'basic', stat), patch.object(load.os, 'pidfd_open', return_value=99), \
             patch.object(ownership.signal, 'pidfd_send_signal') as send, patch.object(load.os, 'close'):
            scope.send(200, {'born': 22}, 15)
        send.assert_not_called()

    def test_cleanup_without_verified_scope_refuses_to_claim_success(self):
        with self.assertRaisesRegex(RuntimeError, 'no verified subreaper'):
            load.cleanup(SimpleNamespace(pid=100), {100: 11})

    def test_exact30_jobs_cover_two_providers_and_all_four_accounts(self):
        planned = load.jobs(bindings(), 30)
        self.assertEqual(load.Counter(job['role'] for job in planned),
                         {'fake-few': 8, 'fake-many': 7, 'renew-one': 8, 'renew-two': 7})
        self.assertEqual(load.Counter(job['provider'] for job in planned), {'fakeco': 15, 'renewco': 15})
        self.assertEqual(len({job['message'] for job in planned}), 30)

    def test_ledger_rejects_missing_duplicate_wrong_token_and_crossed_model_scope(self):
        planned = load.jobs(bindings(), 4)
        correct = ledger(planned)
        self.assertEqual(sum(load.verify_vendor(correct, planned).values()), 4)
        changed = []
        changed.append(correct[:-1])
        changed.append(correct + [correct[0]])
        wrong = deepcopy(correct)
        wrong[1]['authorization'] = 'Bearer few'
        changed.append(wrong)
        scope = deepcopy(correct)
        scope[0]['plugin_models'] = ['fake-1', 'fake-before']
        changed.append(scope)
        for bad in changed:
            with self.assertRaises(RuntimeError):
                load.verify_vendor(bad, planned)

    def test_stream_guard_rejects_truncation_changed_model_and_trailing_data(self):
        job = load.jobs(bindings(), 4)[1]
        event, finish = load.old.events(job['model'], load.bench.TEXT)
        frame = b'data: ' + load.multi.base.encode(event) + b'\n\n'
        tail = b'data: ' + load.multi.base.encode(finish) + b'\n\ndata: [DONE]\n\n'
        body = frame + tail
        digest = load.hashlib.sha256(load.bench.TEXT.encode()).hexdigest()
        gate = SimpleNamespace(wait=lambda timeout: None)
        gateway = SimpleNamespace(origin='http://127.0.0.1:1')
        def check(data):
            opener = SimpleNamespace(open=lambda *args, **kwargs: Reply(data))
            with patch.object(load.bench, 'OPENER', opener):
                return load.request(job, gateway, gate, 1, digest)
        self.assertEqual(check(body)['terminal_events'], 1)
        for bad in [frame, body.replace(b'renewco/renew-1', b'fakeco/fake-1'), body + frame]:
            with self.assertRaises(RuntimeError):
                check(bad)


if __name__ == '__main__':
    unittest.main()
