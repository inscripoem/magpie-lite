"""Offline safety/meta checks for the native-only probe controller."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest

from probe import REQUIRED_SOURCES, expected_failure, quality, validate_ready, verify_sources


class ProbeGuards(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="native-probe-guards-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve(strict=True)

    def source_inputs(self):
        pins = {"sources": {}}
        for relative in REQUIRED_SOURCES:
            path = self.root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            body = relative.encode()
            path.write_bytes(body)
            pins["sources"][relative] = sha256(body).hexdigest()
        return pins

    def test_source_inventory_and_changed_source_are_rejected(self):
        pins = self.source_inputs()
        verify_sources(self.root, pins)
        first = self.root / REQUIRED_SOURCES[0]
        first.write_bytes(b"changed C source")
        with self.assertRaisesRegex(ValueError, "source input changed"): verify_sources(self.root, pins)
        with self.assertRaisesRegex(ValueError, "inventory"): verify_sources(self.root, {"sources": {}})

    def test_resolved_symlink_root_passes_but_escaping_source_is_rejected(self):
        pins = self.source_inputs()
        alias = self.root / "checkout-alias"
        alias.symlink_to(self.root, target_is_directory=True)
        verify_sources(alias.resolve(strict=True), pins)
        with self.assertRaisesRegex(ValueError, "leaves the checkout"): verify_sources(alias, pins)
        first = self.root / REQUIRED_SOURCES[0]
        with tempfile.TemporaryDirectory(prefix="native-probe-external-") as external:
            outside = Path(external).resolve(strict=True) / "source.c"
            outside.write_bytes(first.read_bytes())
            first.unlink()
            first.symlink_to(outside)
            with self.assertRaisesRegex(ValueError, "leaves the checkout"):
                verify_sources(alias.resolve(strict=True), pins)

    def test_foreign_parent_and_duplicate_ready_ids_are_rejected(self):
        row = {"type": "ready", "pid": 10, "ppid": 20, "born": 100,
               "children": [{"pid": 30, "born": 300, "kind": "bun"}, {"pid": 40, "born": 400, "kind": "worker"}]}
        validate_ready(row, 10, 20, 1)
        with self.assertRaisesRegex(ValueError, "root identity"): validate_ready(row, 10, 99, 1)
        changed = deepcopy(row); changed["children"][1]["pid"] = 30
        with self.assertRaisesRegex(ValueError, "duplicate"): validate_ready(changed, 10, 20, 1)
        changed = deepcopy(row); changed["children"][0]["born"] = 0
        with self.assertRaisesRegex(ValueError, "unknown"): validate_ready(changed, 10, 20, 1)

    def rejection(self, *, code=2, reason="declared rejection", trusted=None):
        path = self.root / "native.jsonl"
        path.write_text('{"type":"error"}\n')
        Path(str(path) + ".stderr").write_text("native sampler: " + reason + " (errno 0)\n")
        Path(str(path) + ".control.json").write_text(json.dumps({"failure_type": "ValueError", "validated_report": trusted}))
        return SimpleNamespace(process=SimpleNamespace(poll=lambda: code), report=None, out=path)

    def test_only_specific_native_rejection_counts_as_expected(self):
        observer = self.rejection()
        self.assertFalse(expected_failure(observer, ["declared rejection"])["trusted_summary"])
        observer = self.rejection(reason="unrelated failure")
        with self.assertRaisesRegex(ValueError, "reason"): expected_failure(observer, ["declared rejection"])
        observer = self.rejection(code=-15)
        with self.assertRaisesRegex(ValueError, "native observer"): expected_failure(observer, ["declared rejection"])
        observer = self.rejection(trusted={"complete": True})
        with self.assertRaisesRegex(ValueError, "trusted summary"): expected_failure(observer, ["declared rejection"])

    def test_missed_cadence_is_not_an_expected_identity_rejection(self):
        observer = self.rejection(code=0)
        observer.out.write_text('{"type":"complete","missed_deadlines_total":3}\n')
        with self.assertRaisesRegex(ValueError, "native observer"): expected_failure(observer, ["declared rejection"])

    def test_cadence_diagnostics_keep_misses_without_resource_totals(self):
        rows = [{"type": "header", "timebase_numer": 125, "timebase_denom": 3},
                {"type": "sample", "end_mach": 100}, {"type": "sample", "end_mach": 200},
                {"type": "complete", "missed_deadlines_total": 2}]
        result = quality(rows, native=True)
        self.assertEqual(result["raw_missed_deadlines"], 2)
        self.assertNotIn("passed", result)
        self.assertNotIn("sampled_peak_footprint_bytes", result)

    def test_workflow_is_manual_and_preserves_failures(self):
        repo = Path(__file__).resolve().parents[4]
        source = (repo / ".github/workflows/lite-macos-sampler-probe.yml").read_text()
        events = source.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
        self.assertEqual(events.strip(), "workflow_dispatch:")
        self.assertIn("contents: read", source)
        self.assertNotIn("continue-on-error", source)
        self.assertNotIn("|| true", source)
        self.assertIn("set -euo pipefail", source)
        offline = source.split("- name: Check the offline observer gates", 1)[1].split("- name: Build with the macOS SDK", 1)[0]
        self.assertLess(offline.index('mkdir -p "$report_root"'), offline.index("python -B -m unittest"))
        self.assertIn('2>&1 | tee "$report_root/offline.log"', offline)
        upload = source.split("- name: Preserve native traces including failures", 1)[1]
        self.assertIn("if: always()", upload)
        self.assertIn("actions/upload-artifact@v4", upload)
        self.assertIn("${{ runner.temp }}/macos-sampler-probe", upload)


if __name__ == "__main__":
    unittest.main()
