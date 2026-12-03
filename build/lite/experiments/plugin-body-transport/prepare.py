#!/usr/bin/env python3
"""Prepare local overlays for the fixture-only response experiments."""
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
    parser.add_argument('--sse-buffers', action='store_true', help='Include the SSE buffer reuse candidate')
    args = parser.parse_args()
    root, out = args.root.resolve(), args.out.resolve()
    source = out / 'source'
    checks = json.loads((HERE / 'source-sha256.json').read_text())
    checks[ADDED] = None
    patches = ['transport.patch']
    if args.sse_buffers:
        checks.update(json.loads((HERE / 'sse-buffers-source-sha256.json').read_text()))
        patches.append('sse-buffers.patch')
    for name, digest in checks.items():
        path = root / name
        if digest is None:
            if path.exists():
                raise SystemExit(f'{name} exists in the checkout')
        elif hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise SystemExit(f'{name} changed. Review the response path before rebasing the trial.')
    source.mkdir(parents=True)
    for name, digest in checks.items():
        if digest is not None:
            path = source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(root / name, path)
    for patch in patches:
        subprocess.run(['git', 'apply', '--no-index', str(HERE / patch)], cwd=source, check=True)
    replacements = {str(root / name): str(source / name) for name in checks}
    (out / 'overlay.json').write_text(json.dumps({'Replace': replacements}, indent=2) + '\n')
    print(out / 'overlay.json')


if __name__ == '__main__':
    main()
