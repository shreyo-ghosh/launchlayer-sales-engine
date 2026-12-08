import unittest
from datetime import datetime,timezone
from types import SimpleNamespace
from live_business_review import observations
class ReviewEvidenceTest(unittest.TestCase):
    def test_no_evidence_not_zero(self):
        table=SimpleNamespace(get_item=lambda **kwargs:{})
        crm=SimpleNamespace(read=lambda:({},0))
        r=observations(table,crm,"user#synthetic",datetime(2026,12,8,12,tzinfo=timezone.utc))
        self.assertIsNone(r["metrics"]["candidates"]["count"])
        self.assertNotIn("won_deals",r["metrics"])
        self.assertEqual(r["slots"]["19:00"],"NOT_OBSERVED")
        self.assertEqual(r["advisory"]["independent_closures"],0)
