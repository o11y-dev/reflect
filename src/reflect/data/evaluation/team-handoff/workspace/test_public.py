import unittest

from events import make_event


class PublicCheck(unittest.TestCase):
    def test_project_id_convention(self):
        self.assertEqual(make_event("Ready! Now", 2)["id"], "ready-now")
