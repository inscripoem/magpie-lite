#!/usr/bin/env python3
"""Use the exact stock Go benchmark host with either catalog read mode."""
import hashlib
import json
import os
from pathlib import Path
import sys
from urllib.parse import urlsplit


def digest(path):
    with path.open('rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()


executable = Path(sys.argv[0])
adapter = executable.resolve().parent
config = json.loads((adapter / 'config.json').read_text(encoding='utf-8'))
bun = config['bun']
args = sys.argv[1:]
if args == ['--version']:
    os.execv(bun, [bun, *args])

if executable.name not in ('go-bun-control', 'go-bun-indexed') or len(args) != 4 or args[:2] != ['run', '--preload']:
    raise SystemExit('unsupported Bun invocation for the Go catalog fixture')
home = Path(os.environ['HOME']).resolve(strict=True)
cache = Path(os.environ['XDG_CACHE_HOME']).resolve(strict=True)
host = Path(args[3]).resolve(strict=True)
preload = Path(args[2]).resolve(strict=True)
expected = home / 'cache' / 'magpie' / 'plugin-host'
if (not home.name.startswith('magpie-lite-bench-') or cache != home / 'cache'
        or host.parent != expected or preload.parent != expected
        or host.name != 'host-' + config['hostSha256'][:12] + '.js'
        or not preload.name.startswith('opens-')
        or urlsplit(os.environ['FAKE_BASE']).hostname != '127.0.0.1'
        or os.environ.get('MAGPIE_PLUGIN_CATALOG') != 'off'):
    raise SystemExit('catalog adapter requires the isolated Go benchmark host')

manifest_path = adapter / 'manifest.json'
manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
patched = adapter / 'host.js'
if (digest(host) != config['hostSha256'] or digest(patched) != config['patchedSha256']
        or digest(manifest_path) != config['manifestSha256']
        or digest(expected.parent / 'models.json') != manifest['sha256']):
    raise SystemExit('Go benchmark host or catalog identity changed')

enabled = executable.name == 'go-bun-indexed'
record = {'pid': os.getpid(), 'indexed': enabled, 'host': config['patchedSha256'], 'catalog': manifest['sha256']}
with (adapter / 'go-starts.jsonl').open('a', encoding='utf-8') as log:
    log.write(json.dumps(record) + '\n')
os.environ.update(
    MAGPIE_LITE_CATALOG_INDEXED='1' if enabled else '0',
    MAGPIE_LITE_CATALOG_MANIFEST=str(manifest_path),
    MAGPIE_LITE_CATALOG_MANIFEST_SHA256=config['manifestSha256'],
    MAGPIE_LITE_CATALOG_INDEX_REPORT=str(adapter / 'indexed.jsonl'),
)
os.execv(bun, [bun, *args[:3], str(patched)])
