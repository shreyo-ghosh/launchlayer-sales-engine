import unittest
from review import review
class ReviewTest(unittest.TestCase):
    def test_unknown_not_zero(self):
        r=review({"candidates":{"state":"OBSERVED","count":0}})
        self.assertEqual(r["findings"][0]["state"],"REVIEW_REQUIRED")
        self.assertEqual(r["findings"][1]["state"],"EVIDENCE_REQUIRED")
        self.assertEqual(r["independent_closures"],0)
