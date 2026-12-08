import unittest
from discovery import rank
class DiscoveryTest(unittest.TestCase):
    def test_dedup_and_permission(self):
        c=dict(domain="Example.COM",source_url="https://example.com/work",observed_at="2026-12-08T10:00:00Z",intent_kind="FIT_HYPOTHESIS",fit=30,intent=10,recency=15,value=15,access=10)
        out=rank([c,c],"2026-12-08T11:00:00Z")
        self.assertEqual(len(out),1)
        self.assertEqual(out[0]["permission"],"UNKNOWN")
        self.assertEqual(out[0]["score"],80)
        with self.assertRaises(ValueError): rank([dict(c,intent=30)],"2026-12-08T11:00:00Z")
