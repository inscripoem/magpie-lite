#!/usr/bin/env python3
"""Summarize only independently verified complete five-pair raw evidence."""
import argparse
import importlib.util
import json
import math
from pathlib import Path
from statistics import median

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('dual_report_verify', HERE / 'verify.py')
verify = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verify)


def units(value):
    return {'bytes': value, 'MB': value / 1000000, 'MiB': value / 1048576}


def percentile(values):
    return sorted(values)[math.ceil(.95 * len(values)) - 1]


def summarize(root):
    rows, proof = verify.verify(root)
    if proof['kind'] != 'five-pair-measured':
        raise ValueError('preflight is functionality only; never report it as30-concurrent performance')
    groups = {mode: [row for row in rows if row['mode'] == mode] for mode in ('go', 'rust')}
    report = {'scope': 'Linux headless serve; whole Go-framed vs Rust-socket candidate paths',
              'compatibilityLimit': 'Go retains local request/usage persistence; Rust4896 lacks it. Rust resource result is a restricted prototype lower bound, not full Magpie compatibility or achievement of the complete100MB goal.',
              'warmup': 'four sequential full4MiB streams per run, one for each actual API/OAuth account; no read pause',
              'load': '30x4MiB; per-account8/7/8/7;16KiB read with5ms pause; five fixed alternating pairs',
              'continuousAbsolutePeak': False, 'groups': {}}
    for mode, runs in groups.items():
        stages = {}
        for stage in ('startup', 'warmup', 'idle', 'load', 'rest'):
            available = [row['memory'][stage] for row in runs if row['memory'][stage].get('samples')]
            stages[stage] = {'runsWithSamples': len(available)}
            if available:
                for field in ('pss_bytes', 'rss_bytes'):
                    peaks = [row['peak_' + field] for row in available]
                    stages[stage][field] = {'runSampledPeaks': peaks, 'medianPeak': units(median(peaks)), 'maxPeak': units(max(peaks))}
                stages[stage]['sampledCpuMedianSeconds'] = median(row['sampled_cpu_s'] for row in available)
            stages[stage]['actualMaxSampleStartGapSeconds'] = max(row['sampleTiming'][stage]['maxSampleStartGapSeconds'] for row in runs)
        flows = [flow for row in runs for flow in row['flows']]
        lifetime = [max(sum(proc['pss_bytes'] for proc in sample['processes'])
                        for sample in verify.read(root / f"{index + 1:02d}-{mode}/samples.json") if sample['processes'])
                    for index in range(5)]
        report['groups'][mode] = {'runs': 5, 'verifiedLoadStreams': len(flows), 'verifiedWarmupStreams': 20,
            'phases': stages, 'wholeActiveLifetimeSampledPssPeaks': lifetime,
            'wholeActiveLifetimeMedianPssPeak': units(median(lifetime)), 'wholeActiveLifetimeMaxPssPeak': units(max(lifetime)),
            'pooledP95FirstByteMs': percentile([flow['first_byte_ms'] for flow in flows]),
            'pooledP95TotalMs': percentile([flow['total_ms'] for flow in flows])}
    by_pair = {}
    for entry, row in zip(verify.read(root / 'summary.json')['runs'], rows):
        by_pair.setdefault(entry['pair'], {})[entry['mode']] = row
    report['pairedLoadPssDeltaRustMinusGoBytes'] = [by_pair[index]['rust']['memory']['load']['peak_pss_bytes'] -
                                                  by_pair[index]['go']['memory']['load']['peak_pss_bytes'] for index in range(1, 6)]
    report['medianPairedLoadPssDeltaRustMinusGo'] = units(median(report['pairedLoadPssDeltaRustMinusGoBytes']))
    report['attributionLimit'] = 'implementation and response carrier both changed; no language-only causality claim'
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    args = parser.parse_args()
    print(json.dumps(summarize(args.root.resolve()), indent=2))


if __name__ == '__main__':
    main()
