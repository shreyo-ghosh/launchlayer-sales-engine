import unittest
from datetime import datetime,timezone
from registry_review import registry_metrics
class RegistryReviewTest(unittest.TestCase):
    def test_fresh_and_unknown(self):
        at=datetime(2026,12,8,12,tzinfo=timezone.utc)
        self.assertIsNone(registry_metrics({},0,at)["count"])
        row={"state":"REVIEW_REQUIRED","permission":"UNKNOWN","observed_at":"2026-12-08T10:00:00Z"}
        r=registry_metrics({"a":row},1,at)
        self.assertEqual(r["fresh"],1)
        self.assertFalse(r["permission_inferred"])
