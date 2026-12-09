import unittest
from review import review
class ReviewTest(unittest.TestCase):
    def test_unknown_not_zero(self):
        r=review({"candidates":{"state":"OBSERVED","count":0}})
        self.assertEqual(r["findings"][0]["state"],"REVIEW_REQUIRED")
        self.assertEqual(r["findings"][1]["state"],"EVIDENCE_REQUIRED")
        self.assertEqual(r["independent_closures"],0)

    def test_budget_target_500_threshold(self):
        base={"candidates":{"state":"OBSERVED","count":1},"positive_replies":{"state":"OBSERVED","count":1},"qualified_meetings":{"state":"OBSERVED","count":1},"won_deals":{"state":"OBSERVED","count":1},"cost_coverage_verified":True}
        ok=review({**base,"project_cost_inr":"450.00"})
        self.assertEqual(ok["findings"],[])
        over=review({**base,"project_cost_inr":"500.01"})
        self.assertEqual(over["findings"][0]["id"],"THOR-BIZ-005")
        self.assertEqual(over["findings"][0]["state"],"REVIEW_REQUIRED")
