#!/usr/bin/env python3
"""Capture a private six-ping Linux Bun/Python clock experiment, not a workload."""
from hashlib import file_digest
import json
import os
from pathlib import Path
import platform
import select
import secrets
import shutil
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
SOURCE_FILES = ("peer.mjs", "run.py", "intervals.py", "verify.py", "check.py", "pins.json")


def digest(path):
    with Path(path).open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def save(path, data):
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as stream:
        json.dump(data, stream, indent=2)
        stream.write("\n")


def identity(pid, *, hash_image=False):
    base = Path("/proc") / str(pid)
    stat = (base / "stat").read_text().rsplit(")", 1)[1].split()
    image = (base / "exe").resolve(strict=True)
    image_stat = image.stat()
    data = {"pid":pid, "ppid":int(stat[1]), "start_ticks":int(stat[19]),
            "start_ticks_per_second":os.sysconf("SC_CLK_TCK"),
            "boot_id":Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
            "image_path":str(image), "device":image_stat.st_dev, "inode":image_stat.st_ino}
    if hash_image:
        data["image_sha256"] = digest(image)
    return data


def fingerprint(data):
    return {key:data[key] for key in ("pid", "ppid", "start_ticks", "boot_id", "image_path", "device", "inode")}


def receive(process, timeout=3):
    data = b""
    deadline = time.monotonic() + timeout
    while b"\n" not in data:
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not select.select([process.stdout], [], [], remaining)[0]:
            raise ValueError("clock ACK timed out")
        chunk = os.read(process.stdout.fileno(), 1024)
        if not chunk:
            raise ValueError("clock peer closed its private pipe")
        data += chunk
        if len(data) > 1024:
            raise ValueError("clock peer reply exceeded its bound")
    line, extra = data.split(b"\n", 1)
    after = time.monotonic_ns()
    if extra:
        raise ValueError("clock peer sent an unsolicited extra reply")
    return json.loads(line), after


def send(process, value):
    payload = json.dumps(value, separators=(",", ":")).encode() + b"\n"
    if len(payload) > 256:
        raise ValueError("clock request exceeded its bound")
    before = time.monotonic_ns()
    if os.write(process.stdin.fileno(), payload) != len(payload):
        raise ValueError("clock request was not written completely")
    return before


