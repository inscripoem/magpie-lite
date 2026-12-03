"""Validator fixtures only: these do not start or measure a real carrier."""

import copy
import importlib.util
from pathlib import Path
import unittest


HERE = Path(__file__).resolve().parent


def module(name):
    spec = importlib.util.spec_from_file_location(name, HERE / (name + ".py"))
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


carrier = module("check-carrier")
source = module("check-sources")
TRACE = ["opened", "opened", "opened", "complete", "opened", "complete"]


def example(mode):
    stream = {"events": 3, "done": True, "errors": [], "disconnect": None,
              "sha256": "fixture-only-not-a-real-body"}
    row = {"cancel": {"upstream_stopped": True}, "complete": stream,
           "truncated": {"events": 3, "done": False}, "recovered": stream}
    return {"control": {**copy.deepcopy(row), "upload_opens": 0, "complete_uploads": 0},
            mode: {**copy.deepcopy(row), "upload_opens": 4, "complete_uploads": 2}}


class CarrierGateTests(unittest.TestCase):
    def test_expected_positive_trace_for_each_carrier(self):
        for mode in ("iterator", "socket"):
            with self.subTest(mode=mode):
                self.assertTrue(carrier.check(example(mode), mode, [], TRACE)["passed"])

    def test_disabled_carrier_rejected_despite_identical_payloads(self):
        report = example("socket")
        report["socket"].update(upload_opens=0, complete_uploads=0)
        with self.assertRaisesRegex(ValueError, "got \\(0, 0\\)"):
            carrier.check(report, "socket", [], [])

    def test_claimed_counts_without_raw_activation_rejected(self):
        with self.assertRaises(ValueError):
            carrier.check(example("socket"), "socket", [], [])

    def test_optimized_reference_cannot_replace_ordinary_control(self):
        report = example("socket")
        report["iterator"] = report.pop("control")
        with self.assertRaises(ValueError):
            carrier.check(report, "socket", [], TRACE)

    def test_unknown_extra_or_out_of_order_events_rejected(self):
        for trace in (TRACE + ["unexpected"], TRACE + ["opened"], ["complete", *TRACE]):
            with self.subTest(trace=trace), self.assertRaises(ValueError):
                carrier.check(example("socket"), "socket", [], trace)

    def test_json_count_and_stream_failure_rejected(self):
        for field, value in (("complete_uploads", 1), ("cancel", {"upstream_stopped": False}),
                             ("complete", {"events": 0, "done": False, "errors": [], "disconnect": None})):
            report = example("socket")
            report["socket"][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                carrier.check(report, "socket", [], TRACE)

    def test_different_late_error_rejected(self):
        report = example("socket")
        report["socket"]["truncated"]["error"] = "changed"
        with self.assertRaises(ValueError):
            carrier.check(report, "socket", [], TRACE)


class SourceGuardTests(unittest.TestCase):
    def test_changed_source_or_patch_bytes_rejected(self):
        with self.assertRaises(RuntimeError):
            source.checked(b"changed", source.digest(b"reviewed"), "source")

    def test_only_exact_reviewed_bytes_accepted(self):
        self.assertEqual(source.checked(b"reviewed", source.digest(b"reviewed"), "source"), b"reviewed")


if __name__ == "__main__":
    unittest.main()
