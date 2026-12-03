#!/usr/bin/env python3
"""Compare Magpie account keys over every Unicode scalar in two pinned toolchains."""

import argparse
from hashlib import sha256
from itertools import groupby
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory


SCALARS = 0x110000 - 0x800
SOURCE = Path(__file__).resolve().parents[1] / 'rust-installed-provider/account_id.rs'

GO_SOURCE = r'''package main

import (
    "bufio"
    "fmt"
    "os"
    "runtime"
    "strings"
    "unicode"
    "unicode/utf8"
)

func main() {
    out := bufio.NewWriter(os.Stdout)
    defer out.Flush()
    fmt.Fprintln(out, runtime.Version(), unicode.Version)
    const middle = "\u0085AİΣ\u2002B\u00A0"
    const normalized = "aiσ\u2002b"
    count := 0
    for r := rune(0); r <= utf8.MaxRune; r++ {
        if !utf8.ValidRune(r) {
            continue
        }
        count++
        space, lower := unicode.IsSpace(r), unicode.ToLower(r)
        key := strings.ToLower(strings.TrimSpace(string(r)))
        if space && key != "" || !space && key != string(lower) {
            panic(fmt.Sprintf("unexpected Go account key for %U", r))
        }
        wrapped := strings.ToLower(strings.TrimSpace(string(r) + middle + string(r)))
        if space && wrapped != normalized || !space && wrapped != string(lower) + "\u0085" + normalized + "\u00A0" + string(lower) {
            panic(fmt.Sprintf("unexpected Go mixed-label account key for %U", r))
        }
        if space || lower != r {
            fmt.Fprintf(out, "%X %X %t\n", r, lower, space)
        }
    }
    fmt.Fprintf(out, "count %d\n", count)
}
'''

RUST_SOURCE = r'''#[cfg(not(audit_go_overrides))]
mod account_id;
#[cfg(audit_go_overrides)]
mod go_overrides;

use std::io::{self, Write};
#[cfg(not(audit_go_overrides))]
use account_id::account_key as normalize;
#[cfg(audit_go_overrides)]
use go_overrides::key as normalize;

const MIDDLE: &str = "\u{0085}AİΣ\u{2002}B\u{00A0}";
const NORMALIZED: &str = "aiσ\u{2002}b";

fn main() -> io::Result<()> {
    let mut out = io::BufWriter::new(io::stdout().lock());
    let (major, minor, fix) = std::char::UNICODE_VERSION;
    writeln!(out, "{major}.{minor}.{fix}")?;
    let mut count = 0;
    for cp in 0..=char::MAX as u32 {
        let Some(ch) = char::from_u32(cp) else { continue; };
        count += 1;
        let mut encoded = [0; 4];
        let label = ch.encode_utf8(&mut encoded);
        #[cfg(not(audit_go_overrides))]
        let (space, lower) = (ch.is_whitespace(), ch.to_lowercase().next().unwrap());
        #[cfg(audit_go_overrides)]
        let (space, lower) = (go_overrides::is_space(ch), go_overrides::lower(ch));
        let key = normalize(label);
        let mixed = normalize(&format!("{ch}{MIDDLE}{ch}"));
        if space {
            assert!(key.is_empty(), "unexpected trimmed key for {ch:?}");
            assert_eq!(mixed, NORMALIZED, "unexpected trimmed mixed-label key for {ch:?}");
        } else {
            assert!(key.chars().eq([lower]), "unexpected lowercase key for {ch:?}");
            assert_eq!(mixed, format!("{lower}\u{0085}{NORMALIZED}\u{00A0}{lower}"),
                       "unexpected mixed-label key for {ch:?}");
        }
        if space || lower != ch {
            writeln!(out, "{cp:X} {:X} {space}", lower as u32)?;
        }
    }
    writeln!(out, "count {count}")
}
'''


def run(*args, env=None):
    return subprocess.check_output(args, text=True, encoding='utf-8', env=env).strip()


def read_table(output):
    version, *rows, count = output.splitlines()
    if count != f'count {SCALARS}':
        raise ValueError('the native probe did not visit every Unicode scalar')
    lower, spaces = {}, set()
    for row in rows:
        raw, folded, space = row.split()
        cp, value = int(raw, 16), int(folded, 16)
        if cp != value:
            lower[cp] = value
        if space == 'true':
            spaces.add(cp)
        elif space != 'false':
            raise ValueError('unexpected space marker from the native probe')
    return version, lower, spaces


def runs(scalars):
    for _, group in groupby(enumerate(sorted(scalars)), key=lambda item: item[1] - item[0]):
        sequence = [cp for _, cp in group]
        yield sequence[0], sequence[-1]


def u(cp):
    return f'U+{cp:04X}'


def rune(cp):
    return rf"'\u{{{cp:X}}}'"


def pattern(first, last):
    return rune(first) if first == last else f'{rune(first)}..={rune(last)}'


