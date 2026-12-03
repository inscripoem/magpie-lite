#!/usr/bin/env python3
"""Differentially check the exact b6 LoginID and measured Rust public_id functions."""

import argparse
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from apply import ACCOUNT_ID, CORRECTION, PINS, REPO, corrected_account_id, digest

B6 = 'b6c843dbad7029f16d0d74a994b7c490b2299e10'
CASES = {
    'new_letter_fallback': ('\u00a0\u1c89\u2003', ()),
    'new_letter_legacy_collision': ('\u00a0\u1c89\u2003', (
        ('plugin:fakeco', '\u1c89', 'prefixed-capital'),
        ('fakeco', '\u0085\u1c8a\u3000', 'legacy-small'),
    )),
    'real_legacy_match': ('\u3000\u1c8a\u0085', (
        ('fakeco', '\u0085\u1c8a\u3000', 'legacy-small'),
    )),
    'unicode_trim_and_simple_case': ('\u1680İΣ\u2002B\u00a0', (
        ('fakeco', '\u0085iσ\u2002b\u3000', 'Legacy-ID With Spaces '),
    )),
    'interior_space_preserved': ('\u1680A\u2002B\u205f', (
        ('fakeco', 'A B', 'different-interior-space'),
    )),
    'first_legacy_match_has_empty_id': ('\u0085API key\u00a0', (
        ('plugin:fakeco', 'API key', 'e58a31b92ca450fa'),
        ('fakeco', '\u2002api key\u3000', ''),
        ('fakeco', 'API Key', 'later-row'),
    )),
    'plugin_namespace_uses_public_fallback': ('\u00a0API key (2)\v', (
        ('plugin:fakeco', 'API key (2)', 'b6d8a24c257ba890'),
    )),
    'provider_agent_is_case_sensitive': ('API key', (
        ('FakeCo', 'API key', 'other-agent'),
    )),
}

GO_PREFIX = '''package main

import (
    "crypto/sha256"
    "encoding/hex"
    "fmt"
    "strings"
)

type savedLogin struct { Agent, User, ID string }
var rows []savedLogin
func readLogins() []savedLogin { return rows }
'''

RUST_PREFIX = '''mod account_id;
use std::ffi::CStr;
use std::io;

type Row<'a> = [&'a str; 3];
#[derive(Clone, Copy)]
enum Value<'a> { Rows(&'a [Row<'a>]), Entry(&'a Row<'a>) }
impl<'a> Value<'a> {
    fn len(self) -> Option<usize> {
        match self { Self::Rows(rows) => Some(rows.len()), _ => None }
    }
    fn at(self, i: usize) -> Option<Self> {
        match self { Self::Rows(rows) => rows.get(i).map(Self::Entry), _ => None }
    }
    fn text(self, key: &CStr) -> Option<&'a str> {
        let Self::Entry(row) = self else { return None; };
        match key.to_bytes() {
            b"agent" => Some(row[0]),
            b"user" => Some(row[1]),
            b"id" => Some(row[2]),
            _ => None,
        }
    }
}

fn invalid(reason: &str) -> io::Error { io::Error::new(io::ErrorKind::InvalidData, reason.to_owned()) }
'''


def source_function(source, declaration):
    start = source.index(declaration)
    end = source.index('\n', start)
    if not source[start:end].endswith('}'):
        end = source.index('\n}', start) + len('\n}')
    return source[start:end] + '\n'


def original_file(name):
    return subprocess.check_output(['git', '-C', str(REPO), 'show', f'{B6}:internal/provider/{name}'],
                                   encoding='utf-8')


def string_literal(text):
    return json.dumps(text, ensure_ascii=False)


def rust_literal(text):
    escapes = {'\\': r'\\', '"': r'\"', '\n': r'\n', '\r': r'\r', '\t': r'\t'}
    escaped = [escapes.get(ch, rf'\u{{{ord(ch):X}}}' if ord(ch) < 0x20 else ch) for ch in text]
    return '"' + ''.join(escaped) + '"'


