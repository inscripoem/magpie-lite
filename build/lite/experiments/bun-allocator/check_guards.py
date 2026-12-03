#!/usr/bin/env python3
"""Exercise option injection and source/sandbox rejection without a request load."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import launcher


class LaunchGuards(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="allocator-guards-")
        self.addCleanup(self.temporary.cleanup)
        self.folder = Path(self.temporary.name)
        self.bun = self.folder / "actual-bun"
        self.bun.write_bytes(b"fixture executable identity")
        self.catalog = self.folder / "indexed"
        self.catalog.mkdir()
        (self.catalog / "fixture-bun").write_bytes(b"fixture indexed launcher")
        (self.catalog / "config.json").write_bytes(b"fixture indexed configuration")
        self.home = self.folder / "magpie-lite-bench-allocator-guard"
        self.home.mkdir()
        self.config = {"bun": str(self.bun), "bun_sha256": launcher.digest(self.bun), "purge_delay": 0,
                       "catalog_launcher": str(self.catalog / "fixture-bun"),
                       "catalog_launcher_sha256": launcher.digest(self.catalog / "fixture-bun"),
                       "catalog_config_sha256": launcher.digest(self.catalog / "config.json"),
                       "report": str(self.folder / "starts.jsonl")}
        self.environment = {"HOME": str(self.home), "FAKE_BASE": "http://127.0.0.1:1234/v1"}
        self.arguments = ["run", "--preload", "/fixture/opens.js", "/fixture/host.js"]
        self.write_config()

    def write_config(self):
        (self.folder / "config.json").write_text(json.dumps(self.config))

    def rejected(self):
        previous = dict(self.environment)
        with patch.object(launcher.os, "execv") as execute:
            with self.assertRaises((RuntimeError, OSError)):
                launcher.launch(self.folder, self.arguments, self.environment)
            execute.assert_not_called()
        self.assertEqual(self.environment, previous)

    def test_option_is_injected_before_exec_and_pid_recorded(self):
        with patch.object(launcher.os, "execv") as execute:
            launcher.launch(self.folder, self.arguments, self.environment)
            execute.assert_called_once_with(str(self.catalog / "fixture-bun"), [str(self.catalog / "fixture-bun"), *self.arguments])
        self.assertEqual(self.environment["MIMALLOC_PURGE_DELAY"], "0")
        record, = [json.loads(line) for line in (self.folder / "starts.jsonl").read_text().splitlines()]
        self.assertEqual(record["pid"], os.getpid())
        self.assertEqual(record["purge_delay"], 0)
        self.assertEqual(record["config_sha256"], launcher.digest(self.folder / "config.json"))
        self.assertFalse(record["verbose"] or record["explicit_gc"])

    def test_unreviewed_option_values_are_rejected(self):
        for value in (-1, 1, 101, "0", False):
            self.config["purge_delay"] = value
            self.write_config()
            self.rejected()

    def test_changed_bun_or_indexed_source_is_rejected(self):
        for name in ("bun_sha256", "catalog_launcher_sha256", "catalog_config_sha256"):
            previous = self.config[name]
            self.config[name] = "0" * 64
            self.write_config()
            self.rejected()
            self.config[name] = previous

    def test_real_profile_and_non_loopback_vendor_are_rejected(self):
        self.environment["HOME"] = str(self.folder)
        self.rejected()
        self.environment["HOME"] = str(self.home)
        self.environment["FAKE_BASE"] = "https://fixture.invalid/v1"
        self.rejected()

    def test_inherited_allocator_settings_are_rejected(self):
        for key in ("MIMALLOC_VERBOSE", "MIMALLOC_PURGE_DELAY", "mimalloc_show_stats"):
            self.environment[key] = "1"
            self.rejected()
            self.environment.pop(key)

    def test_report_cannot_redirect_to_a_symlink(self):
        target = self.folder / "unchanged"
        target.write_bytes(b"must stay unchanged")
        (self.folder / "starts.jsonl").symlink_to(target)
        with patch.object(launcher.os, "execv") as execute:
            with self.assertRaises(OSError):
                launcher.launch(self.folder, self.arguments, self.environment)
            execute.assert_not_called()
        self.assertEqual(target.read_bytes(), b"must stay unchanged")


if __name__ == "__main__":
    unittest.main()
