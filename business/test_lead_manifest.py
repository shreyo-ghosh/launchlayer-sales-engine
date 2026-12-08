import unittest
from lead_manifest import manifest
class LeadManifestTest(unittest.TestCase):
    def test_hypothesis_only(self):
        c=dict(domain="example.com",source_url="https://example.com/jobs/1",observed_at="2026-12-08T10:00:00Z",intent_kind="FIT_HYPOTHESIS",score=40,next_action="REVIEW_EVIDENCE",permission="UNKNOWN")
        r={"state":"OBSERVED","public_board_signals":{"state":"PARTIAL","candidates":[c]}}
        self.assertNotIn("permission",manifest(r)[0])
        with self.assertRaises(ValueError):manifest({"state":"UNAVAILABLE"})
    def test_explicit_request_requires_owner_mapping(self):
        at="2026-12-08T11:00:00Z";url="https://news.ycombinator.com/item?id=123"
        r={"state":"OBSERVED","public_requests":{"state":"PARTIAL","items":[{"url":url,"posted":"2026-12-08T10:00:00Z","next_action":"VERIFY_PUBLIC_REQUEST"}]}}
        self.assertEqual(manifest(r),[])
        m={"domain":"example.com","source_url":url,"owner_verified":True,"verified_at":at}
        self.assertEqual(manifest(r,[m],at)[0]["intent_kind"],"EXPLICIT_REQUEST")
        with self.assertRaises(ValueError):manifest(r,[dict(m,owner_verified=False)],at)
        with self.assertRaises(ValueError):manifest(r,[dict(m,source_url="https://example.com/")],at)
