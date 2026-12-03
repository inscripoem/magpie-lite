#!/usr/bin/env python3
"""Generate the isolated Go loop-unit candidate and pinned regression overlays."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess

HERE = Path(__file__).resolve().parent
TARGET = 'internal/gateway/loop_guard.go'
BASE = 'b5f7f96ec66bbf382bfe780fded5833d13323b718550d923703a631af254ae59'
CANDIDATE = 'ee3825aca863b8a5656896cdfdf76b75033831019bbffb4962c2fee114558b0e'
TESTS = {
    'internal/gateway/lite_legacy_unit_test.go': 'de51eddb5b94d59650ae3da88e0d87eba55af8b512d3377acd612c554934f94d',
    'internal/gateway/lite_reuse_test.go': '963e246d58167a1b216bb48abb7c82ca2f9d227a2772b287cbe8bb34975f5262',
}


def verify(path, expected):
    actual = hashlib.sha256(path.read_bytes()).hexdigest()
    if actual != expected:
        raise ValueError(f'{path} changed; review this code before rebasing the experiment')


def save_overlay(path, source, repo, names):
    values = {str(repo/name): str(source/name) for name in names}
    path.write_text(json.dumps({'Replace': values}, indent=2) + '\n')


def make_runner(repo, out):
    path = repo/'build/lite/experiments/plugin-body-transport/measure.py'
    code = path.read_text()
    anchors = {
        'sys.path.insert(0, str(Path(__file__).resolve().parents[2]))':
            "root = Path(__file__).with_name('checkout-path.txt').read_text().strip()\nsys.path.insert(0, str(Path(root)/'build/lite'))",
        "choices=('native', 'iterator')": "choices=('control', 'native', 'iterator')",
    }
    for old, new in anchors.items():
        if code.count(old) != 1:
            raise ValueError(f'paired runner changed near {old!r}')
        code = code.replace(old, new)
    (out/'measure.py').write_text(code)
    (out/'checkout-path.txt').write_text(str(repo) + '\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('repo', type=Path)
    parser.add_argument('out', type=Path)
    args = parser.parse_args()
    repo, out = args.repo.resolve(), args.out.resolve()
    verify(repo/TARGET, BASE)
    for name in TESTS:
        if (repo/name).exists():
            raise ValueError(f'only add comparison fixtures over a checkout without {name}')
    source = out/'source'
    source.mkdir(parents=True)
    (source/TARGET).parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(repo/TARGET, source/TARGET)
    apply = ['git', 'apply', '--no-index']
    subprocess.run([*apply, str(HERE/'loop-unit.patch')], cwd=source, check=True)
    subprocess.run([*apply, *['--include='+name for name in TESTS], str(HERE.parent/'gateway-observers.patch')],
                   cwd=source, check=True)
    verify(source/TARGET, CANDIDATE)
    for name, digest in TESTS.items():
        verify(source/name, digest)
    save_overlay(out/'overlay.json', source, repo, [TARGET, *TESTS])
    save_overlay(out/'red-overlay.json', source, repo, TESTS)
    make_runner(repo, out)
    print(out/'overlay.json')


if __name__ == '__main__':
    main()
