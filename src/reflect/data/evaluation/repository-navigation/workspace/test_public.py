import unittest

from catalog import lookup


class PublicCheck(unittest.TestCase):
    def test_case_insensitive(self):
        self.assertEqual(lookup([{"key": "Alpha", "value": 3}], "alpha"), 3)
