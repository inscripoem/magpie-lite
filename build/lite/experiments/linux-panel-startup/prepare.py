#!/usr/bin/env python3
"""Generate a checked Go overlay for the Linux panel startup experiment."""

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

TRAY_INPUTS = {
    "app.go": "d33aa592d52a26f3726e43ebf4307f3d728e538e9b09b0f94a1651a21d164b63",
    "lightweight.go": "37293c70193a07973e7a33fc743caf8f85c1e06d37e54d8cb5f01120b3c08a80",
    "lightweight_rule.go": "e351e760f2026a5feade57ee3b60db2d993c35004057e8b63b98826096495226",
    "lightweight_rule_test.go": "64d6e1dc1e68d87af4a4939ab3a6b4784d2cf2218646dee386394a056e52a377",
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--tray-first", action="store_true", help="defer both Linux tray windows")
    args = parser.parse_args()
    root, output = args.root.resolve(), args.output.resolve()
    overlay_root = output / "source"
    gui = overlay_root / "internal/gui"
    gui.mkdir(parents=True)
    inputs = TRAY_INPUTS if args.tray_first else INPUTS
    patch_name = "linux-panel-tray-first.patch" if args.tray_first else "linux-panel-main-first.patch"
    for name, expected in inputs.items():
        source = root / "internal/gui" / name
        data = source.read_bytes()
        if hashlib.sha256(data).hexdigest() != expected:
            raise ValueError(f"review {patch_name} against the changed source {source}")
        (gui / name).write_bytes(data)
    patch = Path(__file__).resolve().parents[1] / patch_name
    subprocess.run([
        "patch", "--batch", "--forward", "--fuzz=0", "-p1", "-i", str(patch),
    ], cwd=overlay_root, check=True)
    replacements, hashes = {}, {}
    for name, expected in inputs.items():
        target = gui / name
        after = hashlib.sha256(target.read_bytes()).hexdigest()
        hashes[name] = {"before": expected, "after": after}
        if after != expected:
            replacements[str(root / "internal/gui" / name)] = str(target)
    (output / "overlay.json").write_text(json.dumps({"Replace": replacements}, indent=2) + "\n", encoding="utf-8")
    if args.tray_first:
        (output / "source-hashes.json").write_text(json.dumps(hashes, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
