# Oracle imports the submitted module after installing the workspace path.
# ruff: noqa: E402
import sys
import unittest
from pathlib import Path

workspace = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(workspace))
import catalog
import normalization


class Acceptance(unittest.TestCase):
    def test_lookup_contract(self):
        rows = [
            {"key": " Alpha ", "value": 3},
            {"key": "alpha", "value": 9},
            {"key": "Straße", "value": 4},
        ]
        self.assertEqual(catalog.lookup(rows, "ALPHA"), 3)
        self.assertEqual(catalog.lookup(rows, " STRASSE "), 4)
        self.assertIsNone(catalog.lookup(rows, "absent"))
        self.assertEqual(rows[0], {"key": " Alpha ", "value": 3})

    def test_missing_and_unrelated_behavior(self):
        for key in (None, "", "  ", 4):
            self.assertIsNone(catalog.lookup([], key))
        self.assertEqual(normalization.normalize_label(" Alpha "), "Alpha")


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]])
