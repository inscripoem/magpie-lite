#!/usr/bin/env python3
"""Measure the pinned Rust/Bun/indexed fixture with one allocator option change."""
import argparse
from contextlib import contextmanager
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
import sys

from prepare import HERE, digest, require, verify


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def save(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n")


def records(path):
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adapters", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--trials", type=int, default=3)
    args = parser.parse_args()
    args.adapters = args.adapters.resolve(strict=True)
    args.out = args.out.resolve()
    prepared = json.loads((args.adapters / "prepared.json").read_bytes())
    pins = prepared["pins"]
    inputs = SimpleNamespace(**{name: Path(value) for name, value in prepared["inputs"].items()})
    verify(inputs, pins)
    require(pins == json.loads((HERE / "pins.json").read_bytes()), "the source pins changed")
    for name, expected in prepared["experiment_sources"].items():
        require(digest(HERE / name) == expected, "the prepared experiment source changed")
    catalog_sources = args.adapters / "catalog/source-hashes.json"
    require(digest(catalog_sources) == prepared["catalog_sources_sha256"], "catalog source attribution changed")
    sources = json.loads(catalog_sources.read_bytes())
    for mode, names in sources["modes"].items():
        for name, expected in names.items():
            require(digest(args.adapters / "catalog" / mode / name) == expected, "a prepared catalog input changed")
    require(1 <= args.trials <= 10, "use one through ten independent alternating pairs")
    args.out.mkdir()
    sys.path.insert(0, str(inputs.repo / "build/lite"))
    import benchmark as bench
    measure_path = inputs.repo / "build/lite/experiments/rust-installed-provider/compare.py"
    contract_path = inputs.repo / "build/lite/experiments/rust-installed-provider/provider_differential.py"
    measure = load("allocator_measure", measure_path)
    fixture = load("provider_differential", contract_path)
    reference = inputs.repo / pins["reference"]
    ids, snapshots = measure.ready_reference(reference, fixture)
    original = fixture.launch_installed
    grouped = {"control": [], "purge-zero": []}
    summary = {"complete": False, "scope": "Linux headless Rust and exact Bun, one installed provider, original Go pins, indexed catalog",
               "concurrency": 30, "content_bytes_per_stream": len(bench.TEXT.encode()) * bench.EVENTS,
               "content_events_per_stream": bench.EVENTS, "read_chunk_bytes": measure.READ_SIZE,
               "read_pause_seconds": measure.READ_PAUSE, "prepared_sha256": digest(args.adapters / "prepared.json"),
               "pins": pins, "runs": []}
    try:
        for trial in range(1, args.trials + 1):
            for mode in tuple(grouped) if trial % 2 else reversed(tuple(grouped)):
                delay = 100 if mode == "control" else 0
                folder = args.adapters / mode
                for name, expected in prepared["modes"][mode].items():
                    require(digest(folder / name) == expected, "allocator launcher or configuration changed")
                start = len(records(folder / "starts.jsonl"))
                index_start = len(records(args.adapters / "catalog/indexed/indexed.jsonl"))
                @contextmanager
                def launch(options, *positional, **keywords):
                    adapted = SimpleNamespace(**vars(options))
                    adapted.bun = folder / "fixture-bun"
                    with original(adapted, *positional, **keywords) as session:
                        yield session
                fixture.launch_installed = launch
                out = args.out / f"{trial:02d}-{mode}"
                row = measure.run_case(inputs, fixture, bench, "rust", out, ids, snapshots, bench.EVENTS)
                samples = json.loads((out / "samples.json").read_bytes())
                pids = {p["pid"] for sample in samples for p in sample["processes"] if p["name"] == "bun"}
                require(len(pids) == 1, "the samples must identify one actual Bun")
                pid = next(iter(pids))
                injected = records(folder / "starts.jsonl")[start:]
                require(injected == [{"pid": pid, "purge_delay": delay, "config_sha256": prepared["modes"][mode]["config.json"],
                                      "bun_sha256": pins["bun_sha256"],
                                      "catalog_launcher_sha256": sources["modes"]["indexed"]["fixture-bun"],
                                      "verbose": False, "explicit_gc": False}], "allocator injection did not bind the sampled Bun")
                accepted = records(args.adapters / "catalog/indexed/indexed.jsonl")[index_start:]
                require(accepted == [{"pid": pid, "indexed": True, "sha256": pins["catalog_sha256"], "entries": 326}],
                        "the sampled Bun did not accept exactly the indexed catalog")
                row.update(allocator_mode=mode, purge_delay=delay, bun_pid=pid,
                           allocator_injection=injected, index_acceptance=accepted)
                save(out / "load.json", row)
                grouped[mode].append(row)
                summary["runs"].append({"trial": trial, "mode": mode, "bun_pid": pid, "file": f"{out.name}/load.json"})
                print(f"{trial} {mode}: {row['memory']['load']['peak_pss_bytes'] / 2**20:.2f} MiB", flush=True)
        summary["metrics"] = {mode: measure.metrics(rows) for mode, rows in grouped.items()}
        summary["complete"] = True
    finally:
        save(args.out / "summary.json", summary)


if __name__ == "__main__":
    main()
