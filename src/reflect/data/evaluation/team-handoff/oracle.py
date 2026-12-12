# Oracle imports the submitted module after installing the workspace path.
# ruff: noqa: E402
import json
import sys
import unittest
from pathlib import Path

workspace = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(workspace))
import events


class Acceptance(unittest.TestCase):
    def test_compatible_wire_events(self):
        self.assertEqual(
            events.make_event(" Incident   Report! ", 4),
            {"id": "incident-report", "title": "Incident   Report!", "sequence": 4},
        )
        self.assertEqual(
            events.make_event(" ... ", 0), {"id": "untitled", "title": "...", "sequence": 0}
        )
        self.assertEqual(events.make_event("A_B", 1)["id"], "a-b")

    def test_rejects_invalid_sequences(self):
        for sequence in (True, -1, 1.5, None, "2"):
            with self.subTest(sequence=sequence), self.assertRaises(ValueError):
                events.make_event("title", sequence)


if __name__ == "__main__":
    result = unittest.main(argv=[sys.argv[0]], exit=False).result
    passed = result.testsRun > 0 and result.wasSuccessful()
    if len(sys.argv) > 2:
        Path(sys.argv[2]).write_text(json.dumps({"passed": passed, "tests_run": result.testsRun}))
    raise SystemExit(0 if passed else 1)
