import unittest

from solution import load_settings


class PublicCheck(unittest.TestCase):
    def test_default(self):
        self.assertEqual(load_settings({}), {"attempts": 3})
