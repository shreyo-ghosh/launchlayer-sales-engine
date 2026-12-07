import json
import importlib.util
from pathlib import Path
import tempfile
import unittest
from datetime import datetime,timedelta
from unittest.mock import patch
import chat

NOW=datetime.fromisoformat("2026-12-08T09:00:00+05:30")
DAY=NOW.date().isoformat()

class Table:
    def __init__(self): self.rows={}
    def get_item(self,Key,**kw): return {"Item":self.rows[Key["pk"]]} if Key["pk"] in self.rows else {}
    def plan(self,day):
        plan={"day":day,"updated":NOW.isoformat(),"tasks":[{"stage":s,"owner":o,"assignment_id":day+":"+s,"status":"WAITING","overdue":False} for s,o in chat.STAGES]}
        self.store(plan);return plan
    def store(self,plan): self.rows["nickfury#plan#"+plan["day"]]={"data":json.dumps(plan)}
    def result(self,plan,index,payload,hashkey,value):
        t=plan["tasks"][index]
        e={hashkey:chat.fingerprint(value)}
        t.update(status="COMPLETE",result={"status":"COMPLETE","stage":t["stage"],"producer":t["owner"],"assignment_id":t["assignment_id"],"evidence":e,"evidence_sha256":chat.fingerprint(e),payload:value})
        self.store(plan)

def vision():
    return {"observed_at":"2026-12-07T17:30:00+05:30","ledger_state":"OBSERVED","campaigns":[],"metrics":[],"coverage":{"HubSpot":{"state":"OBSERVED","closed_won_deals":2,"matched_wins":1,"attributed_deal_value":{"INR":"5000.00","USD":"10"}},"Calendly":{"state":"UNAVAILABLE"}}}

class ExecutiveTests(unittest.TestCase):
    def test_latest_dated_vision_without_invented_metrics(self):
        t=Table();t.plan(DAY);p=t.plan("2026-12-07")
        t.result(p,7,"report","report_reference",vision())
        report=chat.executive_snapshot(t,NOW)
        self.assertEqual(report["workflow"]["complete"],0)
        self.assertEqual(report["vision"]["day"],"2026-12-07")
        self.assertIsNone(report["vision"]["matched_bookings"])
        answer=chat.executive_answer("What are my sales figures?",report)
        self.assertIn("2026-12-07",answer)
        self.assertIn("INR 5000.00, USD 10",answer)
        self.assertIn("Cash received and qualified leads are unknown",answer)
    def test_missing_plan_unknown(self):
        report=chat.executive_snapshot(Table(),NOW)
        self.assertEqual(report["status"],"NOT_RUN")
        self.assertIsNone(report["workflow"])
        self.assertIn("unknown, not zero",chat.executive_answer("daily briefing",report))
    def test_tampered_vision_never_used(self):
        t=Table();p=t.plan(DAY);t.result(p,7,"report","report_reference",vision())
        p["tasks"][7]["result"]["report"]["coverage"]["HubSpot"]["closed_won_deals"]=999
        t.store(p)
        self.assertIsNone(chat.executive_snapshot(t,NOW)["vision"])
    def test_drafts_not_exported_to_model_context(self):
        t=Table();p=t.plan(DAY);t.result(p,2,"drafts","draft_fingerprint",[{"channel":"LinkedIn","copy":"private draft full text"}])
        report=chat.executive_snapshot(t,NOW)
        self.assertEqual(report["drafts"]["count"],1)
        self.assertNotIn("private draft full text",json.dumps(report))
    def test_unknown_revenue_not_legacy_fallback(self):
        report={"day":DAY,"vision":None}
        self.assertIn("unknown, not zero",chat.executive_answer("show me my sales numbers",report))
        self.assertIsNone(chat.executive_answer("write a sales strategy",report))
    def test_owner_authorization_is_still_required(self):
        event={"requestContext":{"http":{"method":"POST"}},"body":json.dumps({"action":"friday_executive_preview"})}
        result=chat.handler(event,None)
        self.assertEqual(result["statusCode"],403)
    def test_identity_separated_from_workflow(self):
        t=Table();p=t.plan(DAY);p["tasks"][0]["owner"]="wrong";t.store(p)
        with self.assertRaises(ValueError):chat.executive_snapshot(t,NOW)

class ReleaseGuardTests(unittest.TestCase):
    def setUp(self):
        path=Path(__file__).resolve().parents[1]/"bootstrap"/"deploy_friday_next.py"
        spec=importlib.util.spec_from_file_location("friday_release",path)
        self.release=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.release)
    def test_temporary_identity_override(self):
        with tempfile.TemporaryDirectory() as directory,patch.object(self.release,"MODULE",Path(directory)):
            path=Path(directory)/"executive_release_override.tf"
            with self.release.preserve_identity():
                content=path.read_text()
                self.assertIn("ignore_changes = [provider_details]",content)
                self.assertIn("ignore_changes = [filename, source_code_hash]",content)
            self.assertFalse(path.exists())
    def test_code_only_guard(self):
        before={"source_code_hash":"old","handler":"chat.handler","architectures":["arm64"],"environment":[{"variables":{"CLIENT_ID":"fixed"}}]}
        after={**before,"source_code_hash":"new","architectures":None}
        self.release.assert_code_only({"before":before,"after":after,"after_unknown":{"architectures":True}})
        with self.assertRaises(SystemExit):
            self.release.assert_code_only({"before":before,"after":{**after,"handler":"wrong"},"after_unknown":{"architectures":True}})
        with self.assertRaises(SystemExit):
            self.release.assert_code_only({"before":before,"after":{**before,"architectures":["x86_64"]},"after_unknown":{}})
        with self.assertRaises(SystemExit):
            self.release.assert_code_only({"before":before,"after":{**before,"environment":None},"after_unknown":{"environment":True}})

if __name__=="__main__":
    unittest.main()
