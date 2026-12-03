#!/usr/bin/env python3
"""Generate the stock, listener-only and Handler-only Go overlay maps."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess


INPUTS = {
    "main.go": "9cee3a560fdfe3d50fdcd2b7c90366e57e09c5fcc8a484e79a878f44c7ac2580",
    "internal/gateway/gateway.go": "e54de56620251530668c9e14a6e269f6db258a9ad60e1a2682a8cd60a582066e",
    "internal/gateway/oneport.go": "1d1853acb137e126bc9df93b4a4757f64cb4d647298b90a5f6b879a89f2820d3",
    "internal/cli/main.go": "1dfa7338089a12ca09a66bc4eba2b1aeaafcc357e66bd27941db9b4cbf6b700c",
    "internal/cli/providers_cli.go": "28e6e364dd108fd69348b8bd9de1bf120f2bfb823eb1887865ae572fc52d8d37",
    "internal/cli/web_cli.go": "09dc07c08d9d5a9d1e5bc805c5a883a3843fa9d5c14bc76631b7c4ac91d54ed1",
    "plugins/all/all.go": "8a0e587f631fb419a5c34ca6c4ad8b03b1e2fb58c9752271d1a4afa992af7b62",
    "Makefile.lite": "2aee2b7a370aea1e046ede020f6033920c6f794fe26769c09f4133d5cb6622d1",
    "lite-upstream.json": "ee02a6a4399803603d77c0041e31157fa35b0bd62a9010a629d28054122a4160",
    "internal/plugin/testdata/fake/index.js": "24380e0acd7e564a8ee1dedd324a17c516535244ea73e70cca3dd407c0845152",
    "build/lite/benchmark.py": "2a53024b2bfd732b7ebcc64d08732a129ac4c85072f0b32480e83d5f2d6a07be",
    "build/lite/benchmark_provider.mjs": "ebf3c8f92d5a0f75bc75794f0ae54654518371bfa7410df7e0dc5e85d2282d98",
    "build/lite/sandbox.py": "4d90802c1eb2b9e854e978cdab70716a4bef257b53fbbe501f6d4925fa68cf82",
}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def base_map(repo, supplied):
    replacements, evidence = {}, {}
    if supplied is None:
        return replacements, evidence
    overlay = json.loads(supplied.read_text(encoding="utf-8"))
    if set(overlay) != {"Replace"} or not isinstance(overlay["Replace"], dict):
        raise ValueError("expected the Go overlay's Replace map")
    for source, target in overlay["Replace"].items():
        src = (repo / source).resolve()
        if not src.is_relative_to(repo / "internal/plugin"):
            raise ValueError(f"body overlay path is outside this checkout's plugin host: {source}")
        if not target:
            raise ValueError("expected an actual body-transport replacement file")
        body = (repo / target).resolve(strict=True)
        if src in replacements:
            raise ValueError(f"duplicate overlay key: {source}")
        replacements[src] = body
        evidence[str(src.relative_to(repo))] = {
            "before": digest(src) if src.is_file() else None,
            "after": digest(body),
        }
    return replacements, evidence


def generate(repo, out, supplied):
    if out.is_relative_to(repo):
        raise ValueError("write probe files outside the source checkout")
    for path, sha in INPUTS.items():
        if digest(repo / path) != sha:
            raise ValueError(f"review the probe source bound to changed {path}")
    base_replacements, combined_evidence = base_map(repo, supplied)
    template = Path(__file__).with_name("main-probe.go.txt").read_bytes()
    anchor = b"const keepListenerLifecycle = false\n"
    if template.count(anchor) != 1:
        raise ValueError("expected one gateway lifecycle selector")
    out.mkdir(parents=True, exist_ok=False)
    evidence = {"source_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip(),
                "input_sha256": INPUTS, "base_overlay_sha256": digest(supplied) if supplied else None,
                "base_replacements": combined_evidence, "entrypoints": {}}
    for variant, contents in (
        ("stock", None),
        ("listener", template.replace(anchor, b"const keepListenerLifecycle = true\n")),
        ("handler", template),
    ):
        mappings = dict(base_replacements)
        if contents is not None:
            entry = out / f"main-{variant}.go"
            entry.write_bytes(contents)
            evidence["entrypoints"][variant] = digest(entry)
            mappings[repo / "main.go"] = entry
        write_json(out / f"{variant}.json", {"Replace": {str(k): str(v) for k, v in mappings.items()}})
    write_json(out / "source-hashes.json", evidence)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--body-overlay", type=Path)
    args = parser.parse_args()
    generate(args.repo.resolve(strict=True), args.out.resolve(),
             args.body_overlay.resolve(strict=True) if args.body_overlay else None)


if __name__ == "__main__":
    main()
