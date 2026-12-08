import unittest
from conversion import qualification, proposal
class ConversionTest(unittest.TestCase):
    def test_quote(self):
        self.assertEqual(proposal("40000","30000","30")["state"],"REVIEW_REQUIRED")
        self.assertFalse(proposal("40000","20000","30")["send_authorized"])
        self.assertEqual(qualification({})["state"],"REVIEW_REQUIRED")
