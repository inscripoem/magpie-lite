#!/usr/bin/env python3
"""Reproduce the fixture-only socket carrier from Magpie's transport overlay."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
TRANSPORT = Path('build/lite/experiments/plugin-body-transport')


def verify(root, hashes):
    for relative, expected in hashes.items():
        path = root / relative
        actual = hashlib.sha256(path.read_bytes()).hexdigest()
        if actual != expected:
            raise SystemExit(f'{path} changed. Review that change before rebasing the socket trial.')


def apply(root, patch):
    subprocess.run(['git', 'apply', '--no-index', str(HERE / patch)], cwd=root, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('repo', type=Path)
    parser.add_argument('out', type=Path)
    parser.add_argument('--sse-buffers', action='store_true', help='Include the separate Go SSE buffer overlay')
    parser.add_argument('--graceful-errors', action='store_true', help='Drain complete chunks before reporting a source error')
    args = parser.parse_args()
    repo, out = args.repo.resolve(), args.out.resolve()
    guards = json.loads((HERE / 'source-sha256.json').read_text())
    verify(repo / TRANSPORT, guards['helper_inputs'])
    invocation = [sys.executable, str(repo / TRANSPORT / 'prepare.py'), str(repo), str(out)]
    if args.sse_buffers:
        invocation.append('--sse-buffers')
    subprocess.run(invocation, check=True, stdout=subprocess.DEVNULL)
    base = out / 'source'
    verify(base, guards['carrier_inputs'])
    apply(base, 'carrier.patch')
    verify(base, guards['carrier_outputs'])
    if args.graceful_errors:
        apply(base, 'half-close.patch')
        verify(base, guards['graceful_error_outputs'])
    tools = out / 'tools'
    tools.mkdir()
    (tools / 'checkout-path.txt').write_text(str(repo) + '\n', encoding='utf-8')
    for name in guards['helper_inputs']:
        shutil.copyfile(repo / TRANSPORT / name, tools / name)
    apply(tools, 'helpers.patch')
    print(out / 'overlay.json')


if __name__ == '__main__':
    main()
