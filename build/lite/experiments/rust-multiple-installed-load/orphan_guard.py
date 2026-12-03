#!/usr/bin/env python3
"""Actual Linux orphan/pidfd fault proof, separate from Magpie workloads.

A tiny Python owned parent starts the pinned Bun on a private no-network
interval script, then exits before that child is registered or sampled.
The exclusive subreaper must discover, verify, pidfd-stop and reap it.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from ownership import Scope

BUN_SHA = 'a83d263767d839e4d2649ca8e35d07159c7afc99afdc96d731ced29e056dda0c'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bun', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    if hashlib.sha256(args.bun.read_bytes()).hexdigest() != BUN_SHA or args.out.exists():
        raise ValueError('pin Bun and use new fault-evidence output')
    with tempfile.TemporaryDirectory(prefix='magpie-lite-bench-orphan-') as folder:
        home = Path(folder).resolve()
        (home / 'config').mkdir()
        host = home / 'host.js'
        host.write_text('setInterval(() => {}, 1000)\n')
        parent = home / 'parent.py'
        parent.write_text('import os,subprocess,sys\nfrom pathlib import Path\n'
            'p=subprocess.Popen([sys.argv[1],"run",sys.argv[2]],start_new_session=True)\n'
            'Path(sys.argv[3]).write_text(str(p.pid))\nos._exit(23)\n')
        scope = Scope(home, args.bun, Path(sys.executable).resolve(), hashlib.sha256(host.read_bytes()).hexdigest())
        env = {key: os.environ[key] for key in ('PATH', 'LANG') if key in os.environ}
        env.update(HOME=str(home), XDG_CONFIG_HOME=str(home / 'config'), DO_NOT_TRACK='1')
        process = None
        result = {'kind': 'kernel-fault-proof-only; not a provider/performance result'}
        primary = None
        try:
            process = subprocess.Popen([sys.executable, str(parent), str(args.bun), str(host), str(home / 'child.pid')],
                                       env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, start_new_session=True)
            scope.register(process)
            process.wait(timeout=5)
            child = int((home / 'child.pid').read_text())
            result['unregisteredChildBeforeCleanup'] = child not in scope.known
            result['childPID'] = child
            if process.returncode != 23 or not result['unregisteredChildBeforeCleanup']:
                raise RuntimeError('fault did not reproduce parent exit before child registration')
        except BaseException as error:
            primary = error
        finally:
            if process is not None:
                result['cleanup'] = scope.stop(process)
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(json.dumps(result, indent=2) + '\n')
        if primary is not None:
            raise primary
        cleanup = result['cleanup']
        if not cleanup['rootExitedBeforeCleanup'] or not cleanup['ownershipCertain'] or not cleanup['allExited']:
            raise RuntimeError('actual orphan fault cleanup was uncertain or incomplete')
        if not any(item['pid'] == result['childPID'] and item['pidfd'] for item in cleanup['signals']):
            raise RuntimeError('the unregistered live Bun was not safely signalled through a pidfd')
    print(json.dumps({'status': 'passed', 'proof': str(args.out)}))


if __name__ == '__main__':
    main()
