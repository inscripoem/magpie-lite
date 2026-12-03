#!/usr/bin/env python3
"""Generate a checked Go overlay for the main-first Linux panel experiment."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess


INPUTS = {
    "app.go": "df9fe19dba904d069093a05dd8c1b12c124eaa387427736f38aee180ea2b4456",
    "lightweight.go": "02c528e9ec896b14bd863e1cd43fd2d02ff54d9bd61ea07b4866afcaec285f8b",
    "lightweight_rule.go": "869f36194c28ef37e1cccd959948fe2ed44cd421882f7c13587cab1f949d49fb",
    "lightweight_rule_test.go": "7e14399e4d9e64b776195fdecfe1fc6457d82236ad0c92a53f25d97fc4ee688e",
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    root, output = args.root.resolve(), args.output.resolve()
    overlay_root = output / "source"
    gui = overlay_root / "internal/gui"
    gui.mkdir(parents=True)
    replacements = {}
    for name, expected in INPUTS.items():
        source = root / "internal/gui" / name
        data = source.read_bytes()
        if hashlib.sha256(data).hexdigest() != expected:
            raise ValueError(f"review linux-panel-main-first.patch against the changed source {source}")
        target = gui / name
        target.write_bytes(data)
        replacements[str(source)] = str(target)
    patch = Path(__file__).resolve().parents[1] / "linux-panel-main-first.patch"
    subprocess.run([
        "patch", "--batch", "--forward", "--fuzz=0", "-p1", "-i", str(patch),
    ], cwd=overlay_root, check=True)
    (output / "overlay.json").write_text(json.dumps({"Replace": replacements}, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
