#!/usr/bin/env python3
"""Measure only ready, idle native Boa components in a coordinated quiet slot."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import queue
import subprocess
import tempfile
import threading
import time

from probe import fresh_env, save

BUN_IDLE = """if(Bun.version!=='1.4.2')throw new Error('expected Bun 1.4.2');
process.stdout.write(JSON.stringify({engine:'Bun',version:Bun.version,
  scope:'empty JS component with Bun builtin runtime APIs; no Magpie host',
  globals:Object.fromEntries(['Promise','Symbol','BigInt','Uint8Array','TextEncoder','TextDecoder',
    'ReadableStream','Request','Response','Headers','AbortController','AbortSignal','fetch','process',
    'Bun','WebAssembly','Intl','structuredClone','URL','URLSearchParams','setTimeout','queueMicrotask',
    'console','Buffer'].map(name=>[name,typeof globalThis[name]]))})+'\\n');
await Bun.stdin.text();"""


def identity(pid):
    text = (Path("/proc") / str(pid) / "stat").read_text()
    fields = text[text.rfind(")") + 2:].split()
    return {"pid": pid, "birth": fields[19], "state": fields[0]}


def children(pid):
    result = set()
    # This execution environment exposes stat/PPid but omits task/*/children.
    for process in Path("/proc").iterdir():
        if not process.name.isdigit():
            continue
        try:
            text = (process / "stat").read_text()
        except (FileNotFoundError, ProcessLookupError):
            continue
        fields = text[text.rfind(")") + 2:].split()
        if int(fields[1]) == pid and fields[0] != "Z":
            result.add(int(process.name))
    return result


def sample(process, image, initial):
    before = identity(process.pid)
    assert before["birth"] == initial["birth"] and before["state"] != "Z"
    assert not children(process.pid), "the component unexpectedly spawned a child process"
    exe = (Path("/proc") / str(process.pid) / "exe").stat()
    assert (exe.st_dev, exe.st_ino) == image
    values = {}
    for line in (Path("/proc") / str(process.pid) / "smaps_rollup").read_text().splitlines():
        fields = line.split()
        if fields[0] in ("Pss:", "Rss:"):
            assert fields[2] == "kB"
            values[fields[0][:-1].lower() + "_bytes"] = int(fields[1]) * 1024
    assert values["pss_bytes"] > 0 and values["rss_bytes"] > 0
    highwater = None
    for line in (Path("/proc") / str(process.pid) / "status").read_text().splitlines():
        fields = line.split()
        if fields[0] == "VmHWM:":
            assert fields[2] == "kB"
            highwater = int(fields[1]) * 1024
    assert highwater and not children(process.pid)
    assert identity(process.pid)["birth"] == initial["birth"]
    return {"identity": before, "image_device": exe.st_dev, "image_inode": exe.st_ino,
            "threads": len(list((Path("/proc") / str(process.pid) / "task").iterdir())),
            "process_peak_rss_bytes": highwater, **values}


def one(binary, label):
    with tempfile.TemporaryDirectory(prefix="magpie-lite-boa-memory-") as temporary:
        home = Path(temporary)
        data = binary.read_bytes()
        image_stat = binary.stat()
        started = time.perf_counter_ns()
        command = [str(binary), "--eval", BUN_IDLE] if label == "bun" else [str(binary), "idle"]
        process = subprocess.Popen(command, env=fresh_env(home), stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        frames = queue.Queue()
        reader = threading.Thread(target=lambda: frames.put(process.stdout.readline()), daemon=True)
        reader.start()
        try:
            ready = json.loads(frames.get(timeout=15))
            ready_ms = (time.perf_counter_ns() - started) / 1e6
            initial = identity(process.pid)
            observations = []
            for index in range(5):
                observations.append({"index": index, **sample(process, (image_stat.st_dev, image_stat.st_ino), initial)})
                if index < 4:
                    time.sleep(.1)
            process.stdin.close()
            assert process.wait(timeout=5) == 0
            reader.join(timeout=5)
            assert not reader.is_alive()
            stderr = process.stderr.read().decode()
            assert not stderr, stderr
            return {"label": label, "binary_sha256": sha256(data).hexdigest(), "binary_bytes": len(data),
                    "ready_ms": ready_ms, "configuration": ready, "scope": "one ready idle process; no child processes",
                    "observations": observations, "exit": process.returncode, "stderr": stderr}
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=3)
            reader.join(timeout=5)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("bare", "runtime", "bun", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    assert os.name == "posix" and Path("/proc/self/smaps_rollup").exists()
    args.bare, args.runtime, args.bun, args.out = [value.resolve() for value in (args.bare, args.runtime, args.bun, args.out)]
    assert not args.out.exists()
    args.out.mkdir()
    report = {"complete": False, "scope": "bare Boa, official example Web API and Bun empty-JS components, not equivalent Magpie hosts",
              "window": "starts when JSON capabilities were printed; five idle PSS/RSS samples before stdin EOF",
              "preparation": "binaries are read for hash before launch; system page cache is not cleared",
              "gc": "no explicit GC", "trials_per_component": 3, "runs": []}
    try:
        for trial in range(1, 4):
            modes = (("bare", args.bare), ("runtime", args.runtime), ("bun", args.bun))
            modes = modes[trial - 1:] + modes[:trial - 1]
            for label, binary in modes:
                result = one(binary, label)
                result["trial"] = trial
                report["runs"].append(result)
                save(args.out / (str(trial) + "-" + label + ".json"), result)
        report["complete"] = True
    finally:
        save(args.out / "result.json", report)


if __name__ == "__main__":
    main()
