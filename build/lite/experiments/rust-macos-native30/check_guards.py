#!/usr/bin/env python3
"""Exercise native fixture attribution and CPU-unit rejection paths without a load."""
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent


def module(name):
    spec = importlib.util.spec_from_file_location(name, HERE / (name + ".py"))
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


catalog = module("catalog_pair")
cpu = module("cpu_time")


class CatalogGuards(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="mac-native-guards-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.adapter = catalog.Adapter.__new__(catalog.Adapter)
        self.adapter.folder = self.root
        self.adapter.pins = json.loads((HERE / "index-pins.json").read_bytes())
        self.sample = [{"processes": [{"role": "bun", "pid": 42}, {"role": "rust", "pid": 41}]}]
        self.accepted = {"pid": 42, "indexed": True, "sha256": self.adapter.pins["catalog_sha256"], "entries": 326}

    def records(self, *rows):
        (self.root / "indexed.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))

    def test_acceptance_must_bind_all_sampled_bun_pids(self):
        self.records(self.accepted)
        self.assertEqual(self.adapter.acceptance("indexed", 0, self.sample)["actual_bun_pid"], 42)
        other = {"processes": [{"role": "bun", "pid": 43}]}
        with self.assertRaisesRegex(RuntimeError, "all paired samples"):
            self.adapter.acceptance("indexed", 0, self.sample + [other])
        self.records({**self.accepted, "pid": 43})
        with self.assertRaisesRegex(RuntimeError, "sampled actual Bun"):
            self.adapter.acceptance("indexed", 0, self.sample)

    def test_duplicate_or_different_index_is_rejected(self):
        for rows in [(self.accepted, self.accepted), ({**self.accepted, "sha256": "0" * 64},),
                     ({**self.accepted, "entries": 325},), ()]:
            self.records(*rows)
            with self.assertRaisesRegex(RuntimeError, "sampled actual Bun"):
                self.adapter.acceptance("indexed", 0, self.sample)

    def test_raw_cannot_accept_an_index(self):
        self.records()
        self.assertEqual(self.adapter.acceptance("raw", 0, self.sample)["records"], [])
        self.records(self.accepted)
        with self.assertRaisesRegex(RuntimeError, "raw catalog control"):
            self.adapter.acceptance("raw", 0, self.sample)

    def test_input_changes_fail_before_any_bun_process(self):
        repo = self.root / "repo"
        args = SimpleNamespace(repo=repo, bun=self.root / "bun", catalog=self.root / "catalog.json",
                               gateway_source=self.root / "gateway", out=self.root / "out")
        pins = self.adapter.pins
        expected = {args.bun: pins["bun_sha256"], args.catalog: pins["catalog_sha256"],
                    args.gateway_source / "socket-host.js": pins["base_host_sha256"]}
        expected.update({repo / name: value for name, value in pins["source_sha256"].items()})
        for changed in expected:
            def digest(path):
                if path == changed:
                    return "0" * 64
                return expected.get(path, "not-used")
            with patch.object(catalog.sys, "platform", "darwin"), patch.object(catalog.platform, "machine", return_value="arm64"), \
                    patch.object(catalog, "digest", side_effect=digest), patch.object(catalog.subprocess, "run") as launch:
                with self.assertRaises(RuntimeError):
                    catalog.Adapter(args, lambda _home: {})
                launch.assert_not_called()

    def test_marker_is_only_permitted_in_a_fresh_fixture_home(self):
        self.adapter.hashes = {}
        with self.assertRaisesRegex(RuntimeError, "isolated benchmark HOME"):
            self.adapter.configure(self.root, "indexed")
        home = self.root / "magpie-lite-bench-guard"
        home.mkdir()
        self.adapter.configure(home, "indexed")
        self.assertEqual((home / "catalog-indexed.fixture").read_bytes(), b"1\n")
        with self.assertRaisesRegex(RuntimeError, "existing catalog marker"):
            self.adapter.configure(home, "raw")
        with self.assertRaisesRegex(RuntimeError, "unknown paired catalog mode"):
            self.adapter.configure(home, "other")


class CpuUnits(unittest.TestCase):
    def calibration(self, *, direct_nanoseconds=False, getrusage_delta=.2):
        clock = cpu.Clock.__new__(cpu.Clock)
        clock.numer, clock.denom = 125, 3
        before = {"process_before_ns": 100_000_000, "process_after_ns": 101_000_000,
                  "getrusage_cpu_seconds": 1.0, "user_mach_ticks": 12_000_000, "system_mach_ticks": 6_000_000}
        after = {"process_before_ns": 301_000_000, "process_after_ns": 302_000_000,
                 "getrusage_cpu_seconds": 1.0 + getrusage_delta,
                 "user_mach_ticks": 15_600_000, "system_mach_ticks": 7_200_000}
        clock.observation = iter((before, after)).__next__
        if direct_nanoseconds:
            clock.nanoseconds = int
        with patch.object(cpu.time, "process_time_ns", side_effect=(0, 100_000_000, 200_000_000)):
            return clock.calibrate()

    def test_mach_ratio_matches_both_native_cpu_clocks(self):
        row = self.calibration()
        self.assertTrue(row["valid"])
        self.assertEqual(row["delta_mach_ticks"], 4_800_000)
        self.assertEqual(row["converted_cpu_ns"], 200_000_000)

    def test_old_direct_nanosecond_assumption_is_rejected(self):
        self.assertFalse(self.calibration(direct_nanoseconds=True)["valid"])

    def test_disagreeing_getrusage_is_rejected(self):
        self.assertFalse(self.calibration(getrusage_delta=.1)["valid"])

    def test_counter_conversion_does_not_overflow_uint64(self):
        clock = cpu.Clock.__new__(cpu.Clock)
        clock.numer, clock.denom = 125, 3
        self.assertEqual(clock.nanoseconds(2**63), 2**63 * 125 // 3)


if __name__ == "__main__":
    unittest.main()
