import unittest
from datetime import datetime,timezone,timedelta
from native_sales_tick import buyer_proposals
class BuyerProposalsTest(unittest.TestCase):
    def test_partial_never_zero(self):
        now=datetime(2026,12,8,12,tzinfo=timezone.utc)
        self.assertIsNone(buyer_proposals(None,now)["candidate_count"])
        row={"url":"https://news.ycombinator.com/item?id=123","topic":"AWS","posted":now.isoformat(),"state":"REVIEW_REQUIRED"}
        report={"coverage":{"one":"OK","two":"UNAVAILABLE"},"procurement_coverage":"PARTIAL","candidates":[row,row],"procurement_candidates":[]}
        r=buyer_proposals(report,now)
        self.assertEqual(r["state"],"PARTIAL");self.assertIsNone(r["candidate_count"]);self.assertEqual(len(r["items"]),1)
        self.assertFalse(r["send_authorized"])
        report.update(coverage={"one":"OK"},procurement_coverage="OBSERVED")
        self.assertEqual(buyer_proposals(report,now)["candidate_count"],1)
        report["candidates"]=[dict(row,url="https://evil.example/")]
        self.assertIsNone(buyer_proposals(report,now)["candidate_count"])
