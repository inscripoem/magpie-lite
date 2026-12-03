#!/usr/bin/env python3
"""Prepare the checked, fixture-only plugin response transport overlay."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess


HERE = Path(__file__).resolve().parent
ADDED = 'internal/plugin/native_upload_probe.go'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    parser.add_argument('out', type=Path)
    args = parser.parse_args()
    root, out = args.root.resolve(), args.out.resolve()
    source = out / 'source'
    checks = json.loads((HERE / 'source-sha256.json').read_text())
    for name, digest in checks.items():
        if hashlib.sha256((root / name).read_bytes()).hexdigest() != digest:
            raise SystemExit(f'{name} changed. Review the host response and abort paths before rebasing the trial.')
    if (root / ADDED).exists():
        raise SystemExit(f'{ADDED} exists in the checkout')
    source.mkdir(parents=True)
    for name in checks:
        path = source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / name, path)
    subprocess.run(['patch', '--batch', '--fuzz=0', '-p1', '-i', str(HERE / 'transport.patch')],
                   cwd=source, check=True)
    replacements = {str(root / name): str(source / name) for name in (*checks, ADDED)}
    (out / 'overlay.json').write_text(json.dumps({'Replace': replacements}, indent=2) + '\n')
    print(out / 'overlay.json')


if __name__ == '__main__':
    main()
