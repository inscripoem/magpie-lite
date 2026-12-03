#!/usr/bin/env python3
"""Apply the two-provider fixture over the exact, measured B77 source inputs."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
UPSTREAM = 'b6c843dbad7029f16d0d74a994b7c490b2299e10'
MANIFEST_SHA = 'c059c8f94f4ab28a10b2da0975e6ab8a8bb520751f55f403370b81f12342dc18'
BASE_BINARY = 'b77e99093aac7ffae62e79ea55945406c0f5c353a2f29ba54e219e7b341a22c5'
RENEW_SHA = '6bff446afea6d96c26a963d4fe2c1cbbfbca6d93559e58b750f0c2970633a893'
# The inherited non-installed branch also embeds these files. They are not
# selected by this fixture, but must not silently drift between builds.
EXTERNAL_INCLUDES = {
    'internal/plugin/opens.js': '7457bb2fb573fed3ee1afe203ac41f591c6f4abf6d1217c9dcc02579d2136a37',
    'internal/plugin/pi.js': 'f1950b4832339c86282d7267d919dd5625c38f9d31ac5facad3f495b6f2053c8',
    'internal/plugin/testdata/fake/index.js': '24380e0acd7e564a8ee1dedd324a17c516535244ea73e70cca3dd407c0845152',
    'build/lite/benchmark_provider.mjs': 'ebf3c8f92d5a0f75bc75794f0ae54654518371bfa7410df7e0dc5e85d2282d98',
}
BEFORE = '''        ChatTarget { id: &model.public_id, provider: &provider.id,
            api_id: &model.api_id, npm: &model.npm, slot,
            url: Cow::Owned(format!("{}/chat/completions", model.url)), name: &provider.name }'''
AFTER = '''        let url = runtime.request_url(&state.wire, provider, model, slot)?;
        ChatTarget { id: &model.public_id, provider: &provider.id,
            api_id: &model.api_id, npm: &model.npm, slot,
            url: Cow::Owned(url), name: &provider.name }'''


def sha(data):
    return hashlib.sha256(data).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('out', type=Path)
    args = parser.parse_args()
    source, out = args.source.resolve(strict=True), args.out.resolve()
    if out.exists() or out.is_relative_to(source):
        raise ValueError('the overlay needs a new, separate source directory')
    for name, wanted in EXTERNAL_INCLUDES.items():
        if sha((REPO / name).read_bytes()) != wanted:
            raise ValueError(name + ' differs from the recorded inherited include input')
    manifest = (source / 'account-key-unicode-sources.json').read_bytes()
    if sha(manifest) != MANIFEST_SHA:
        raise ValueError('the measured B77 source manifest changed')
    expected = json.loads(manifest)['generated']
    inputs = {}
    for name, wanted in expected.items():
        body = (source / name).read_bytes()
        if sha(body) != wanted:
            raise ValueError(name + ' differs from the measured B77 source')
        inputs[name] = body
    original = inputs['main.rs'].decode()
    if original.count(BEFORE) != 1:
        raise ValueError('the measured Chat route differs from the audited B77 call site')
    inputs['main.rs'] = original.replace(BEFORE, AFTER).encode()
    inputs['providers.rs'] = (HERE / 'providers.rs').read_bytes()
    renew = subprocess.check_output(['git', 'show', UPSTREAM + ':internal/plugin/testdata/renew/index.js'], cwd=REPO)
    if sha(renew) != RENEW_SHA or len(renew) != 2178:
        raise ValueError('the actual second upstream module changed')
    inputs['b6-renew.js'] = renew
    out.mkdir()
    for name, body in inputs.items():
        (out / name).write_bytes(body)
    report = {'baselineBinarySha256': BASE_BINARY, 'baselineSourceManifestSha256': MANIFEST_SHA,
              'upstreamCommit': UPSTREAM, 'renewSource': 'internal/plugin/testdata/renew/index.js',
              'overlay': {'providers.rs': sha(inputs['providers.rs']), 'mainCallSite': sha(AFTER.encode())},
              'generated': {name: sha(body) for name, body in inputs.items()}}
    (out / 'multiple-installed-sources.json').write_text(json.dumps(report, indent=2) + '\n')
    print(out / 'multiple-installed-sources.json')


if __name__ == '__main__':
    main()
