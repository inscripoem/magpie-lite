import unittest

from membership import EDGE, Process, coverage, role, select, summarize, windows_path


PROFILE = r"C:\Temp\Magpie 测试\data\webview2"
ROOT = Process(100, 10, 5000, 1, r"C:\Temp\Magpie 测试\magpie.exe")
BUN = r"C:\Tools\bun.exe"


def edge(pid, parent, born, *flags, session=1):
    return Process(pid, parent, born, session, EDGE, (EDGE, *flags))


class Attribution(unittest.TestCase):
    def test_profile_and_parent_cover_detached_webview_children(self):
        browser = edge(101, 77, 5010, "--user-data-dir=" + PROFILE + r"\EBWebView")
        renderer = edge(102, 101, 5020, "--type=renderer")
        gpu = edge(103, 99, 5030, "--type=gpu-process", "--user-data-dir", PROFILE)
        crash = edge(104, 0, 5050, "--type=crashpad-handler", "--database=" + PROFILE + r"\Crashpad")
        unrelated = edge(105, 0, 5100, "--user-data-dir=" + PROFILE + "-other")
        other_session = edge(106, 0, 5050, "--user-data-dir=" + PROFILE, session=2)
        old_child = edge(107, 101, 5001, "--type=renderer")
        bun = Process(108, 91, 5050, 1, BUN)
        rows = (ROOT, browser, renderer, gpu, crash, unrelated, other_session, old_child, bun)
        got = select(rows, ROOT, {100, 108}, PROFILE)
        self.assertEqual(got, {100: "job", 101: "webview-profile", 102: "owned-parent",
                               103: "webview-profile", 104: "webview-profile", 108: "job"})
        self.assertEqual(role(browser, ROOT, BUN, PROFILE), "webview-browser")
        self.assertEqual(role(renderer, ROOT, BUN, PROFILE), "webview-renderer")
        self.assertEqual(role(bun, ROOT, BUN, PROFILE), "bun")

    def test_reparented_identity_survives_but_a_recycled_pid_does_not(self):
        moved = edge(102, 204, 5041, "--type=renderer")
        self.assertEqual(select((ROOT, moved), ROOT, {100}, PROFILE, {moved.key})[102], "previous-identity")
        self.assertNotIn(102, select((ROOT, moved), ROOT, {100}, PROFILE, {(102, 5020)}))

    def test_duplicate_or_nonmatching_profile_flag_cannot_claim_browser(self):
        many = edge(101, 222, 5001, "--user-data-dir=" + PROFILE, "--user-data-dir=" + PROFILE)
        wrong = edge(102, 222, 5002, "--user-data-dir=" + PROFILE + "0")
        other_subfolder = edge(103, 222, 5002, "--user-data-dir=" + PROFILE + r"\elsewhere")
        got = select((ROOT, many, wrong, other_subfolder), ROOT, {100}, PROFILE)
        self.assertEqual(got, {100: "job"})
        self.assertEqual(windows_path(r"\\?\C:\TEMP\Magpie 测试\data\webview2"), windows_path(PROFILE))

    def test_every_sample_requires_visible_counter_for_bun_and_webview_roles(self):
        roles = ["gateway", "bun", "webview-browser", "webview-renderer"]
        procs = [{"pid": 100+i, "born": 5010+i, "role": name, "cpu_s": 1,
                   "private_working_set_bytes": 10, "working_set_bytes": 20,
                   "private_commit_bytes": 30} for i, name in enumerate(roles)]
        self.assertFalse(coverage(procs))
        samples = [{"stage": "load", "elapsed_ms": 2, "at_ms": i*100, "processes": procs} for i in range(5)]
        result = summarize(samples, "load")
        self.assertEqual(result["peak_private_working_set_bytes"], 40)
        self.assertEqual(result["peak_working_set_bytes"], 80)
        self.assertEqual(result["peak_private_commit_bytes"], 120)
        samples[2]["processes"] = procs[:-1]
        with self.assertRaisesRegex(RuntimeError, "missed webview-renderer"):
            summarize(samples, "load")


if __name__ == "__main__":
    unittest.main()
