#!/usr/bin/env python3
"""Confirm the native allocator accepts the single option in fresh empty Bun VMs."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import tempfile

from prepare import HERE, digest, require


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bun", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    pins = json.loads((HERE / "pins.json").read_bytes())
    require(digest(args.bun) == pins["bun_sha256"], "the actual Bun image changed")
    require(not args.out.exists(), "use a new native option report")
    source = "console.log(JSON.stringify({version:Bun.version,revision:Bun.revision,mimalloc:process.versions.mimalloc}))"
    result = []
    for name, extra in (("control", {}), ("purge-zero", {"MIMALLOC_PURGE_DELAY": "0"})):
        with tempfile.TemporaryDirectory(prefix="bun-allocator-empty-") as temporary:
            env = {"PATH": "/usr/bin:/bin", "HOME": temporary, "TMPDIR": temporary,
                   "DO_NOT_TRACK": "1", "MIMALLOC_VERBOSE": "1", **extra}
            process = subprocess.run([str(args.bun.resolve()), "-e", source], env=env,
                                     capture_output=True, text=True, timeout=10, check=True)
        version = json.loads(process.stdout)
        require(version == {"version": "1.4.2", "revision": "744846f844374847c902b5e7fd59b4342a51ef99",
                            "mimalloc": "6a64e1ba7f5b2130d4efccb67ec87fd0003f0f6a"}, "the linked allocator revision differs")
        options = dict(re.findall(r"^option '([^']+)': (-?\d+)\b", process.stderr, flags=re.MULTILINE))
        require(options.get("purge_delay") == ("100" if name == "control" else "0"), "the native allocator did not accept the option")
        result.append({"name": name, "requested": extra, "stdout": process.stdout, "stderr": process.stderr,
                       "exit_code": process.returncode, "options": options})
    require({k: v for k, v in result[0]["options"].items() if k != "purge_delay"} ==
            {k: v for k, v in result[1]["options"].items() if k != "purge_delay"}, "another allocator option differs")
    args.out.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