def go_driver():
    source = original_file('logins.go')
    functions = [source_function(source, name) for name in ('func loginID(', 'func LoginID(')]
    functions.append(source_function(original_file('proxy.go'), 'func accountKey('))
    calls = []
    for case, (user, rows) in CASES.items():
        value = ', '.join('{' + ', '.join(map(string_literal, row)) + '}' for row in rows)
        calls.append(f'    rows = []savedLogin{{{value}}}')
        calls.append(f'    fmt.Printf("%s\\t%s\\n", {string_literal(case)}, LoginID("fakeco", {string_literal(user)}))')
    return GO_PREFIX + '\n'.join(functions) + 'func main() {\n' + '\n'.join(calls) + '\n}\n'


def rust_driver(pins):
    lookup = source_function(pins.decode('utf-8'), 'fn public_id(')
    calls = []
    for case, (user, rows) in CASES.items():
        value = ', '.join('[' + ', '.join(map(rust_literal, row)) + ']' for row in rows)
        calls.append(f'    let rows = [{value}];')
        calls.append(f'    println!("{{}}\\t{{}}", {rust_literal(case)}, public_id(Value::Rows(&rows), "fakeco", {rust_literal(user)})?);')
    return RUST_PREFIX + lookup + 'fn main() -> io::Result<()> {\n' + '\n'.join(calls) + '\n    Ok(())\n}\n'


def results(executable):
    text = subprocess.check_output([executable], encoding='utf-8')
    values = dict(line.split('\t', 1) for line in text.split('\n') if line)
    if values.keys() != CASES.keys():
        raise ValueError('the lookup probe did not produce every result')
    return values


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('base', type=Path)
    parser.add_argument('candidate', type=Path)
    parser.add_argument('--go', default='go')
    parser.add_argument('--rustc', default='rustc')
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    go_env = {**os.environ, 'GOTOOLCHAIN': 'local'}
    go_version = subprocess.check_output([args.go, 'version'], text=True, env=go_env).strip()
    rust_version = subprocess.check_output([args.rustc, '--version'], text=True).strip()
    if go_version.split()[2] != 'go1.26.8' or rust_version.split()[1] != '1.100.1':
        raise ValueError('this lookup proof uses Go 1.26.8 and Rust 1.100.1')
    pins = (args.base / 'pins.rs').read_bytes()
    account = (args.base / 'account_id.rs').read_bytes()
    if digest(pins) != PINS or digest(account) != ACCOUNT_ID or (args.candidate / 'pins.rs').read_bytes() != pins:
        raise ValueError('the exact measured pins and account ID files are required')
    patch = (args.candidate / 'account_id.rs').read_bytes()
    correction = (args.candidate / 'go_unicode.rs').read_bytes()
    if patch != corrected_account_id(account) or digest(correction) != CORRECTION:
        raise ValueError('the Unicode candidate source does not match the overlay')

    suffix = '.exe' if os.name == 'nt' else ''
    with TemporaryDirectory(prefix='lite-login-id-lookup-') as temp:
        work = Path(temp)
        go_source, go_binary = work / 'main.go', work / ('go-login-id' + suffix)
        go_source.write_text(go_driver(), encoding='utf-8')
        subprocess.run([args.go, 'build', '-buildvcs=false', '-o', go_binary, go_source], env=go_env, check=True)
        expected = results(go_binary)
        observed = {}
        for label, source in (('measured', account), ('corrected', patch)):
            rust_source = work / 'main.rs'
            binary = work / (label + suffix)
            rust_source.write_text(rust_driver(pins), encoding='utf-8')
            (work / 'account_id.rs').write_bytes(source)
            (work / 'go_unicode.rs').write_bytes(correction)
            subprocess.run([args.rustc, '--edition=2024', '-A', 'dead_code', rust_source, '-o', binary], check=True)
            observed[label] = results(binary)

    old_differences = {case for case in CASES if expected[case] != observed['measured'][case]}
    if old_differences != {'new_letter_fallback', 'new_letter_legacy_collision'} or observed['corrected'] != expected:
        raise ValueError(f'lookup regression did not show the expected red/green cases ({old_differences})')
    report = {
        'b6': B6, 'go': go_version, 'rust': rust_version, 'pinsSha256': PINS,
        'scope': 'exact ID functions with synthetic in-memory rows and mock file decoding',
        'cases': {case: {'go': expected[case], 'measuredRust': observed['measured'][case],
                         'correctedRust': observed['corrected'][case]} for case in CASES},
        'passed': True,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8', newline='\n')
    print(f'{len(CASES)} lookup cases matched b6 after the correction, including {len(old_differences)} reproduced mismatches')


if __name__ == '__main__':
    main()
