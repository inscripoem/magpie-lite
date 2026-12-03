import subprocess
import unittest
from unittest.mock import patch

from native_check import command, has_role, walk


class NativeReadTests(unittest.TestCase):
    def test_role_identity_does_not_depend_on_library_display_names(self):
        class Node:
            def getRole(self):
                return 43

            def getRoleName(self):
                return "button"

        self.assertTrue(has_role(Node(), 43))
        self.assertFalse(has_role(Node(), 79))

    def test_an_x_error_cannot_be_accepted_as_a_closed_window(self):
        with patch("native_check.subprocess.run", return_value=subprocess.CompletedProcess(
                ["xdotool"], 1, "", "Error: Can't open display")):
            with self.assertRaisesRegex(RuntimeError, "Can't open display"):
                command("xdotool", "search", no_match=True)

    def test_an_empty_successful_search_has_no_windows(self):
        with patch("native_check.subprocess.run", return_value=subprocess.CompletedProcess(
                ["xdotool"], 1, "", "")):
            self.assertEqual(command("xdotool", "search", no_match=True), "")

    def test_a_hidden_gtk_filler_can_contain_showing_web_content(self):
        class State:
            def __init__(self, showing):
                self.showing = showing

            def contains(self, flag):
                return self.showing

        class Node:
            def __init__(self, showing, *children):
                self.state, self.children = State(showing), children

            def getState(self):
                return self.state

            def __iter__(self):
                return iter(self.children)

        content = Node(True)
        filler = Node(False, content)
        self.assertIn(content, list(walk(filler)))


if __name__ == "__main__":
    unittest.main()
