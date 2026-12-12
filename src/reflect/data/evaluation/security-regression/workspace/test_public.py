import tempfile
import unittest

from solution import safe_child


class PublicCheck(unittest.TestCase):
    def test_escape(self):
        with tempfile.TemporaryDirectory() as root, self.assertRaises(ValueError):
            safe_child(root, "../outside")
