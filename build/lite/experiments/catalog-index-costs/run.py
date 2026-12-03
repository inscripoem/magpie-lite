#!/usr/bin/env python3
"""Account for pinned catalog assets and serial, new-process preparation costs."""
import argparse
from collections import defaultdict
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import shutil
import statistics
import struct
import subprocess
import tempfile
import time

HERE = Path(__file__).resolve().parent


def digest(payload):
    return hashlib.sha256(payload).hexdigest()


def checked(path, expected):
    body = path.read_bytes()
    if digest(body) != expected:
        raise ValueError(f'source digest differs: {path}')
    return body


def compressed(payload):
    target = io.BytesIO()
    with gzip.GzipFile(filename='', mode='wb', compresslevel=9, fileobj=target, mtime=0) as output:
        output.write(payload)
    return target.getvalue()


def save(path, value):
    path.write_text(json.dumps(value, indent=2) + '\n', encoding='utf-8')


def child(binary, action, gzip_path, output, *, prefix=None, raw=None):
    command = [str(binary), '--case', action, '--gzip', str(gzip_path), '--dir', str(output)]
    if prefix is not None:
        command += ['--prefix-gzip', str(prefix)]
    if raw is not None:
        command += ['--raw-source', str(raw)]
    began = time.perf_counter_ns()
    result = subprocess.run(command, capture_output=True, text=True, check=True,
                            env=dict(os.environ, GOMAXPROCS='4'))
    elapsed = (time.perf_counter_ns() - began) / 1e6
    value = json.loads(result.stdout)
    if value['process_peak_rss_before_verification_bytes'] <= 0:
        raise ValueError('the native process returned an empty RSS high-water counter')
    value['whole_probe_process_wall_ms'] = elapsed
    value['whole_probe_wall_includes_validation'] = True
    return value


def verify_snapshot(path, raw):
    data = path.read_bytes()
    if data[:8] != b'MPCAT1\0\0':
        raise ValueError('derived snapshot header differs')
    length = struct.unpack('>I', data[8:12])[0]
    body = data[44:44 + length]
    if digest(body) != data[12:44].hex() or data[44 + length:] != raw:
        raise ValueError('derived snapshot lost original raw bytes')
    metadata = json.loads(body)
    if metadata['size'] != len(raw) or metadata['sha256'] != digest(raw):
        raise ValueError('manifest does not bind its raw payload')
    native = json.loads(raw)
    for member in metadata['members']:
        value = raw[member['start']:member['end']]
        if json.loads(value) != native[member['key']]:
            raise ValueError('a provider field changed in the derived snapshot')
    return data[:44 + length], metadata


