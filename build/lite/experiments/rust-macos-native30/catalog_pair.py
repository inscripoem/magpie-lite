"""Prepare one exact macOS Bun host for explicit raw/indexed native trials."""
from hashlib import file_digest
import json
from pathlib import Path
import platform
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


class Adapter:
    def __init__(self, args, environment):
        pins_file = HERE / "index-pins.json"
        self.pins = json.loads(pins_file.read_bytes())
        require(sys.platform == self.pins["platform"] and platform.machine() == self.pins["architecture"],
                "the catalog pair requires its reviewed native macOS architecture")
        require(digest(args.bun) == self.pins["bun_sha256"], "the macOS catalog pair Bun image changed")
        require(digest(args.catalog) == self.pins["catalog_sha256"], "the exact paired catalog changed")
        host = args.gateway_source / "socket-host.js"
        require(digest(host) == self.pins["base_host_sha256"], "the paired embedded host changed")
        for name, expected in self.pins["source_sha256"].items():
            require(digest(args.repo / name) == expected, "catalog source changed in " + name)
        self.folder = args.out / "catalog-adapter"
        require(not self.folder.exists(), "the catalog adapter output must be new")
        exp = args.repo / "build/lite/experiments/bun-catalog-index"
        with tempfile.TemporaryDirectory(prefix="magpie-lite-bench-index-") as temporary:
            env = environment(Path(temporary))
            prepared = subprocess.run([str(args.bun), str(exp / "prepare-host.mjs"), str(host),
                                       self.pins["base_host_sha256"], str(args.catalog), str(self.folder), str(args.bun)],
                                      env=env, text=True, capture_output=True, timeout=30)
            (args.out / "catalog-prepare.log").write_text(prepared.stdout + prepared.stderr)
            require(prepared.returncode == 0, "offline catalog preparation failed; see catalog-prepare.log")
        self.launcher = self.folder / "fixture-bun"
        expected = {"host.js": self.pins["adapted_host_sha256"], "manifest.json": self.pins["manifest_sha256"],
                    self.pins["catalog_sha256"] + ".catalog.json": self.pins["catalog_sha256"],
                    "fixture-bun": self.pins["source_sha256"][str(exp.relative_to(args.repo) / "fixture-bun.py")]}
        for name, sha in expected.items():
            require(digest(self.folder / name) == sha, "generated catalog adapter differs in " + name)
        config = json.loads((self.folder / "config.json").read_bytes())
        require(config == {"bun": str(args.bun), "hostSha256": self.pins["base_host_sha256"],
                           "patchedSha256": self.pins["adapted_host_sha256"], "manifestSha256": self.pins["manifest_sha256"]},
                "the catalog adapter configuration changed")
        with tempfile.TemporaryDirectory(prefix="magpie-lite-bench-index-") as temporary:
            lifecycle = subprocess.run([str(args.bun), str(exp / "test-lifecycle.mjs"), str(self.folder / "host.js")],
                                       env=environment(Path(temporary)), capture_output=True, text=True, timeout=30)
        (args.out / "catalog-lifecycle.log").write_text(lifecycle.stdout + lifecycle.stderr)
        require(lifecycle.returncode == 0 and lifecycle.stdout.startswith("PASS real mdev extraction:"),
                "the actual macOS Bun index lifecycle failed; see catalog-lifecycle.log")
        self.hashes = {path.name: digest(path) for path in self.folder.iterdir() if path.is_file()}
        self.provenance = {"pins": self.pins, "pins_sha256": digest(pins_file), "generated_sha256": self.hashes,
                           "offline_preparation": "before application launch and memory/load sampling",
                           "lifecycle_passed": True, "mode_switch": "fresh HOME catalog-indexed.fixture Boolean"}

    def records(self):
        path = self.folder / "indexed.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def configure(self, home, mode):
        require(mode in ("raw", "indexed"), "unknown paired catalog mode")
        require(home.name.startswith("magpie-lite-bench-"), "catalog marker requires an isolated benchmark HOME")
        for name, expected in self.hashes.items():
            require(digest(self.folder / name) == expected, "prepared catalog input changed in " + name)
        marker = home / "catalog-indexed.fixture"
        require(not marker.exists(), "the fresh paired HOME has an existing catalog marker")
        if mode == "indexed":
            marker.write_bytes(b"1\n")
        return len(self.records())

    def acceptance(self, mode, start, samples):
        pids = {process["pid"] for sample in samples for process in sample["processes"] if process["role"] == "bun"}
        require(len(pids) == 1, "all paired samples must identify one actual Bun PID")
        pid = next(iter(pids))
        records = self.records()[start:]
        if mode == "indexed":
            require(records == [{"pid": pid, "indexed": True, "sha256": self.pins["catalog_sha256"],
                                 "entries": self.pins["providers"]}],
                    "the sampled actual Bun did not accept exactly the reviewed index")
        else:
            require(mode == "raw" and not records, "the raw catalog control accepted an index")
        return {"actual_bun_pid": pid, "mode": mode, "records": records}
