import unittest

from solution import dedupe


class PublicCheck(unittest.TestCase):
    def test_stable(self):
        self.assertEqual(dedupe([2, 1, 2, 3, 1]), [2, 1, 3])
