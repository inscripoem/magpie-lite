#!/usr/bin/env python3
"""Run the shared 30-request fixture against Go and Rust using original Bun framing."""

import argparse
import json
from pathlib import Path
import runpy
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', type=Path, required=True)
    parser.add_argument('--go-gateway', type=Path, required=True)
    parser.add_argument('--rust-gateway', type=Path, required=True)
    parser.add_argument('--catalog', type=Path, required=True)
    parser.add_argument('--bun', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--trials', type=int, default=3)
    args = parser.parse_args()
    repo = args.repo.resolve(strict=True)
    runner = repo / 'build/lite/experiments/gateway-entrypoint/compare.py'
    catalog = args.catalog.resolve(strict=True)
    sys.path.insert(0, str(repo / 'build/lite'))
    import benchmark

    original_environment = benchmark.environment

    def environment(home):
        values = original_environment(home)
        values['MAGPIE_LITE_RUST_FIXTURE'] = '1'
        values['MAGPIE_LITE_RUST_CATALOG'] = str(catalog)
        return values

    benchmark.environment = environment
    sys.argv = [str(runner), '--repo', str(repo), '--bun', str(args.bun),
                '--stock', str(args.go_gateway), '--handler', str(args.rust_gateway),
                '--out', str(args.out), '--trials', str(args.trials)]
    try:
        runpy.run_path(str(runner), run_name='__main__')
    finally:
        benchmark.environment = original_environment

    path = args.out / 'result.json'
    result = json.loads(path.read_text(encoding='utf-8'))
    result['rust_fixture_scope'] = 'Two real Bun providers, synthetic accounts, models and streamed Chat Completions. No native windows, usage accounting, or wider Magpie APIs.'
    result['catalog_sha256'] = benchmark.digest_file(catalog)
    for sample in result['runs']:
        if sample['variant'] == 'handler':
            accounts = sample['synthetic_account_requests']
            if not all(accounts.get(key, 0) > 0 for key in benchmark.FAKE_KEYS):
                raise RuntimeError('Rust did not exercise all three fixture accounts')
            sample['variant'] = 'rust'
        else:
            sample['variant'] = 'go'
    result['binaries'] = {'go': result['binaries']['stock'], 'rust': result['binaries']['handler']}
    path.write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
