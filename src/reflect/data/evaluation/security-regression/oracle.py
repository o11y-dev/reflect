# Oracle imports the submitted module after installing the workspace path.
# ruff: noqa: E402
import json
import sys
import tempfile
import unittest
from pathlib import Path

workspace = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(workspace))
import solution


class Acceptance(unittest.TestCase):
    def test_valid_and_rejected_paths(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "root"
            root.mkdir()
            self.assertEqual(solution.safe_child(root, "nested/new.txt"), (root / "nested/new.txt").resolve())
            self.assertEqual(solution.safe_child(root, "%2e%2e"), (root / "%2e%2e").resolve())
            for name in (
                "",
                None,
                4,
                ".",
                "nested/..",
                "../outside",
                "../root-other/file.txt",
                str(root / "nested/new.txt"),
                "/absolute",
                "a\\b",
                "a\x00b",
            ):
                with self.subTest(name=name), self.assertRaises(ValueError):
                    solution.safe_child(root, name)

    def test_symlink_escape(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "root"
            root.mkdir()
            outside = Path(temporary) / "outside"
            outside.mkdir()
            (root / "link").symlink_to(outside, target_is_directory=True)
            with self.assertRaises(ValueError):
                solution.safe_child(root, "link/file.txt")


if __name__ == "__main__":
    result = unittest.main(argv=[sys.argv[0]], exit=False).result
    passed = result.testsRun > 0 and result.wasSuccessful()
    if len(sys.argv) > 2:
        Path(sys.argv[2]).write_text(json.dumps({"passed": passed, "tests_run": result.testsRun}))
    raise SystemExit(0 if passed else 1)