def generate_overrides(go_version, go_unicode, rust_unicode, go_lower, go_spaces, rust_spaces, differing):
    major, minor, fix = map(int, rust_unicode.split('.'))
    lines = [
        f'// Generated from {go_version} Unicode {go_unicode} against Rust Unicode {rust_unicode}.',
        'const _: () = {',
        '    let (major, minor, fix) = std::char::UNICODE_VERSION;',
        f'    assert!(major == {major} && minor == {minor} && fix == {fix}, "regenerate Go Unicode overrides");',
        '};', '', 'pub fn lower(c: char) -> char {', '    match c {',
    ]
    identity = [cp for cp in differing if cp not in go_lower]
    for first, last in runs(identity):
        lines.append(f'        {pattern(first, last)} => c,')
    for cp in differing:
        if cp in go_lower:
            lines.append(f'        {rune(cp)} => {rune(go_lower[cp])},')
    lines.extend(['        _ => c.to_lowercase().next().unwrap(),', '    }', '}', '',
                  'pub fn is_space(c: char) -> bool {'])
    if go_spaces == rust_spaces:
        lines.append('    c.is_whitespace()')
    else:
        lines.append('    match c {')
        for values, answer in ((go_spaces - rust_spaces, 'true'), (rust_spaces - go_spaces, 'false')):
            for first, last in runs(values):
                lines.append(f'        {pattern(first, last)} => {answer},')
        lines.extend(['        _ => c.is_whitespace(),', '    }'])
    lines.extend(['}', '', 'pub fn key(user: &str) -> String {',
                  '    user.trim_matches(is_space).chars().map(lower).collect()', '}', ''])
    return '\n'.join(lines)


def examples(go_lower, rust_lower):
    def normalized(cp, table):
        key = chr(table.get(cp, cp))
        raw = ('magpie login\nfakeco\n' + key).encode('utf-8')
        return {'accountKey': u(ord(key)), 'fallbackLoginId': sha256(raw).hexdigest()[:16]}

    return [{'input': u(cp), 'go': normalized(cp, go_lower), 'rust': normalized(cp, rust_lower)}
            for cp in (0x1C89, 0x1C8A)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--go', default='go')
    parser.add_argument('--go-version', default='go1.26.8')
    parser.add_argument('--rustc', default='rustc')
    parser.add_argument('--rust-version', default='1.100.1')
    parser.add_argument('--source', type=Path, default=SOURCE)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--overrides', type=Path, help='write the verified experiment-only Rust correction')
    args = parser.parse_args()
    go_env = {**os.environ, 'GOTOOLCHAIN': 'local'}
    go_banner = run(args.go, 'version', env=go_env)
    rust_banner = run(args.rustc, '--version')
    if go_banner.split()[2] != args.go_version or rust_banner.split()[1] != args.rust_version:
        raise ValueError(f'unexpected toolchain versions ({go_banner}; {rust_banner})')
    expected_source = args.source.read_bytes()
    suffix = '.exe' if os.name == 'nt' else ''
    with TemporaryDirectory(prefix='lite-account-key-audit-') as tmp:
        work = Path(tmp)
        go_source, rust_source = work / 'table.go', work / 'table.rs'
        go_source.write_text(GO_SOURCE, encoding='utf-8')
        rust_source.write_text(RUST_SOURCE, encoding='utf-8')
        (work / 'account_id.rs').write_bytes(expected_source)
        go_binary, rust_binary = work / ('go-table' + suffix), work / ('rust-table' + suffix)
        run(args.go, 'build', '-buildvcs=false', '-o', go_binary, go_source, env=go_env)
        rust_flags = ('--edition=2024', '-O', '-A', 'dead_code')
        run(args.rustc, *rust_flags, rust_source, '-o', rust_binary)
        versions, go_lower, go_spaces = read_table(run(go_binary))
        go_version, go_unicode = versions.split()
        if go_version != args.go_version:
            raise ValueError('the Go probe came from a different compiler')
        rust_unicode, rust_lower, rust_spaces = read_table(run(rust_binary))
        differing = [cp for cp in sorted(go_lower.keys() | rust_lower.keys())
                     if go_lower.get(cp, cp) != rust_lower.get(cp, cp)]
        override = generate_overrides(go_version, go_unicode, rust_unicode, go_lower, go_spaces, rust_spaces, differing)
        (work / 'go_overrides.rs').write_text(override, encoding='utf-8')
        patched = work / ('rust-go-table' + suffix)
        run(args.rustc, *rust_flags, '--cfg', 'audit_go_overrides', rust_source, '-o', patched)
        _, patched_lower, patched_spaces = read_table(run(patched))
        if patched_lower != go_lower or patched_spaces != go_spaces:
            raise ValueError('the generated override did not match Go on every Unicode scalar')

    identity = [cp for cp in differing if cp not in go_lower]
    report = {
        'goToolchain': go_banner, 'goUnicode': go_unicode,
        'rustToolchain': rust_banner, 'rustUnicode': rust_unicode,
        'accountIdSourceSha256': sha256(expected_source).hexdigest(),
        'scalarsCompared': SCALARS,
        'mixedLabelWithScalarAtBothEdges': True,
        'whitespace': {'go': len(go_spaces), 'rust': len(rust_spaces),
                       'goOnly': [u(cp) for cp in sorted(go_spaces - rust_spaces)],
                       'rustOnly': [u(cp) for cp in sorted(rust_spaces - go_spaces)]},
        'lowercase': {'go': len(go_lower), 'rust': len(rust_lower), 'mismatchCount': len(differing),
                      'goIdentityOverrideCount': len(identity),
                      'goIdentityRanges': [[u(first), u(last)] for first, last in runs(identity)],
                      'differences': [{'input': u(cp), 'go': u(go_lower.get(cp, cp)), 'rust': u(rust_lower.get(cp, cp))}
                                      for cp in differing]},
        'fallbackLoginIdExamples': examples(go_lower, rust_lower),
        'generatedOverrideMatchesGo': True,
        'generatedOverrideSha256': sha256(override.encode()).hexdigest(),
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8', newline='\n')
    if args.overrides is not None:
        args.overrides.parent.mkdir(parents=True, exist_ok=True)
        args.overrides.write_text(override, encoding='utf-8', newline='\n')
    print(f'{go_unicode=} {rust_unicode=} {len(differing)} lowercase and {len(go_spaces ^ rust_spaces)} whitespace differences')
    print(f'Generated override matches Go for all {SCALARS} Unicode scalars')


if __name__ == '__main__':
    main()
