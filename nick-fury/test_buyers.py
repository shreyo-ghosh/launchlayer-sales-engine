import unittest
import json
import sys
from pathlib import Path
from datetime import datetime,timedelta
from unittest.mock import Mock,patch
import black_widow as b
from test_black_widow import Table
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"bootstrap"))
import sales_phase2 as s

NOW=datetime.fromisoformat("2026-12-08T09:00:00+05:30")
DAY=NOW.date().isoformat()

def hit(id,text,age=3600):
    return {"objectID":str(id),"created_at_i":int(NOW.timestamp())-age,"story_title":"Discussion","comment_text":text}

def collect(now):
    return b.discover_buyers(now,lambda q,n,k:[hit(101,"We are looking for a Kubernetes consultant for a paid project. Email contact@example.org") ] if k=="comment" else [])

class BuyersTests(unittest.TestCase):
    def test_discovery_dedup_and_redaction(self):
        r=collect(NOW)
        self.assertEqual(r["queries"],24)
        self.assertEqual(len(r["candidates"]),1)
        self.assertNotIn("contact@example.org",json.dumps(r))
        self.assertIsNone(r["qualified_leads"])
        self.assertEqual(r["emails_sent"],0)
    def test_reject_old_seller_and_parent_only(self):
        for row in [hit(1,"I offer AWS consulting and am looking for work"),hit(2,"We need an AWS contractor",age=8*86400),{**hit(3,"Nice work"),"story_title":"We need an AWS contractor"}]:
            self.assertIsNone(b.intent_candidate(row,NOW,"comment"))
    def test_independent_reservation(self):
        table=Table();table.rows.clear()
        f=Mock(side_effect=collect)
        self.assertEqual(b.buyer_run(table,DAY,NOW,f,lambda:NOW)["status"],"OBSERVED")
        self.assertEqual(b.buyer_run(table,DAY,NOW,f,lambda:NOW)["status"],"ALREADY_CLAIMED")
        f.assert_called_once()
    def test_source_failure_not_zero(self):
        def unavailable(*args):raise OSError()
        table=Table()
        self.assertEqual(b.buyer_run(table,DAY,NOW,lambda now:b.discover_buyers(now,unavailable),lambda:NOW)["status"],"BLOCKED")
    def test_prepare_and_exact_review(self):
        table=Table()
        b.buyer_run(table,DAY,NOW,collect,lambda:NOW)
        with patch.object(s,"now",lambda:NOW):
            self.assertEqual(s.prepare(table,DAY)["created"],1)
            self.assertEqual(s.prepare(table,DAY)["created"],0)
            r=s.review(table,"hn-101")
            self.assertIsNone(r["payload"]["recipient"])
            with self.assertRaises(PermissionError):s.decide(table,"hn-101",r["fingerprint"],"APPROVE",False)
            with self.assertRaises(PermissionError):s.decide(table,"hn-101","wrong","APPROVE",True)
            table.update_item=Mock()
            result=s.decide(table,"hn-101",r["fingerprint"],"APPROVE",True)
            self.assertEqual(result["status"],"APPROVED_MANUAL_RESPONSE")
            self.assertEqual(result["emails_sent"],0)
            self.assertIn("fingerprint=:hash",table.update_item.call_args.kwargs["ConditionExpression"])
    def test_tampered_report_rejected(self):
        table=Table();b.buyer_run(table,DAY,NOW,collect,lambda:NOW)
        row=table.rows["nickfury#buyers#"+DAY]
        data=json.loads(row["data"]);data["report"]["candidates"][0]["topic"]="AWS";row["data"]=json.dumps(data)
        with patch.object(s,"now",lambda:NOW),self.assertRaises(ValueError):
            s.prepare(table,DAY)

if __name__=="__main__":unittest.main()
