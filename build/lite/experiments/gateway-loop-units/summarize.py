#!/usr/bin/env python3
"""Summarize latency stages and memory without changing the raw pair file."""
import argparse
import json
import math
from pathlib import Path
import re
from statistics import median
import subprocess

MIB = 1024 * 1024
GO = 'go'


def percent(values, fraction):
    return sorted(values)[math.ceil(len(values) * fraction) - 1]


def latencies(requests):
    first = [request['first_byte_ms'] for request in requests]
    total = [request['total_ms'] for request in requests]
    drain = [t - f for f, t in zip(first, total, strict=True)]
    if min(drain) < 0:
        raise ValueError('recorded completion before the first byte')
    return {stage: {'p50': median(rows), 'p95': percent(rows, .95)}
            for stage, rows in [('first_byte_ms', first), ('after_first_byte_ms', drain), ('completion_ms', total)]}


FUNCTIONS = (
    'unicode/utf8.AppendRune', 'github.com/yetone/magpie/internal/gateway.hasWord',
    'github.com/yetone/magpie/internal/gateway.(*unitRun).add',
    'github.com/yetone/magpie/internal/gateway.(*unitRun).end',
    'github.com/yetone/magpie/internal/gateway.(*loopGuard).feed',
    'github.com/yetone/magpie/internal/gateway.eventWords',
)


def go_profile(path):
    summary = subprocess.check_output([GO, 'tool', 'pprof', '-top', '-unit=bytes',
        '-nodefraction=0', '-edgefraction=0', '-nodecount=0', '-sample_index=alloc_space', str(path)], text=True)
    row = re.compile(r'^\s*(\d+)B?\s+[\d.]+%\s+[\d.]+%\s+(\d+)B?\s+[\d.]+%\s+(\S+)')
    selected = {f.rsplit('/', 1)[-1]: {'flat': 0, 'cumulative': 0} for f in FUNCTIONS}
    for line in summary.splitlines():
        found = row.match(line)
        if found and found[3] in FUNCTIONS:
            selected[found[3].rsplit('/', 1)[-1]] = {'flat': int(found[1]), 'cumulative': int(found[2])}
    return int(re.search(r'\b(\d+)B total', summary)[1]), selected


def summarize(raw, heap_dir):
    report = json.loads(raw.read_text())
    out = {key: report[key] for key in ('utc', 'binary_sha256', 'baseline_binary_sha256', 'bun_sha256',
                                       'bun_version', 'pause_per_16k_ms', 'all_streams_verified')}
    measurements = []
    by_concurrency = {}
    for run in report['runs']:
        trial = run['trial']
        n = run['concurrency']
        binary = run['binary']
        expected_accounts = {'synthetic-key': (n+1)//2, 'synthetic-alternate-key': n//2}
        if (run['variant'] != 'control' or run['native_uploads'] or not run['all_streams_verified']
                or len(run['requests']) != n or run['synthetic_account_requests'] != expected_accounts):
            raise ValueError(f'unexpected workload or transport in {binary}/{n}/{trial}')
        load = run['load']
        roles = load['by_process_role']
        bun = next(counters for name, counters in roles.items() if name == 'bun' or name.startswith('bun-'))
        heap = heap_dir / f'{raw.stem}-{trial}-{n}-{binary}.pb.gz'
        allocated, sites = go_profile(heap)
        measured = {
            'trial': trial, 'concurrency': n, 'binary': binary,
            'startup_to_models_ms': run['startup_to_plugin_ready_ms'],
            'idle_tree_peak_pss_mib': run['idle']['peak_pss_bytes']/MIB,
            'tree_peak_pss_mib': load['peak_pss_bytes']/MIB,
            'tree_median_pss_mib': load['median_pss_bytes']/MIB,
            'gateway_peak_pss_mib': roles['gateway']['peak_pss_bytes']/MIB,
            'bun_peak_pss_mib': bun['peak_pss_bytes']/MIB,
            'tree_sampled_cpu_s': load['sampled_cpu_s'],
            'process_tree_samples': load['samples'],
            'go_alloc_space_mib': allocated/MIB,
            'go_allocation_sites_bytes': sites,
            'go_live_heap_mib': run['post_load_go_heap']['liveHeap']/MIB,
            'go_gc_count': run['post_load_go_heap']['numGC'],
            'latencies_ms': latencies(run['requests']),
        }
        measurements.append(measured)
        by_concurrency.setdefault(n, {}).setdefault(binary, []).append((measured, run['requests']))
    out['runs'] = measurements
    out['summaries'] = {}
    for n, binaries in sorted(by_concurrency.items()):
        sections = {}
        for name, runs in binaries.items():
            keys = runs[0][0].keys() - {'trial', 'concurrency', 'binary', 'latencies_ms', 'go_allocation_sites_bytes'}
            sections[name] = {
                'medians': {key: median(stats[key] for stats, _ in runs) for key in sorted(keys)},
                'latencies_ms': latencies([req for _, requests in runs for req in requests]),
            }
        control, new = sections['baseline'], sections['candidate']
        sections['delta'] = {
            'medians': {key: new['medians'][key] - val for key, val in control['medians'].items()},
            'latencies_ms': {stage: {p: new['latencies_ms'][stage][p] - val for p, val in values.items()}
                             for stage, values in control['latencies_ms'].items()},
        }
        out['summaries'][n] = sections
    return out


def main():
    cmd = argparse.ArgumentParser(description=__doc__)
    cmd.add_argument('raw', type=Path)
    cmd.add_argument('heap_dir', type=Path)
    args = cmd.parse_args()
    print(json.dumps(summarize(args.raw, args.heap_dir), indent=2))


if __name__ == '__main__':
    main()
