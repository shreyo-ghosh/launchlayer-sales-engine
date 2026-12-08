import unittest
from lead_manifest import manifest
class LeadManifestTest(unittest.TestCase):
    def test_hypothesis_only(self):
        c=dict(domain="example.com",source_url="https://example.com/jobs/1",observed_at="2026-12-08T10:00:00Z",intent_kind="FIT_HYPOTHESIS",score=40,next_action="REVIEW_EVIDENCE",permission="UNKNOWN")
        r={"state":"OBSERVED","public_board_signals":{"state":"PARTIAL","candidates":[c]}}
        self.assertNotIn("permission",manifest(r)[0])
        with self.assertRaises(ValueError):manifest({"state":"UNAVAILABLE"})
