#!/usr/bin/env python3
"""Independently verify source, actual Linux identities and nonce interval evidence."""
from hashlib import file_digest
import json
from pathlib import Path
from intervals import solve, require

HERE = Path(__file__).resolve().parent
IDENTITY_FIELDS = ("pid", "ppid", "start_ticks", "boot_id", "image_path", "device", "inode")


def digest(path):
    with Path(path).open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def fingerprint(identity):
    return {key:identity[key] for key in IDENTITY_FIELDS}


def verify(directory):
    directory = Path(directory)
    manifest = json.loads((directory / "manifest.json").read_bytes())
    capture = json.loads((directory / "capture.json").read_bytes())
    pins = json.loads((HERE / "pins.json").read_bytes())
    require(capture["complete"] is True and capture["failure"] is None and capture["exit_code"] == 0, "capture did not complete normally")
    require(manifest["maximum_width_ns"] == 2_500_000 and manifest["macos_precision_measured"] is False
            and capture["execution_platform"] == "linux", "experiment scope or uncertainty bound differs")
    require(manifest["bun_sha256"] == pins["bun_sha256"] and digest(directory / "peer.mjs") == manifest["peer_sha256"],
            "fixed Bun/source digest differs")
    for name, expected in manifest["source_sha256"].items():
        require(digest(HERE / name) == expected, "experiment source changed in " + name)
    before, after = capture["python_before"], capture["python_after"]
    require(fingerprint(before) == fingerprint(after) and before["image_sha256"] == after["image_sha256"],
            "actual Python identity changed")
    bun_before, bun_after = capture["bun_before"], capture["bun_after"]
    require(fingerprint(bun_before) == fingerprint(bun_after) and bun_before["ppid"] == before["pid"]
            and bun_before["image_sha256"] == bun_after["image_sha256"] == pins["bun_sha256"], "actual Bun ownership/image changed")
    require(bun_before["image_path"] == manifest["bun_path"] and bun_before["device"] == manifest["bun_device"]
            and bun_before["inode"] == manifest["bun_inode"], "actual Bun is not the supplied fixed executable")
    require(capture["stderr"] == "" and capture["stderr_truncated"] is False, "peer produced unexpected/truncated stderr")
    require(capture["clock_info"]["monotonic"] is True and capture["clock_info"]["adjustable"] is False,
            "Python clock is not the declared monotonic source")
    ready = capture["ready"]
    require(ready == {"type":"ready", "session":capture["session"], "pid":bun_before["pid"], "ppid":before["pid"],
                      "sourceSha256":manifest["peer_sha256"], "bunVersion":pins["bun_version"], "bunRevision":pins["bun_revision"]},
            "ready message did not bind the expected subject/source")
    require(capture["finish_ack"] == {"type":"finished", "session":capture["session"], "pid":bun_before["pid"], "count":6, "valid":True},
            "the final ACK is missing or replayed")
    peer_path = directory / "peer-output" / f"clock-peer-{bun_before['pid']}.json"
    require(peer_path.stat().st_mode & 0o077 == 0, "peer output is not private")
    peer = json.loads(peer_path.read_bytes())
    require(peer["session"] == capture["session"] and peer["pid"] == bun_before["pid"] and peer["ppid"] == before["pid"]
            and peer["sourceSha256"] == manifest["peer_sha256"] and peer["platform"] == pins["platform"]
            and peer["architecture"] == pins["architecture"] and peer["bunVersion"] == pins["bun_version"]
            and peer["bunRevision"] == pins["bun_revision"], "private report subject/source differs")
    for exchange in capture["exchanges"]:
        require(fingerprint(exchange["identity_before"]) == fingerprint(bun_before)
                and fingerprint(exchange["identity_after"]) == fingerprint(bun_before), "Bun identity changed around a ping")
    certificate = solve(capture["exchanges"], peer, maximum_width_ns=manifest["maximum_width_ns"])
    certificate["subject"] = fingerprint(bun_before)
    certificate["python_subject"] = fingerprint(before)
    certificate["source_sha256"] = manifest["peer_sha256"]
    certificate["bun_image_sha256"] = bun_before["image_sha256"]
    certificate["python_image_sha256"] = before["image_sha256"]
    return certificate


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    print(json.dumps(verify(args.directory), indent=2))
