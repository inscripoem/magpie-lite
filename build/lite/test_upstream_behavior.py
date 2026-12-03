import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import upstream_behavior as behavior


class TestUpstreamBehaviorEvents(unittest.TestCase):
    def test_requires_every_selected_test_and_rejects_skipped_subtests(self):
        events = [{"Action": "pass", "Package": behavior.PREFIX + package, "Test": name}
                  for package, names in behavior.TESTS.items() for name in names]
        packages = [{"Action": "pass", "Package": behavior.PREFIX + package} for package in behavior.TESTS]
        with TemporaryDirectory() as temp:
            path = Path(temp) / "tests.jsonl"
            def write(rows):
                path.write_text("".join(json.dumps(row) + "\n" for row in rows))
            write(events + packages)
            self.assertEqual(behavior.check(path)["required_top_level_tests"], len(events))
            write(events[:-1] + packages)
            with self.assertRaisesRegex(ValueError, "no top-level pass"):
                behavior.check(path)
            write(events + packages + [{**events[0], "Action": "skip", "Test": events[0]["Test"] + "/child"}])
            with self.assertRaisesRegex(ValueError, "skip"):
                behavior.check(path)
            write(events + packages[:-1])
            with self.assertRaisesRegex(ValueError, "no package pass"):
                behavior.check(path)
            path.write_text("not JSON\n")
            with self.assertRaisesRegex(ValueError, "invalid Go test JSON"):
                behavior.check(path)


if __name__ == "__main__":
    unittest.main()
