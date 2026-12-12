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
    def test_chunk_boundaries(self):
        self.assertEqual(solution.chunks(iter(range(5)), 2), [[0, 1], [2, 3], [4]])
        self.assertEqual(solution.chunks([], 3), [])
        self.assertEqual(solution.chunks("abc", 2), [["a", "b"], ["c"]])
        original = [1, 2, 3]
        self.assertEqual(solution.chunks(original, 8), [[1, 2, 3]])
        self.assertEqual(original, [1, 2, 3])

    def test_rejects_invalid_sizes(self):
        for value in (0, -1, True, False, 1.5, None, "2"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                solution.chunks([1], value)


if __name__ == "__main__":
    result = unittest.main(argv=[sys.argv[0]], exit=False).result
    passed = result.testsRun > 0 and result.wasSuccessful()
    if len(sys.argv) > 2:
        Path(sys.argv[2]).write_text(json.dumps({"passed": passed, "tests_run": result.testsRun}))
    raise SystemExit(0 if passed else 1)
