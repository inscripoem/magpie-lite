"""Offline report rejection checks; these do not execute macOS APIs."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

from sampler import validate


def fixture():
    images = [dict(image=f"/fixture/{name}", device=1, inode=i + 1) for i, name in enumerate(("rust", "python", "bun"))]
    roots = [dict(role=role, pid=pid, born=pid, **images[i]) for i, (role, pid) in enumerate((("rust", 10), ("tk_python", 20)))]
    header = dict(type="header", version=1, helper_pid=40, controller_pid=50, uid=501, period_ms=100,
                  period_mach=2_400_000, max_samples=100, timebase_numer=125, timebase_denom=3, roots=roots, bun=images[2])
    processes = [dict(root, owner=i, ppid=50, footprint=10 + i * 10, resident=20 + i * 10, user_mach=1, system_mach=1)
                 for i, root in enumerate(roots)]
    processes.append(dict(role="bun", owner=0, pid=30, ppid=10, born=30, **images[2], footprint=30, resident=40, user_mach=1, system_mach=1))
    samples = []
    for seq in range(2):
        deadline = 10_000_000 + seq * 2_400_000
        samples.append(dict(type="sample", seq=seq, deadline_mach=deadline, begin_mach=deadline + 10,
                            read_begin_mach=deadline + 20, read_end_mach=deadline + 30, end_mach=deadline + 40,
                            missed_deadlines=0, processes=deepcopy(processes), physical_footprint_bytes=60,
                            resident_bytes=90, helper_footprint_bytes=1_000_000, helper_resident_bytes=2_000_000))
    footer = dict(type="complete", samples=2, missed_deadlines_total=0, stop_mach=13_000_000,
                  helper_user_cpu_before_footer_s=.01, helper_system_cpu_before_footer_s=.02)
    clocks = [dict(nonce=i, mach=9_000_000, numer=125, denom=3, before_ns=374_999_999, after_ns=375_000_001) for i in range(3)]
    markers = [dict(phase="idle", ns=400_000_000), dict(phase="load", ns=416_667_500), dict(phase="stopped", ns=530_000_000)]
    return [header, *samples, footer], clocks, markers


class NativeReport(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="native-observer-report-")
        self.addCleanup(self.temporary.cleanup)
        self.path = Path(self.temporary.name) / "samples.jsonl"
        self.rows, self.clocks, self.markers = fixture()

    def check(self, rows=None):
        self.path.write_text("".join(json.dumps(row) + "\n" for row in (self.rows if rows is None else rows)))
        return validate(self.path, clock_sync=self.clocks, markers=self.markers)

    def test_application_total_excludes_observer(self):
        result = self.check()
        self.assertEqual(result["sampled_peak_footprint_bytes"], 60)
        self.assertEqual(result["helper_max_observed_footprint_bytes"], 1_000_000)

    def test_incomplete_report_is_rejected(self):
        with self.assertRaises(ValueError): self.check(self.rows[:-1])
        self.path.write_text(json.dumps(self.rows[0]))
        with self.assertRaises(ValueError): validate(self.path, clock_sync=self.clocks, markers=self.markers)

    def test_lost_sequence_or_changed_root_is_rejected(self):
        self.rows[2]["seq"] = 2
        with self.assertRaises(ValueError): self.check()
        self.rows, _, _ = fixture()
        self.rows[2]["processes"][0]["inode"] += 1
        with self.assertRaises(ValueError): self.check()

    def test_recycled_bun_pid_is_rejected(self):
        self.rows[2]["processes"][2]["born"] += 1
        with self.assertRaises(ValueError): self.check()

    def test_missing_or_misowned_bun_is_rejected(self):
        self.rows[1]["processes"][2]["owner"] = 1
        with self.assertRaises(ValueError): self.check()
        self.rows[1]["processes"].pop()
        with self.assertRaises(ValueError): self.check()

    def test_observer_and_wrong_totals_are_rejected(self):
        self.rows[1]["processes"][2]["pid"] = self.rows[0]["helper_pid"]
        with self.assertRaises(ValueError): self.check()
        self.rows, _, _ = fixture()
        self.rows[1]["physical_footprint_bytes"] = 1
        with self.assertRaises(ValueError): self.check()

    def test_invented_descendant_ancestry_is_rejected(self):
        self.rows[1]["processes"][2]["ppid"] = 999
        with self.assertRaisesRegex(ValueError, "ancestry"): self.check()

    def test_actual_clock_disagreement_is_rejected(self):
        self.clocks[1]["mach"] *= 2
        with self.assertRaises(ValueError): self.check()

    def test_missed_requested_deadline_is_rejected(self):
        self.rows[2]["missed_deadlines"] = 1
        for key in ("begin_mach", "read_begin_mach", "read_end_mach", "end_mach"):
            self.rows[2][key] += 2_400_000
        self.rows[-1].update(missed_deadlines_total=1, stop_mach=16_000_000)
        with self.assertRaisesRegex(ValueError, "deadlines were missed"): self.check()

    def test_boundary_sample_is_kept_for_load_peak(self):
        self.rows[2]["physical_footprint_bytes"] = 30
        for process in self.rows[2]["processes"]:
            process["footprint"] = 10
        result = self.check()
        self.assertEqual(result["phases_including_boundary_samples"]["load"]["peak_footprint_bytes"], 60)


if __name__ == "__main__":
    unittest.main()