def capture(out, bun, *, fault=None):
    if sys.platform != "linux":
        raise ValueError("this experiment has only native Linux identity validation")
    out, bun = Path(out).resolve(), Path(bun).resolve(strict=True)
    if out.exists():
        raise ValueError("use a new private evidence directory")
    pins = json.loads((HERE / "pins.json").read_bytes())
    bun_stat, bun_hash = bun.stat(), digest(bun)
    if bun_hash != pins["bun_sha256"]:
        raise ValueError("actual Bun image differs from the fixed Linux runtime")
    out.mkdir(parents=True, mode=0o700)
    peer_source = out / "peer.mjs"
    shutil.copyfile(HERE / "peer.mjs", peer_source)
    peer_source.chmod(0o400)
    session = secrets.token_hex(16)
    peer_output = out / "peer-output"
    peer_output.mkdir(mode=0o700)
    (peer_output / ".clock-fixture").write_text(session + "\n")
    manifest = {"format":1, "scope":"standalone Linux clock metadata only; no gateway/plugins/UI/Mach/30-request workload",
                "bun_path":str(bun), "bun_sha256":bun_hash, "bun_device":bun_stat.st_dev, "bun_inode":bun_stat.st_ino,
                "peer_sha256":digest(peer_source), "source_sha256":{name:digest(HERE / name) for name in SOURCE_FILES},
                "maximum_width_ns":2_500_000, "fixed_upstream_source":pins["upstream_source"],
                "macos_precision_measured":False}
    save(out / "manifest.json", manifest)
    python_before = identity(os.getpid(), hash_image=True)
    if python_before["image_path"] != str(Path(sys.executable).resolve(strict=True)):
        raise ValueError("Python launch image differs from sys.executable")
    info = time.get_clock_info("monotonic")
    data = {"format":1, "complete":False, "failure":None, "session":session,
            "execution_platform":sys.platform, "architecture":platform.machine(), "python_version":sys.version,
            "python_before":python_before, "python_after":None, "bun_before":None, "bun_after":None,
            "ready":None, "exchanges":[], "finish_ack":None, "exit_code":None,
            "clock_info":{"implementation":info.implementation, "monotonic":info.monotonic,
                          "adjustable":info.adjustable, "resolution_seconds":info.resolution}}
    process = None
    try:
        with tempfile.TemporaryDirectory(prefix="magpie-lite-bench-clock-") as temporary:
            home = Path(temporary)
            env = {key:os.environ[key] for key in ("PATH", "LANG", "TMPDIR") if key in os.environ}
            env.update(HOME=str(home), XDG_CONFIG_HOME=str(home / "config"), XDG_CACHE_HOME=str(home / "cache"),
                       BUN_INSTALL_CACHE_DIR=str(home / "bun-cache"), MAGPIE_CLOCK_FIXTURE="1", MAGPIE_CLOCK_EXPECTED="6",
                       MAGPIE_CLOCK_OUTPUT=str(peer_output), MAGPIE_CLOCK_SESSION=session, MAGPIE_CLOCK_SOURCE=manifest["peer_sha256"])
            process = subprocess.Popen([str(bun), str(peer_source)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                       stderr=subprocess.PIPE, bufsize=0, cwd=home, env=env)
            data["ready"], data["ready_received_ns"] = receive(process)
            data["bun_before"] = identity(process.pid, hash_image=True)
            expected_image = {"pid":process.pid, "ppid":os.getpid(), "image_path":str(bun),
                              "device":bun_stat.st_dev, "inode":bun_stat.st_ino}
            if any(data["bun_before"][key] != value for key, value in expected_image.items()) or data["bun_before"]["image_sha256"] != bun_hash:
                raise ValueError("actual owned Bun launch identity differs")
            expected_ready = {"type":"ready", "session":session, "pid":process.pid, "ppid":os.getpid(),
                              "sourceSha256":manifest["peer_sha256"], "bunVersion":pins["bun_version"], "bunRevision":pins["bun_revision"]}
            if data["ready"] != expected_ready:
                raise ValueError("clock peer startup identity/source differs")
            for seq in range(6):
                if seq == 3:
                    time.sleep(.01)  # A small idle span, not a workload or precision benchmark.
                nonce = secrets.token_hex(16)
                request = {"op":"ping", "session":session, "seq":seq, "nonce":nonce}
                if seq == 0 and fault == "sequence":
                    request["seq"] = 1
                if seq == 0 and fault == "session":
                    request["session"] = ("0" if session != "0" * 32 else "1") * 32
                row = {"phase":"pre" if seq < 3 else "post", "request":request,
                       "identity_before":identity(process.pid)}
                if fingerprint(row["identity_before"]) != fingerprint(data["bun_before"]):
                    raise ValueError("Bun changed identity before ping")
                data["exchanges"].append(row)
                row["before_ns"] = send(process, request)
                row["ack"], row["after_ns"] = receive(process)
                if row["ack"] != {"type":"ack", "session":session, "seq":seq, "nonce":nonce, "pid":process.pid}:
                    if row["ack"].get("type") == "finished":
                        process.wait(timeout=3)
                    raise ValueError("clock peer rejected or mismatched the nonce ACK")
                row["identity_after"] = identity(process.pid)
                if fingerprint(row["identity_after"]) != fingerprint(data["bun_before"]):
                    raise ValueError("Bun changed identity after ping")
            data["bun_after"] = identity(process.pid, hash_image=True)
            send(process, {"op":"finish", "session":session})
            data["finish_ack"], data["finish_received_ns"] = receive(process)
            process.wait(timeout=3)
            data["exit_code"] = process.returncode
            if process.returncode != 0 or data["finish_ack"] != {"type":"finished", "session":session, "pid":process.pid, "count":6, "valid":True}:
                raise ValueError("clock peer did not finish normally")
            if digest(peer_source) != manifest["peer_sha256"] or digest(bun) != bun_hash:
                raise ValueError("peer source or actual Bun file changed during capture")
            data["complete"] = True
    except Exception as error:
        data["failure"] = {"type":type(error).__name__, "message":str(error)}
    finally:
        if process is not None:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            data["exit_code"] = process.returncode
            stderr = process.stderr.read(8193)
            data["stderr"] = stderr[:8192].decode(errors="replace")
            data["stderr_truncated"] = len(stderr) > 8192
            for pipe in (process.stdin, process.stdout, process.stderr):
                pipe.close()
        data["python_after"] = identity(os.getpid(), hash_image=True)
        save(out / "capture.json", data)
    return data


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bun", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = capture(args.out, args.bun)
    if not result["complete"]:
        raise SystemExit(json.dumps(result["failure"]))
    from verify import verify
    save(args.out / "certificate.json", verify(args.out))
    print(json.dumps({"complete":True, "certificate":str(args.out / "certificate.json"), "macos_precision_measured":False}))
