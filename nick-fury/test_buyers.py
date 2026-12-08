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
    def test_public_priority_not_qualification(self):
        r=collect(NOW)["candidates"][0]["priority"]
        self.assertEqual(r["score"],65)
        self.assertIsNone(r["factors"]["decision_maker"])
        self.assertIsNone(r["factors"]["company_verified"])
    def test_reject_old_seller_and_parent_only(self):
        for row in [hit(1,"I offer AWS consulting and am looking for work"),hit(2,"We need an AWS contractor",age=8*86400),{**hit(3,"Nice work"),"story_title":"We need an AWS contractor"}]:
            self.assertIsNone(b.intent_candidate(row,NOW,"comment"))
    def test_live_audit_regressions(self):
        # Synthetic paraphrases of audit failure patterns, not prospect records.
        examples=[
            "AWS and Rails. Looking for senior IC work on a product team.",
            "Graduating 2028, looking for a remote paid internship or contractor role using AWS.",
            "I'm looking for full-stack engineer roles, full-time or contract. AWS.",
            "Kubernetes. Looking for remote full-time or contract roles in system administration.",
            "AWS. Looking for a remote contract or full-time role in a product team.",
            "Looking for: Senior Platform and SRE roles, consulting or contract.",
            "I'm looking for a fast-moving team to join. Open to contract work. AWS.",
            "I'm looking for fractional work or a part-time CTO role. AWS infrastructure.",
            "Looking for remote Java backend or DevOps roles. Contract or EOR.",
            "Looking for: backend, cloud or AI automation work with a product team.",
            "Looking for junior data engineer roles. Terraform and Kubernetes. Freelance preferred.",
            "AWS. Looking for remote contract or full-time roles in infrastructure.",
            "Looking for a senior backend role. B2B contract or full-time. Available from Monday.",
            "AWS, looking for remote DevOps, SRE or platform roles.",
            "I'm looking for somewhere I can stay and grow long term. AWS contractor experience.",
            "We're looking for engineers who want to join our team. SRE consulting experience preferred.",
            "Looking for project work only. Not seeking full-time employment. Technologies: AWS."
        ]
        for i,body in enumerate(examples,1):
            with self.subTest(body=body):
                self.assertIsNone(b.intent_candidate(hit(i,body),NOW,"comment"))
    def test_procurement_positive_and_negative_context(self):
        for i,body in enumerate([
            "We need an AWS consultant to review our cloud infrastructure.",
            "We are looking for a Kubernetes contractor to fix a deployment issue.",
            "Can anyone recommend a FinOps consultancy for an assessment?",
            "Our team requires a Terraform implementation partner.",
            "I'm seeking a DevOps freelancer for a paid migration project."
        ],1):
            with self.subTest(body=body):
                result=b.intent_candidate(hit(i,body),NOW,"comment")
                self.assertIsNotNone(result)
                self.assertEqual(result["classifier"],b.BUYER_CLASSIFIER)
        for body in [
            "We need advice. I used to be an AWS consultant.",
            "We need a designer. Terraform contractor experience is irrelevant.",
            "We are looking for a full-time AWS consultant.",
            "We no longer need an AWS consultant.",
            "We need a contractor. AWS is a different subject.",
            "Looking for AWS consulting work.",
            "We provide AWS consulting. We need a Kubernetes contractor."
        ]:
            with self.subTest(body=body):
                self.assertIsNone(b.intent_candidate(hit(9,body),NOW,"comment"))
        row={**hit(10,"We need an AWS consultant."),"story_title":"Ask HN: Who wants to be hired?"}
        self.assertIsNone(b.intent_candidate(row,NOW,"comment"))
    def test_legacy_queue_is_excluded(self):
        table=Table()
        table.rows["phase2#sales#hn-101"]={"status":"DRAFT","fingerprint":"old","data":"{}"}
        table.rows["nickfury#buyers#"+DAY]={"data":"{}"}
        with patch.object(s,"now",lambda:NOW):
            self.assertEqual(s.prepare(table,DAY)["status"],"NO_OBSERVED_BUYER_REPORT")
            with self.assertRaises(LookupError):
                s.review(table,"hn-101")
        self.assertEqual(table.rows["phase2#sales#hn-101"]["status"],"DRAFT")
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
        row=table.rows["nickfury#buyers#"+DAY+"#v2"]
        data=json.loads(row["data"]);data["report"]["candidates"][0]["topic"]="AWS";row["data"]=json.dumps(data)
        with patch.object(s,"now",lambda:NOW),self.assertRaises(ValueError):
            s.prepare(table,DAY)

if __name__=="__main__":unittest.main()
