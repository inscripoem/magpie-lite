import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from upstream_trial import inspect


class UpstreamTrialTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="magpie-upstream-trial-")
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name)
        self.git("init", "--quiet", "--template=", "--initial-branch=upstream")
        self.git("config", "user.name", "Fixture")
        self.git("config", "user.email", "fixture@example.invalid")
        self.git("config", "commit.gpgsign", "false")
        self.git("config", "core.autocrlf", "false")
        self.runtime = "internal/example file.go"
        self.original = "original\nkeep one\nkeep two\nkeep three\nlast line\n"
        self.write(self.runtime, self.original)
        self.pin = self.record("original")
        self.git("switch", "--quiet", "-c", "lite")
        self.lite_text = self.original.replace("original", "Lite resource fix")
        self.write(self.runtime, self.lite_text)
        self.reviewed_hash = hashlib.sha256(self.lite_text.encode("utf-8")).hexdigest()
        self.write("lite-upstream.json", json.dumps({"commit": self.pin, "reviewed_changes": {
            self.runtime: {"sha256": self.reviewed_hash},
        }}))
        self.lite = self.record("Lite optimized")
        self.git("switch", "--quiet", "upstream")

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.repo)

    def write(self, name, content):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content.encode("utf-8"))

    def record(self, message):
        self.git("add", ".")
        self.git("commit", "--quiet", "-m", message)
        return self.git("rev-parse", "HEAD").decode("ascii").strip()

    def preview(self):
        # Reporting while work is staged and unstaged must preserve both.
        self.write("docs/staged.txt", "staged\n")
        self.git("add", "docs/staged.txt")
        self.write("docs/staged.txt", "unstaged\n")
        before = self.git("status", "--porcelain=v1", "-z")
        refs = self.git("show-ref")
        report = inspect(self.repo, "lite", "upstream")
        self.assertEqual(self.git("status", "--porcelain=v1", "-z"), before)
        self.assertEqual(self.git("show-ref"), refs)
        self.assertEqual((self.repo / "docs/staged.txt").read_bytes(), b"unstaged\n")
        return report

    def test_clean_merge_reports_actual_post_merge_digest(self):
        text = self.original.replace("last line", "upstream change")
        self.write(self.runtime, text)
        upstream = self.record("upstream touches other end of file")
        report = self.preview()
        self.assertEqual(report["status"], "clean")
        self.assertEqual(report["upstream_commit"], upstream)
        self.assertEqual(report["lite_commit"], self.lite)
        self.assertEqual(report["paths_changed_on_both_sides"], [self.runtime])
        expected = text.replace("original", "Lite resource fix").encode("utf-8")
        self.assertEqual(report["contract_paths_requiring_review"], [{
            "path": self.runtime, "change": "M", "candidate_sha256": hashlib.sha256(expected).hexdigest(),
            "reviewed_sha256": self.reviewed_hash,
        }])
        candidate = report["candidate_tree"]
        self.assertEqual(self.git("show", f"{candidate}:{self.runtime}"), expected)

    def test_conflict_is_reported_without_a_candidate(self):
        self.write(self.runtime, self.original.replace("original", "upstream replacement"))
        self.record("upstream replaces the same line")
        report = self.preview()
        self.assertEqual(report["status"], "conflicts")
        self.assertEqual(report["conflicting_paths"], [self.runtime])
        self.assertNotIn("candidate_tree", report)

    def test_retained_review_stays_valid_after_an_unrelated_update(self):
        self.write("internal/upstream.go", "another upstream file\n")
        self.record("unrelated change")
        report = self.preview()
        self.assertEqual(report["upstream_contract_changes"], ["internal/upstream.go"])
        self.assertEqual(report["retained_reviewed_contract_paths"], [self.runtime])
        self.assertEqual(report["contract_paths_requiring_review"], [])


if __name__ == "__main__":
    unittest.main()
