# Oracle imports the submitted module after installing the workspace path.
# ruff: noqa: E402
import sys
import unittest
from pathlib import Path

workspace = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(workspace))
import solution


class Acceptance(unittest.TestCase):
    def test_defaults_and_valid_values(self):
        self.assertEqual(solution.load_settings({}), {"attempts": 3})
        self.assertEqual(solution.load_settings({"attempts": " 4 "}), {"attempts": 4})
        self.assertEqual(solution.load_settings({"attempts": 2}), {"attempts": 2})

    def test_rejects_invalid_values(self):
        for value in (True, False, 0, -1, 1.5, "-2", "0", "oops", "", None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                solution.load_settings({"attempts": value})

    def test_does_not_mutate(self):
        original = {"attempts": "5", "unused": 7}
        self.assertEqual(solution.load_settings(original), {"attempts": 5})
        self.assertEqual(original, {"attempts": "5", "unused": 7})


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]])
