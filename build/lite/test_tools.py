import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import compat
from sandbox import environment
from verify import summarize


class SandboxTests(unittest.TestCase):
    def test_caller_credentials_and_agent_locations_are_not_inherited(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {
                "OPENAI_API_KEY": "must-not-reach-a-fixture",
                "CODEX_HOME": "/real/codex", "CLINE_DIR": "/real/cline",
                "DSH_HOME": "/real/dsh", "MAGPIE_ADDR": "real:1234",
                "MAGPIE_PLUGIN_CATALOG": "https://real.example.invalid/catalog"}):
            e = environment(Path(temp))
            self.assertNotIn("OPENAI_API_KEY", e)
            self.assertNotIn("MAGPIE_ADDR", e)
            for key in ("CODEX_HOME", "CLINE_DIR", "DSH_HOME"):
                self.assertEqual(e[key], "")
            self.assertEqual(e["HOME"], temp)
            self.assertEqual(e["MAGPIE_PLUGIN_CATALOG"], "off")
            # A verification run permits tests' own local catalog fixture;
            # it still does not inherit the invoking user's endpoint.
            tested = environment(Path(temp) / "test-suite", catalog_off=False)
            self.assertNotIn("MAGPIE_PLUGIN_CATALOG", tested)


class ContractTests(unittest.TestCase):
    def test_changes_and_new_runtime_files_require_review(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            subprocess.run(["git", "init", "-q", temp], check=True)
            source = root / "internal/settings/settings.go"
            source.parent.mkdir(parents=True)
            source.write_text("package settings\n")
            subprocess.run(["git", "add", "."], cwd=root, check=True)
            subprocess.run(["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                            "commit", "-qm", "fixture"], cwd=root, check=True)
            commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
            lock = root / "lite-upstream.json"
            lock.write_text(json.dumps({"commit": commit, "reviewed_changes": {}}))
            with patch.object(compat, "ROOT", root), patch.object(compat, "LOCK", lock), contextlib.redirect_stdout(io.StringIO()):
                compat.check()
                source.write_text("package settings\n// a data contract changed\n")
                with self.assertRaisesRegex(RuntimeError, "unreviewed contract change"):
                    compat.check()
                source.write_text("package settings\n")
                extra = root / "internal/settings/new.go"
                extra.write_text("package settings\n")
                with self.assertRaisesRegex(RuntimeError, "new contract file"):
                    compat.check()
                extra.unlink()
                (root / "internal/settings/new_test.go").write_text("package settings\n")
                compat.check()
                subprocess.run(["git", "add", "."], cwd=root, check=True)
                subprocess.run(["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                                "commit", "-qm", "new behavior tests"], cwd=root, check=True)
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    compat.changes("HEAD")
                report = json.loads(output.getvalue())
                self.assertEqual(report["from"], commit)
                self.assertEqual(report["contract_changes"], [])
                self.assertEqual(report["other_changes"], ["internal/settings/new_test.go", "lite-upstream.json"])
                # A new upstream contract is detected even though the old
                # version's working-tree guard was green before adoption.
                source.write_text("package settings\n// new upstream semantics\n")
                subprocess.run(["git", "add", "."], cwd=root, check=True)
                subprocess.run(["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                                "commit", "-qm", "upstream change"], cwd=root, check=True)
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    compat.changes("HEAD")
                self.assertEqual(json.loads(output.getvalue())["contract_changes"], ["internal/settings/settings.go"])


class ResultsTests(unittest.TestCase):
    def test_a_late_sampling_failure_cannot_publish_partial_measurements(self):
        from benchmark import Sampler
        process = {"pid": 123, "born": 1, "cpu_s": 0, "name": "fixture",
                   "rss_bytes": 4096, "pss_bytes": 4096}
        with patch("benchmark.snapshot", side_effect=[[process], PermissionError("child memory denied")]):
            sampler = Sampler(123)
            try:
                sampler.thread.join(timeout=2)
                self.assertFalse(sampler.thread.is_alive())
                self.assertTrue(sampler.rows, "a partial measurement existed before the child became unreadable")
                with self.assertRaisesRegex(RuntimeError, "complete process tree"):
                    sampler.metrics("startup")
            finally:
                sampler.finish()

    def test_skips_and_failed_subtests_are_not_counted_as_passes(self):
        events = [{"Action": "pass", "Package": "p", "Test": "Good"},
                  {"Action": "skip", "Package": "p", "Test": "NeedsNativeOS"},
                  {"Action": "fail", "Package": "p", "Test": "Bad/child"},
                  {"Action": "fail", "Package": "p"}]
        with tempfile.TemporaryDirectory() as temp:
            log = Path(temp) / "run.jsonl"
            log.write_text("".join(json.dumps(e) + "\n" for e in events))
            result = summarize(log)
        self.assertEqual(result["passed_tests"], 1)
        self.assertEqual(result["skipped_tests"], 1)
        self.assertEqual(result["failed_packages"], 1)
        self.assertEqual(len(result["failures"]), 2)

    @unittest.skipUnless(sys.platform == "linux", "collector uses Linux /proc")
    def test_resource_collector_includes_a_child_process(self):
        from benchmark import snapshot
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(10)"])
        try:
            # The child is ours and has started; snapshot of this process
            # must include it even on a kernel without task/*/children.
            pids = {p["pid"] for p in snapshot(os.getpid())}
            self.assertIn(child.pid, pids)
        finally:
            child.terminate()
            child.wait()


if __name__ == "__main__":
    unittest.main()
