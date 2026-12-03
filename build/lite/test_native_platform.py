import json
from pathlib import Path
import tempfile
import unittest

from native_platform import PACKAGE, results


class NativePlatformTests(unittest.TestCase):
    def report(self, events, required, code=0):
        with tempfile.TemporaryDirectory() as temp:
            log = Path(temp) / "tests.jsonl"
            log.write_text("".join(json.dumps({"Package": PACKAGE, **event}) + "\n"
                                   for event in events), encoding="utf-8")
            return results(log, required, code)

    def test_executed_required_tests_pass(self):
        report = self.report([{"Action": "pass", "Test": "TestNative"},
                              {"Action": "pass", "Test": "TestNative/reopen"},
                              {"Action": "pass"}], ("TestNative", "TestNative/reopen"))
        self.assertEqual(report["status"], "passed")

    def test_session_skip_does_not_pass_the_gate(self):
        report = self.report([{"Action": "output", "Test": "TestNative", "Output": "no interactive desktop\n"},
                              {"Action": "skip", "Test": "TestNative"},
                              {"Action": "pass"}], ("TestNative", "TestNative/reopen"))
        self.assertEqual(report["status"], "incomplete")
        self.assertEqual(report["tests"]["TestNative"]["output"], ["no interactive desktop"])
        self.assertEqual(report["tests"]["TestNative/reopen"]["status"], "missing")

    def test_a_filtered_out_test_does_not_count_as_a_pass(self):
        report = self.report([{"Action": "pass"}], ("TestNative",))
        self.assertEqual(report["status"], "incomplete")
        self.assertEqual(report["tests"]["TestNative"]["status"], "missing")

    def test_an_unexpected_nested_skip_is_incomplete(self):
        report = self.report([{"Action": "pass", "Test": "TestNative"},
                              {"Action": "skip", "Test": "TestNative/extra"},
                              {"Action": "pass"}], ("TestNative",))
        self.assertEqual(report["status"], "incomplete")

    def test_test_failure_is_distinct_from_a_skip(self):
        report = self.report([{"Action": "fail", "Test": "TestNative"},
                              {"Action": "fail"}], ("TestNative",), code=1)
        self.assertEqual(report["status"], "failed")


if __name__ == "__main__":
    unittest.main()
