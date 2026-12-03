#!/usr/bin/env python3
"""Prepare a Unicode-corrected candidate from the exact measured b6 gateway source."""

import argparse
from hashlib import sha256
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
MANIFEST = REPO / 'docs/benchmarks/2026-12-03-linux/rust-installed-provider/gateway-source-hashes.json'
BASE_BINARY = '9332f2902562391e637b63c0619f01aa5814f7066396d622471fb0b6b0c9a267'
PINS = 'f57cd8f16d722211fc377ef6a9b3abbe52f3c204db75020c6d8783eb6c9604b9'
ACCOUNT_ID = 'c4133be10cbdcba0974e44d4eb62791efa872cc14eb7984e4e340366af7dc63e'
CORRECTION = 'b54c0d1a934bc4d5d1a87c2805abb85cdb631db371a8ba26c862679e0a4ce921'
BEFORE = '''pub fn account_key(user: &str) -> String {
    // Go's unicode.ToLower is a simple rune mapping. The expanded Rust
    // lowercase of U+0130 begins with the same rune Go returns.
    user.trim().chars().map(|c| c.to_lowercase().next().unwrap()).collect()
}'''
AFTER = '''#[path = "go_unicode.rs"]
mod go_unicode;

pub fn account_key(user: &str) -> String {
    go_unicode::key(user)
}'''


def digest(content):
    return sha256(content).hexdigest()


def corrected_account_id(source):
    if digest(source) != ACCOUNT_ID:
        raise ValueError('the measured account_id.rs changed')
    text = source.decode('utf-8')
    if text.count(BEFORE) != 1:
        raise ValueError('the account key function does not match the measured input')
    return text.replace(BEFORE, AFTER).encode('utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('out', type=Path)
    args = parser.parse_args()
    source, output = args.source.resolve(), args.out.resolve()
    if output.is_relative_to(source):
        raise ValueError('the candidate needs a separate output directory')
    manifest = MANIFEST.read_bytes()
    expected = json.loads(manifest)['generated']
    if expected.get('pins.rs') != PINS or expected.get('account_id.rs') != ACCOUNT_ID:
        raise ValueError('the archived baseline does not match this overlay')
    inputs = {}
    for name, wanted in expected.items():
        content = (source / name).read_bytes()
        if digest(content) != wanted:
            raise ValueError(f'{name} does not match the measured source')
        inputs[name] = content
    correction = (HERE / 'go_unicode.rs').read_bytes()
    if digest(correction) != CORRECTION:
        raise ValueError('the generated Unicode correction changed')
    inputs['account_id.rs'] = corrected_account_id(inputs['account_id.rs'])
    inputs['go_unicode.rs'] = correction
    output.mkdir()
    for name, body in inputs.items():
        (output / name).write_bytes(body)
    report = {
        'baselineBinarySha256': BASE_BINARY,
        'baselineSourceManifestSha256': digest(manifest),
        'baselinePinsSha256': PINS,
        'baselineAccountIdSha256': ACCOUNT_ID,
        'generated': {name: digest(body) for name, body in inputs.items()},
    }
    (output / 'account-key-unicode-sources.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8', newline='\n')


if __name__ == '__main__':
    main()
