#!/usr/bin/env python3
"""Try the transport patches on a clean upstream-trial tree."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
BODY = HERE.with_name('plugin-body-transport')


def git(repo, *args):
    return subprocess.check_output(['git', '-C', str(repo), *args])


def compare(directory, expected):
    return {
        name: {'expected': digest, 'actual': hashlib.sha256((directory / name).read_bytes()).hexdigest()}
        for name, digest in expected.items()
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('repo', type=Path)
    parser.add_argument('trial', type=Path, help='JSON report from build/lite/upstream_trial.py')
    args = parser.parse_args()
    trial = json.loads(args.trial.read_text(encoding='utf-8'))
    tree = trial.get('candidate_tree')
    if trial.get('status') != 'clean' or not isinstance(tree, str) or not re.fullmatch('[0-9a-f]{40}', tree):
        parser.error('the trial must identify a clean merge tree')
    if git(args.repo, 'cat-file', '-t', tree).strip() != b'tree':
        parser.error('the reported object is not a tree')

    original = json.loads((BODY / 'source-sha256.json').read_text(encoding='utf-8'))
    socket = json.loads((HERE / 'source-sha256.json').read_text(encoding='utf-8'))
    patches = (
        (BODY / 'transport.patch', socket['carrier_inputs']),
        (HERE / 'carrier.patch', socket['carrier_outputs']),
        (HERE / 'half-close.patch', socket['graceful_error_outputs']),
    )
    report = {k: trial[k] for k in ('lite_commit', 'upstream_commit', 'candidate_tree')}
    report['stages'] = []
    with tempfile.TemporaryDirectory(prefix='magpie-transport-trial-') as temp:
        root = Path(temp)
        for name in original:
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(git(args.repo, 'show', f'{tree}:{name}'))
        report['base'] = compare(root, original)
        for patch, guard in patches:
            check = subprocess.run(['git', 'apply', '--no-index', '--check', str(patch)], cwd=root,
                                   capture_output=True, text=True)
            stage = {'patch': patch.name, 'applies': check.returncode == 0}
            report['stages'].append(stage)
            if not stage['applies']:
                stage['error'] = check.stderr.strip()
                print(json.dumps(report, indent=2))
                raise SystemExit(1)
            subprocess.run(['git', 'apply', '--no-index', str(patch)], cwd=root, check=True)
            stage['files'] = compare(root, guard)
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
