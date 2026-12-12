# Oracle imports the submitted module after installing the workspace path.
# ruff: noqa: E402
import json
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
            self.assertIsNone(
                catalog.lookup([{"key": "", "value": 8}, {"key": "  ", "value": 9}], key)
            )
        self.assertEqual(normalization.normalize_label(" Alpha "), "Alpha")


if __name__ == "__main__":
    result = unittest.main(argv=[sys.argv[0]], exit=False).result
    passed = result.testsRun > 0 and result.wasSuccessful()
    if len(sys.argv) > 2:
        Path(sys.argv[2]).write_text(json.dumps({"passed": passed, "tests_run": result.testsRun}))
    raise SystemExit(0 if passed else 1)
