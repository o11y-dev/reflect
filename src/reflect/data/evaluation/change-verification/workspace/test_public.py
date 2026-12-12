import unittest

from solution import chunks


class PublicCheck(unittest.TestCase):
    def test_generator(self):
        self.assertEqual(chunks(iter(range(3)), 2), [[0, 1], [2]])
