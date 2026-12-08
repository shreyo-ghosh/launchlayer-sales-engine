import unittest
from r5_operator import connect,run_private,ROOT
class OperatorTest(unittest.TestCase):
    def test_invalid_owner_and_output(self):
        with self.assertRaises(ValueError): connect("invalid")
        with self.assertRaises(ValueError): run_private(ROOT/"bad.json",lambda: {})
