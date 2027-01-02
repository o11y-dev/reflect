# Oracle imports the submitted module after installing the workspace path.
# ruff: noqa: E402
import json
import sys
import unittest
from pathlib import Path

workspace = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(workspace))
import solution


class Acceptance(unittest.TestCase):
    def test_stable_deduplication(self):
        self.assertEqual(solution.dedupe([2, 1, 2, 3, 1]), [2, 1, 3])
        self.assertEqual(solution.dedupe(iter(["b", "a", "b"])), ["b", "a"])
        self.assertEqual(solution.dedupe([]), [])
        self.assertEqual(solution.dedupe([None, False, True, None, 0, 1]), [None, False, True])


if __name__ == "__main__":
    result = unittest.main(argv=[sys.argv[0]], exit=False).result
    passed = result.testsRun > 0 and result.wasSuccessful()
    if len(sys.argv) > 2:
        Path(sys.argv[2]).write_text(json.dumps({"passed": passed, "tests_run": result.testsRun}))
    raise SystemExit(0 if passed else 1)
