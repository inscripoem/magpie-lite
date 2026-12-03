#!/usr/bin/env python3
"""Pair the normal plugin host with the native upload trial on the same binary."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import benchmark as bench


def measured(binary, bun, concurrency, settle, mode, path, variant, memory_limit=None, heap_path=None):
    path.unlink(missing_ok=True)
    observations = path.with_suffix('.observed.jsonl')
    observations.unlink(missing_ok=True)
    drained = path.with_suffix('.drained')
    drained.unlink(missing_ok=True)
    original_environment = bench.environment
    original_sampler = bench.Sampler
    original_second = bench.SECOND_PLUGIN
    if mode:
        original = original_second.read_text()
        line = '        return fetch(url, { ...init, headers })'
        if original.count(line) != 1:
            raise RuntimeError('synthetic provider anchor changed')
        checks = {
            'clone': 'await response.clone().text()',
            'retain': '''const timer = setInterval(() => {
          if (!fs.existsSync(process.env.FAKE_NATIVE_DRAINED)) return
          clearInterval(timer)
          const locked = response.body.locked
          let canRead = false
          try { response.body.getReader().releaseLock(); canRead = true } catch {}
          fs.appendFileSync(process.env.FAKE_NATIVE_OBSERVATIONS, JSON.stringify({
            locked, used: response.bodyUsed, canRead,
          }) + "\\n")
        }, 20)''',
            'repack': 'return new Response(response.body, { status: response.status, headers: response.headers })',
        }
        fixture = path.with_suffix('.mjs')
        fixture.write_text('import fs from "node:fs"\n' + original.replace(line, '''        const response = await fetch(url, { ...init, headers })
        ''' + checks[mode] + ('\n        return response' if mode != 'repack' else '')))
        bench.SECOND_PLUGIN = fixture

    def environment(home):
        env = original_environment(home)
        env['MAGPIE_LITE_NATIVE_UPLOAD_REPORT'] = str(path)
        env['FAKE_NATIVE_OBSERVATIONS'] = str(observations)
        env['FAKE_NATIVE_DRAINED'] = str(drained)
        if variant != 'control':
            env['MAGPIE_LITE_NATIVE_UPLOAD'] = 'iterator' if variant.startswith('iterator') else '1'
        if variant == 'iterator-capped':
            env['GOMEMLIMIT'] = memory_limit
        return env

    class DrainSampler(original_sampler):
        def metrics(self, stage):
            result = super().metrics(stage)
            if stage == 'load':
                drained.touch()
            return result

    if mode == 'retain':
        bench.Sampler = DrainSampler
    bench.environment = environment
    try:
        result = bench.run(binary, bun, concurrency, 0 if mode else .005, heap_path=heap_path,
                           settle_seconds=settle, mixed_plugins=True)
    finally:
        bench.environment = original_environment
        bench.Sampler = original_sampler
        bench.SECOND_PLUGIN = original_second
    events = path.read_text().splitlines() if path.exists() else []
    wanted = concurrency + 2
    if mode in ('clone', 'repack'):
        wanted = 1 + (concurrency + 1) // 2
    if variant == 'control':
        wanted = 0
    if events.count('opened') != wanted or events.count('complete') != wanted or len(events) != 2 * wanted:
        raise RuntimeError(f'{variant} wanted {wanted} complete native uploads, got {events!r}')
    if observations.exists():
        result['retained_responses'] = [json.loads(line) for line in observations.read_text().splitlines()]
    if mode == 'retain':
        observed = result.get('retained_responses', [])
        if len(observed) != 1 + concurrency // 2 or not all(x['used'] for x in observed):
            raise RuntimeError(f'incomplete retained-Response observations: {observed}')
    return {'variant': variant, 'native_uploads': wanted, **result}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('binary', type=Path)
    p.add_argument('--bun', required=True, type=Path)
    p.add_argument('--concurrency', nargs='+', type=int, default=(5, 30))
    p.add_argument('--trials', type=int, default=3)
    p.add_argument('--settle', type=int, default=0)
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--mode', choices=('clone', 'retain', 'repack'))
    p.add_argument('--candidate-only', action='store_true')
    p.add_argument('--compare-to', type=Path, help='Compare two binaries using the same transfer')
    p.add_argument('--transfer', choices=('native', 'iterator'), default='iterator')
    p.add_argument('--go-limit', help='Compare two iterator transfers with and without this Go soft limit')
    p.add_argument('--heap-dir', type=Path, help='Collect Go profiles after each measured load')
    a = p.parse_args()
    path = a.out.resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    binary = a.binary.resolve()
    bun = a.bun.resolve()
    if a.compare_to and (a.candidate_only or a.go_limit):
        p.error('--compare-to uses the same transfer and Go settings for both binaries')
    variants = {name: (binary, name) for name in ('control', a.transfer)}
    if a.candidate_only:
        del variants['control']
    if a.compare_to:
        variants = {'baseline': (a.compare_to.resolve(), a.transfer), 'candidate': (binary, a.transfer)}
    if a.go_limit:
        if a.transfer != 'iterator' or a.candidate_only or a.mode:
            p.error('--go-limit compares ordinary iterator runs')
        variants = {name: (binary, name) for name in ('iterator', 'iterator-capped')}
    report = {
        'utc': datetime.now(timezone.utc).isoformat(),
        'binary_sha256': bench.digest_file(binary),
        'bun_sha256': bench.digest_file(bun),
        'bun_version': subprocess.check_output([str(bun), '--version'], text=True).strip(),
        'mode': a.mode, 'pause_per_16k_ms': 0 if a.mode else 5,
        'go_memory_limit': a.go_limit,
        'all_streams_verified': True, 'runs': [],
    }
    if a.compare_to:
        report['baseline_binary_sha256'] = bench.digest_file(variants['baseline'][0])
    names = list(variants)
    for trial in range(1, a.trials + 1):
        order = names if trial % 2 else names[::-1]
        for concurrency in a.concurrency:
            for name in order:
                print(f'{trial} {concurrency} {name}', flush=True)
                log = path.parent / f'{path.stem}-{trial}-{concurrency}-{name}.log'
                heap_path = a.heap_dir / (log.stem + '.pb.gz') if a.heap_dir else None
                binary_for_run, transfer = variants[name]
                row = measured(binary_for_run, bun, concurrency, a.settle, a.mode, log, transfer, a.go_limit, heap_path)
                if a.compare_to:
                    row['binary'] = name
                report['runs'].append({'trial': trial, **row})
                path.write_text(json.dumps(report, indent=2) + '\n')
                print('  verified', row['native_uploads'], 'native uploads, peak PSS',
                      round(row['load']['peak_pss_bytes'] / 2**20, 2), flush=True)


if __name__ == '__main__':
    main()