def compressed_members(raw, metadata, output):
    archive = bytearray()
    entries = []
    reconstructed = {}
    for member in metadata['members']:
        original = raw[member['start']:member['end']]
        packed = compressed(original)
        start = len(archive)
        archive.extend(packed)
        entries.append({'key': member['key'], 'start': start, 'end': len(archive),
                        'raw_bytes': len(original), 'sha256': digest(original)})
        restored = gzip.decompress(packed)
        if restored != original:
            raise ValueError('compressed provider changed its original value bytes')
        reconstructed[member['key']] = json.loads(restored)
    if reconstructed != json.loads(raw):
        raise ValueError('compressed providers changed fields or key order semantics')
    index = json.dumps({'format': 1, 'source_sha256': digest(raw), 'entries': entries},
                       separators=(',', ':'), ensure_ascii=False).encode()
    (output/'provider-members.gzbin').write_bytes(archive)
    (output/'provider-members-index.json.gz').write_bytes(compressed(index))
    return {'provider_count': len(entries), 'compressed_members_bytes': len(archive),
            'index_json_bytes': len(index), 'index_gzip_bytes': len(compressed(index)),
            'total_derived_bytes': len(archive) + len(compressed(index)),
            'all_raw_provider_values_byte_equal': True, 'all_provider_fields_equal': True,
            'runtime_reader_implemented': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', type=Path, required=True)
    parser.add_argument('--go', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--trials', type=int, default=5)
    args = parser.parse_args()
    repo, go, out = args.repo.resolve(strict=True), args.go.resolve(strict=True), args.out.resolve()
    if platform.system() != 'Linux' or not 1 <= args.trials <= 10:
        parser.error('this serial allocation/RSS probe supports Linux and one through ten trials')
    lock = json.loads((HERE/'source-lock.json').read_bytes())
    writer = repo/'build/lite/experiments/go-bun-catalog-index/writer'
    writer_files = {name: checked(writer/name, sha) for name, sha in lock['writer'].items()}
    for name, sha in lock['sources'].items():
        checked(repo/name, sha)
    source_gzip = repo/'internal/catalog/bundled/api.json.gz'
    zipped = checked(source_gzip, lock['bundled_gzip_sha256'])
    raw = gzip.decompress(zipped)
    if digest(raw) != lock['catalog_sha256']:
        raise ValueError('bundled catalog raw bytes differ')
    go_version = subprocess.check_output([str(go), 'version'], text=True).strip()
    if go_version != 'go version go1.26.8 linux/amd64':
        raise ValueError(f'expected the pinned Go toolchain, received {go_version}')
    out.mkdir(parents=True)
    result = {'complete': False, 'scope': 'isolated new Go processes, cached source files, no gateway or plugin host',
              'platform': platform.platform(), 'go_version': go_version, 'gomaxprocs': 4,
              'source_lock': lock, 'trials': []}
    try:
        with tempfile.TemporaryDirectory(prefix='magpie-catalog-cost-', dir=out) as temporary:
            workspace = Path(temporary)
            module = workspace/'module'
            (module/'writer').mkdir(parents=True)
            for name, content in writer_files.items():
                (module/'writer'/name).write_bytes(content)
            (module/'go.mod').write_text('module catalog-cost-driver\n\ngo 1.26.8\n\nrequire catalog-sidecar-probe v0.0.0\nreplace catalog-sidecar-probe => ./writer\n')
            (module/'main.go').write_bytes((HERE/'driver.go.txt').read_bytes())
            binary = workspace/'probe'
            environment = dict(os.environ, GOTOOLCHAIN='local', GOPROXY='off', GOMAXPROCS='2')
            subprocess.run([str(go), 'build', '-trimpath', '-buildvcs=false', '-o', str(binary), '.'],
                           cwd=module, env=environment, check=True)
            result['probe_binary_sha256'] = digest(binary.read_bytes())
            result['probe_source_sha256'] = digest((HERE/'driver.go.txt').read_bytes())
            reference = workspace/'reference'
            result['build_time_generation'] = child(binary, 'make-prefix', source_gzip, reference)
            prefix, metadata = verify_snapshot(reference/'models.index', raw)
            prefix_zip = out/'bundled-index-prefix.gz'
            prefix_zip.write_bytes(compressed(prefix))
            prefix_body = out/'bundled-index-prefix.bin'
            prefix_body.write_bytes(prefix)
            manifest = out/'separate-manifest.json'
            # Recreate the exact separate manifest used by the existing Bun reader.
            manifest_body = (json.dumps({'format': 1, 'sha256': digest(raw), 'size': len(raw),
                                        'entries': [[m['key'], m['start'], m['end']] for m in metadata['members']]},
                                       separators=(',', ':'), ensure_ascii=False) + '\n').encode()
            if digest(manifest_body) != lock['existing_manifest_sha256']:
                raise ValueError('the reconstructed existing manifest differs from measured reader input')
            manifest.write_bytes(manifest_body)
            member_cost = compressed_members(raw, metadata, out)
            result['byte_ledger'] = {
                'bundled_gzip_bytes': len(zipped), 'raw_catalog_bytes': len(raw),
                'existing_separate_manifest_bytes': len(manifest_body),
                'existing_separate_manifest_gzip_bytes': len(compressed(manifest_body)),
                'integrated_prefix_bytes': len(prefix), 'integrated_prefix_gzip_bytes': prefix_zip.stat().st_size,
                'packaged_existing_gzip_plus_prebuilt_prefix_bytes': len(zipped) + prefix_zip.stat().st_size,
                'runtime_raw_plus_immutable_integrated_snapshot_bytes': 2*len(raw) + len(prefix),
                'derived_integrated_snapshot_bytes': len(raw) + len(prefix),
                'whole_integrated_snapshot_gzip_bytes': len(compressed((reference/'models.index').read_bytes())),
                'independently_compressed_providers': member_cost,
            }
            raw_input = workspace/'updated-source.json'
            raw_input.write_bytes(raw + b' ')
            unchanged_input = workspace/'unchanged-source.json'
            unchanged_input.write_bytes(raw)
            for trial in range(1, args.trials + 1):
                cases = ['seed-full', 'seed-prebuilt', 'update-index', 'same-index']
                if trial % 2 == 0:
                    cases.reverse()
                for action in cases:
                    case = workspace/f'{trial:02d}-{action}'
                    if action in ('update-index', 'same-index'):
                        case.mkdir()
                        shutil.copyfile(reference/'models.json', case/'models.json')
                        shutil.copyfile(reference/'models.index', case/'models.index')
                    row = child(binary, action, source_gzip, case, prefix=prefix_zip if action=='seed-prebuilt' else None,
                                raw=raw_input if action=='update-index' else unchanged_input if action=='same-index' else None)
                    expected = raw + b' ' if action=='update-index' else raw
                    verify_snapshot(case/'models.index', expected)
                    row['trial'] = trial
                    result['trials'].append(row)
                    shutil.rmtree(case)
            corrupt = bytearray(prefix_zip.read_bytes())
            corrupt[-4] ^= 1
            bad_prefix = workspace/'bad-prefix.gz'
            bad_prefix.write_bytes(corrupt)
            refused = workspace/'refused'
            response = subprocess.run([str(binary),'--case','seed-prebuilt','--gzip',str(source_gzip),
                                       '--prefix-gzip',str(bad_prefix),'--dir',str(refused)], capture_output=True, text=True)
            if response.returncode == 0 or (refused/'models.json').exists() or (refused/'models.index').exists():
                raise ValueError('corrupt prebuilt metadata was published')
            result['corrupt_prebuilt_publishes_nothing'] = True
        groups = defaultdict(list)
        for row in result['trials']:
            groups[row['case']].append(row)
        metrics = ('elapsed_ms', 'operation_cpu_s', 'operation_allocated_bytes', 'operation_allocations',
                   'process_peak_rss_before_verification_bytes', 'whole_probe_process_wall_ms')
        result['medians'] = {name: {key: statistics.median(row[key] for row in rows) for key in metrics}
                             for name, rows in groups.items()}
        result['complete'] = True
    finally:
        save(out/'result.json', result)
    print(json.dumps({'byte_ledger': result['byte_ledger'], 'medians': result['medians']}, indent=2))


if __name__ == '__main__':
    main()
