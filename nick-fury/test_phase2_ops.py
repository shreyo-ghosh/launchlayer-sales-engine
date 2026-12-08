import unittest
from datetime import datetime,timedelta
import black_widow as b
import spiderman as s
import manager as m
import vision as v
from test_spiderman import raw,fixture,DAY,BEGIN,DONE
import json

NOW=datetime.fromisoformat("2026-12-08T09:00:00+05:30")
class OpsTests(unittest.TestCase):
    def test_tender_active_relevant_only(self):
        row={"id":"012345-2026","tag":["tender"],"date":NOW.isoformat(),"tender":{"status":"active","title":"AWS migration services","description":"Cloud infrastructure implementation","tenderPeriod":{"endDate":(NOW+timedelta(days=5)).isoformat()}}}
        r=b.discover_buyers(NOW,lambda *args:[],lambda now:([row],True))
        self.assertEqual(r["procurement_coverage"],"PARTIAL")
        self.assertEqual(len(r["procurement_candidates"]),1)
        self.assertEqual(r["candidates"],[])
        row["tender"]["status"]="complete"
        self.assertIsNone(b.tender_candidate(row,NOW))
    def test_tender_unavailable(self):
        def fail(now):raise OSError()
        r=b.discover_buyers(NOW,lambda *args:[],fail)
        self.assertEqual(r["procurement_coverage"],"UNAVAILABLE")
    def test_spider_reorder_and_diagnostic(self):
        arr=json.loads(raw())
        self.assertEqual([x["channel"] for x in s.validate(json.dumps(arr[::-1]),"Would a review help?")],list(s.CHANNELS))
        table,plan=fixture()
        result=s.run(table,DAY,BEGIN,lambda _: "bad json",True,lambda:DONE)
        self.assertEqual(result["failure_stage"],"draft_validation")
        history=m.diagnostics(table,BEGIN)
        self.assertTrue(any(d.get("failure_stage")=="draft_validation" for d in history))
    def test_vision_discovery_not_conversions(self):
        plan={"tasks":[],"buyer_summary":{"observed_at":NOW.isoformat(),"public_requests":2,"public_tenders":1,"source_coverage":"PARTIAL","qualified_leads":None}}
        r=v.report_for(plan,[],"OBSERVED",NOW,{})
        self.assertEqual(r["buyer_discovery"]["public_requests"],2)
        self.assertIsNone(r["buyer_discovery"]["qualified_leads"])
        self.assertEqual(r["buyer_discovery"]["conversion_attribution"],"NOT_ESTABLISHED")

    def test_channel_projection_never_approves(self):
        plan={"tasks":[],"day":DAY}
        r=m.channel_readiness(plan)
        self.assertTrue(all(x["technical_review"]=="UNVERIFIED" and x["approval"]=="GLOBAL_GATE_UNCHANGED" for x in r["channels"].values()))
        self.assertFalse(m.revision_readiness(plan)["automatic_revision_enabled"])
