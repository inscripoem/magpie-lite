import copy
import json
from pathlib import Path
import re
import tempfile
import unittest

import upstream_auth_usage as checker


# The reviewed input contract is intentionally independent of the checker tables.
EXPECTED = {
    "internal/plugin": ("TestLastLoadedIsTheListsOwn",),
    "internal/cli": (
        "TestOneShotCommandsStartNoPluginHost", "TestPluginListAsksNoSignIn",
        "TestPluginLoginToAnAccount", "TestPluginLoginTakesTheLapseOff",
        "TestPluginLoginReadsUsageAfresh",
    ),
    "internal/provider": (
        "TestCodexSignKeepsTheClientsName",
        "TestClaudeSignInRequiredDoesNotBlameTemporaryFailures",
        "TestClaudeCodeSignInLostByKind", "TestAgyRefreshTellsItIsAsked",
    ),
    "internal/gateway": (
        "TestCodexAppTurnSaysTheAppOnEveryAccount",
        "TestClaudeAuthFailureFallsBackWithoutRetryingTheLogin",
        "TestClaudeAllRefusedSaysSignInAgain",
        "TestClaudeCodeNotLoggedInIsNotAskedAgain",
        "TestClaudeCodeTemporaryAuthErrorIsAskedAgain",
        "TestSignInWordsFromAnotherVendorRest",
        "TestPluginToldUsageBooksEachCallOnce",
        "TestPluginToldUsageWithoutMarksBooksAsTold", "TestEstimatedCacheComesOff",
    ),
}
CHILDREN = {
    "TestClaudeCodeNotLoggedInIsNotAskedAgain": (
        "Not_logged_in_·_Please_run_/login", "Login_expired_·_Please_run_/login",
        "Words_a_later_Claude_Code_says_of_a_sign-in",
    ),
    "TestSignInWordsFromAnotherVendorRest": (
        "OAuth_access_token_has_been_revoked", "Not_logged_in_·_Please_run_/login",
    ),
    "TestPluginToldUsageBooksEachCallOnce": (
        "Claude_Code,_whole", "Claude_Code,_streamed",
        "translated_for_a_Chat_client", "translated,_streamed",
    ),
}
PREFIX = "github.com/yetone/magpie/"


def event(action, package, test=None):
    value = {"Time": "2026-12-03T00:00:00.000000000Z", "Action": action, "Package": package}
    if test is not None:
        value["Test"] = test
    return value


def valid_events():
    rows = []
    for short, names in EXPECTED.items():
        package = PREFIX + short
        rows.append(event("start", package))
        for name in names:
            rows.append(event("run", package, name))
            for child in CHILDREN.get(name, ()):
                rows.append(event("run", package, name + "/" + child))
                rows.append(event("pass", package, name + "/" + child))
            rows.append(event("pass", package, name))
        rows.append(event("pass", package))
    return rows


class AuthUsageCheckerTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="magpie-auth-json-")
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "tests.jsonl"

    def check(self, rows):
        self.path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        return checker.check(self.path)

    def test_complete_frozen_trace_passes_with_nested_slashes(self):
        result = self.check(valid_events())
        self.assertTrue(result["passed"])
        self.assertEqual(result["required_top_level_tests"], 19)
        self.assertEqual(result["required_packages"], 4)
        self.assertEqual(result["test_pass_events"], 28)
        self.assertEqual(result["child_pass_events"], 9)
        self.assertEqual(result["skipped_selected_tests"], 0)

    def test_selector_and_manifest_keep_the_reviewed_contract(self):
        required = {(PREFIX + package, name) for package, names in EXPECTED.items() for name in names}
        self.assertEqual(checker.required_tests(), required)
        self.assertEqual(len(required), 19)
        for _, name in required:
            self.assertIsNotNone(re.fullmatch(checker.selector(), name))
            self.assertIsNone(re.fullmatch(checker.selector(), name + "Extra"))
        self.assertEqual(checker.manifest()["tree"], "dcf7117cb0030184fff35c359f2bb70d77789f74")
        self.assertEqual(checker.manifest()["bun_version"], "1.4.2")

    def test_missing_top_level_is_rejected_even_with_package_pass(self):
        rows = [r for r in valid_events() if r.get("Test") != "TestLastLoadedIsTheListsOwn"]
        with self.assertRaisesRegex(ValueError, "missing or duplicate run/pass"):
            self.check(rows)

    def test_top_level_or_child_skip_and_fail_are_rejected(self):
        for child in (False, True):
            for action in ("skip", "fail"):
                with self.subTest(child=child, action=action):
                    rows = valid_events()
                    row = next(r for r in rows if r["Action"] == "pass" and
                               isinstance(r.get("Test"), str) and ("/" in r["Test"]) == child)
                    row["Action"] = action
                    with self.assertRaisesRegex(ValueError, action):
                        self.check(rows)

    def test_missing_child_is_rejected_even_when_every_top_passes(self):
        rows = valid_events()
        name = next(r["Test"] for r in rows if "/" in r.get("Test", ""))
        with self.assertRaisesRegex(ValueError, "child pass count"):
            self.check([r for r in rows if r.get("Test") != name])

    def test_missing_or_failed_or_skipped_package_is_rejected(self):
        for action in (None, "fail", "skip"):
            with self.subTest(action=action):
                rows = valid_events()
                index = next(i for i, r in enumerate(rows) if r["Action"] == "pass" and "Test" not in r)
                if action is None:
                    rows.pop(index)
                else:
                    rows[index]["Action"] = action
                with self.assertRaises(ValueError):
                    self.check(rows)

    def test_test_pass_requires_a_prior_run(self):
        rows = valid_events()
        rows.remove(next(r for r in rows if r["Action"] == "run"))
        with self.assertRaisesRegex(ValueError, "pass without one prior run"):
            self.check(rows)

    def test_duplicate_top_level_and_package_results_are_rejected(self):
        rows = valid_events()
        for selected in (next(r for r in rows if r["Action"] == "pass" and "Test" in r),
                         next(r for r in rows if r["Action"] == "pass" and "Test" not in r)):
            with self.subTest(test=selected.get("Test")):
                modified = copy.deepcopy(rows)
                modified.insert(modified.index(selected) + 1, copy.deepcopy(selected))
                with self.assertRaisesRegex(ValueError, "duplicate"):
                    self.check(modified)

    def test_test_run_before_package_start_is_rejected(self):
        rows = valid_events()
        rows[0], rows[1] = rows[1], rows[0]
        with self.assertRaisesRegex(ValueError, "late run"):
            self.check(rows)

    def test_duplicate_run_and_run_after_pass_are_rejected(self):
        for after_pass in (False, True):
            with self.subTest(after_pass=after_pass):
                rows = valid_events()
                run = next(r for r in rows if r["Action"] == "run")
                anchor = next(r for r in rows if r["Action"] == ("pass" if after_pass else "run")
                              and r.get("Test") == run["Test"])
                rows.insert(rows.index(anchor) + 1, copy.deepcopy(run))
                with self.assertRaisesRegex(ValueError, "duplicate or late run"):
                    self.check(rows)

    def test_observed_child_run_requires_a_pass(self):
        rows = valid_events()
        child = next(r for r in rows if r["Action"] == "pass" and "/" in r.get("Test", ""))
        rows.remove(child)
        with self.assertRaisesRegex(ValueError, "missing or duplicate run/pass"):
            self.check(rows)

    def test_extra_test_or_package_is_rejected(self):
        for row in (event("run", PREFIX + "internal/plugin", "TestUnexpected"),
                    event("start", PREFIX + "internal/other")):
            with self.subTest(row=row):
                with self.assertRaisesRegex(ValueError, "unexpected"):
                    self.check(valid_events() + [row])

    def test_build_failure_is_rejected_even_after_all_test_passes(self):
        rows = valid_events() + [{"Action": "build-fail", "ImportPath": "example.invalid/dependency"}]
        with self.assertRaisesRegex(ValueError, "build-fail"):
            self.check(rows)

    def test_empty_and_malformed_logs_are_rejected(self):
        for text in ("", "not JSON\n", "[]\n", '{"Action":17}\n',
                     '{"Action":"run","Package":[],"Test":"TestX"}\n'):
            with self.subTest(text=text):
                self.path.write_text(text, encoding="utf-8")
                with self.assertRaises(ValueError):
                    checker.check(self.path)


if __name__ == "__main__":
    unittest.main()
