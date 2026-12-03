#!/usr/bin/env python3
"""Keep both alternating arms on the measured persisted native-roster path."""
import argparse
from pathlib import Path
from prepare import replace_once, require_bytes

RUNNER_SHA = "f20359cd2d532b462a52775b787be11ec8ec1af906ade70c00a23da6778f76d4"


def pair(source):
    flag = '    parser.add_argument("--bun-exe", type=Path,'
    source = replace_once(source, flag, '    parser.add_argument("--bun-candidate", type=Path, required=True)\n' + flag)
    source = replace_once(source, 'choices=("control", "indexed", "persisted"),',
                          'choices=("persisted", "views"),')
    source = replace_once(source, 'modes = args.mode or ["control"]',
                          'modes = args.mode or ["persisted", "views"]')
    source = replace_once(source, '    if ("persisted" in modes) != bool(args.account_seed_go):\n'
                          '        parser.error("--mode persisted and --account-seed-go must be used together")',
                          '    if not args.account_seed_go:\n'
                          '        parser.error("--account-seed-go is required for both variants")')
    condition = 'if mode == "persisted":'
    if source.count(condition) != 2:
        raise ValueError("expected two persistence branches")
    source = source.replace(condition, 'if mode in {"persisted", "views"}:')
    source = replace_once(source, '            "Bun_host": args.socket_host, "catalog": args.catalog,',
                          '''            "Bun_host": args.socket_host, "catalog": args.catalog,
            "candidate_launcher": args.bun_candidate,
            "control_catalog_host": args.bun.with_name("host.js"),
            "candidate_catalog_host": args.bun_candidate.with_name("host.js"),''')
    return replace_once(source, '                row = run_one(args, mode, out, logins)',
                        '''                trial_args = argparse.Namespace(**vars(args))
                if mode == "views":
                    trial_args.bun = args.bun_candidate
                row = run_one(trial_args, mode, out, logins)''')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("original", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    source = require_bytes(args.original, RUNNER_SHA).decode()
    args.out.mkdir(parents=True)
    (args.out / "ui").symlink_to((args.original.resolve().parent / "ui").resolve(strict=True), target_is_directory=True)
    runner = pair(source)
    (args.out / "run.py").write_text(runner)


if __name__ == "__main__":
    main()
