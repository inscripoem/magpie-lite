#!/usr/bin/env python3
"""Run the frozen original refusal case with a separately pinned new binary.

The original Go/3a09 driver is unchanged. Only its candidate-binary pin is
supplied for this new run; the case, credentials, modules and assertions stay
the same. Then compare all formerly differing public/persisted fields.
"""
import argparse
from contextlib import redirect_stdout
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[4]
FROZEN = HERE.parent / 'expired_failure.py'


def require(ok, why):
    if not ok:
        raise RuntimeError(why)


def replace(value, port):
    if isinstance(value, dict):
        return {key: replace(item, port) for key, item in value.items()}
    if isinstance(value, list):
        return [replace(item, port) for item in value]
    return value.replace(port, '<vendor>') if isinstance(value, str) else value


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--binary-sha256', required=True)
    args, remaining = parser.parse_known_args()
    output = Path(remaining[remaining.index('--out') + 1]).resolve()
    reference = Path(remaining[remaining.index('--reference') + 1]).resolve()
    pins = json.loads((REPO / 'docs/checks/2026-12-03/rust-loader-cache-refusal/source-pins.json').read_bytes())
    frozen_sha = hashlib.sha256(FROZEN.read_bytes()).hexdigest()
    require(frozen_sha == pins['tools']['expired_failure.py'], 'the frozen actual red case changed')
    spec = importlib.util.spec_from_file_location('original_refusal_case', FROZEN)
    case = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(case)
    case.CANDIDATE_SHA = args.binary_sha256
    sys.argv = [str(FROZEN), 'current', *remaining]
    captured = io.StringIO()
    try:
        with redirect_stdout(captured):
            case.main()
        result = json.loads((output / 'result.json').read_bytes())
        control = json.loads((reference / 'result.json').read_bytes())
        fields = ['coldModels', 'beforeAccounts', 'afterAccounts', 'afterModels', 'finalLogins']
        for field in fields:
            require(replace(result[field], result['fixture']['vendorOrigin']) ==
                    replace(control[field], control['fixture']['vendorOrigin']), field + ' differs from actual B6 Go')
        require(result['refusal']['response'] == control['refusal']['response'], 'the complete actual Go401 error response differs')
        require(result['renewals'] == control['renewals'] == ['r-gone-two'], 'the unchanged real refresh refusal differs')
        result['differential'] = {'passed': True, 'exactFields': [*fields, 'refusal.response', 'renewals'],
                                  'normalization': 'only loopback vendor origin', 'originalCaseSHA256': frozen_sha}
        result['status'] = 'passed'
        (output / 'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
        print(json.dumps({'status': 'passed', 'result': str(output / 'result.json')}))
    except BaseException as error:
        if (output / 'result.json').exists():
            result = json.loads((output / 'result.json').read_bytes())
            result.update(status='failed', error=str(error))
            (output / 'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
        raise
    finally:
        if output.exists():
            (output / 'original-case-stdout.txt').write_text(captured.getvalue())


if __name__ == '__main__':
    main()
