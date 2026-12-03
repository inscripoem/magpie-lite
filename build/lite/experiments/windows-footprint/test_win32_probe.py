import time
import unittest
from unittest.mock import Mock, patch

from membership import EDGE, Process
from win32_probe import FixtureJob, Windows


class FixtureCleanup(unittest.TestCase):
    def fixture(self):
        profile = r"C:\Fixture\data\webview2"
        api = Mock(spec=Windows)
        api.snapshot.return_value = {2: (1, EDGE)}
        api.session_of.return_value = 1
        api.open_pid.return_value = 42
        api.clock.return_value = (200, 0)
        api.close = Mock()
        job = object.__new__(FixtureJob)
        job.api = api
        job.root = Process(1, 0, 100, 1, r"C:\Fixture\magpie.exe")
        job.profile = profile.lower()
        job.known = {}
        job.detached = {}
        return job, api

    def test_awaits_a_known_job_member_without_trying_to_terminate_it_again(self):
        job, api = self.fixture()
        child = Process(2, 1, 200, 1, EDGE)
        job.known[child.key] = child
        api.running.side_effect = [True, False]
        job.verify_no_detached_profile(time.monotonic() + 1)
        self.assertGreater(api.running.call_args.args[1], 0)
        api.args_of.assert_not_called()
        api.terminate_and_wait.assert_not_called()
        api.close.assert_called_once_with(42)

    def test_unknown_matching_browser_is_reported_after_cleanup(self):
        job, api = self.fixture()
        api.running.return_value = True
        api.args_of.return_value = (EDGE, "--user-data-dir=" + job.profile)
        deadline = time.monotonic() + 1
        with self.assertRaisesRegex(RuntimeError, "unobserved WebView2 processes"):
            job.verify_no_detached_profile(deadline)
        api.terminate_and_wait.assert_called_once_with(42, deadline, "detached WebView2 PID 2")

    def test_termination_error_requires_confirmed_process_exit(self):
        api = object.__new__(Windows)
        api.end_process = Mock(return_value=False)
        api.running = Mock(side_effect=[False, True])
        denied = PermissionError(5, "Access is denied")
        with patch("win32_probe.failure", return_value=denied):
            api.terminate_and_wait(42, time.monotonic() + 1, "detached child")
            with self.assertRaises(PermissionError):
                api.terminate_and_wait(42, time.monotonic() + 1, "live detached child")


if __name__ == "__main__":
    unittest.main()
