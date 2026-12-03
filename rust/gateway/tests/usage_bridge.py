#!/usr/bin/env python3
"""Build a source-guarded Go bridge, then run the actual file interop test.

This starts Go/Cargo only when explicitly called in an assigned test slot.
No vendor, credential, Bun, gateway, benchmark or network is used.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess

PIN = '18ce2cf158a380e46b0d6f941343f9bf4b4901fb'
REPO = Path(__file__).resolve().parents[3]
SOURCES = ('internal/usage/usage.go', 'internal/usage/ledger.go', 'internal/usage/probes.go')


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False, description=__doc__)
    parser.add_argument('--go', type=Path, required=True)
    parser.add_argument('--cargo', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--manifest-path', type=Path, default=REPO / 'rust/gateway/Cargo.toml')
    args = parser.parse_args()
    go, cargo = args.go.resolve(strict=True), args.cargo.resolve(strict=True)
    manifest = args.manifest_path.resolve(strict=True)
    out = args.out.resolve()
    if out.exists():
        parser.error('use a new private output directory')
    sources = {}
    for name in SOURCES:
        expected = subprocess.check_output(['git', 'show', f'{PIN}:{name}'], cwd=REPO)
        actual = (REPO / name).read_bytes()
        if actual != expected:
            parser.error('Go accounting source differs from the compatibility lock: ' + name)
        sources[name] = hashlib.sha256(actual).hexdigest()
    out.mkdir(mode=0o700, parents=True)
    rust_sources = {}
    for name in ('src/usage.rs', 'tests/usage_interop.rs'):
        original = (REPO / 'rust/gateway' / name).read_bytes()
        if (manifest.parent / name).read_bytes() != original:
            parser.error('isolated Rust source is not the actual product source: ' + name)
        rust_sources[name] = hashlib.sha256(original).hexdigest()
    bridge = out / ('usage-go.exe' if os.name == 'nt' else 'usage-go')
    env = os.environ.copy()
    env.update(GOTOOLCHAIN='local', GOPROXY='off', GOMAXPROCS='2', CGO_ENABLED='0', CARGO_NET_OFFLINE='true')
    build = [str(go), 'build', '-p', '2', '-mod=readonly', '-tags', 'nogui', '-o', str(bridge), './rust/gateway/tests/usage_go']
    with (out / 'go-build.log').open('w') as log:
        subprocess.run(build, cwd=REPO, env=env, check=True, stdout=log, stderr=subprocess.STDOUT)
    env['MAGPIE_LITE_USAGE_GO_BRIDGE'] = str(bridge)
    env['MAGPIE_LITE_USAGE_INTEROP_HOME'] = str(out / 'home')
    command = [str(cargo), 'test', '--offline', '--manifest-path', str(manifest),
               '--test', 'usage_interop', '--', '--ignored', '--nocapture']
    with (out / 'rust-interop.log').open('w') as log:
        result = subprocess.run(command, cwd=REPO, env=env, stdout=log, stderr=subprocess.STDOUT)
    report = {'compatibilityPin': PIN, 'goSourceSHA256': sources,
              'rustSourceSHA256': rust_sources,
              'goBridgeSHA256': hashlib.sha256(bridge.read_bytes()).hexdigest(),
              'buildCommand': build, 'testCommand': command, 'testExitCode': result.returncode,
              'scope': 'real Go Append/Load and Rust file interop; no gateway, pricing or full read API claim'}
    (out / 'result.json').write_text(json.dumps(report, indent=2) + '\n')
    raise SystemExit(result.returncode)


if __name__ == '__main__':
    main()
