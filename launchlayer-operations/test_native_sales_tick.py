import json
import unittest
from unittest.mock import Mock,patch
from datetime import datetime,timezone
import native_sales_tick as t
NOW=datetime(2026,12,8,10,tzinfo=timezone.utc)
DAY="2026-12-08"
OWNER="user#synthetic"
class NativeTickTests(unittest.TestCase):
    def test_discovery_hash_and_freshness(self):
        table=Mock();report={"classifier":"strict-procurement-v2","observed_at":NOW.isoformat(),"candidates":[]}
        value={"day":DAY,"producer":"Black Widow","status":"OBSERVED","report":report,"report_sha256":t.o.fingerprint(report)}
        table.get_item.return_value={"Item":{"status":"OBSERVED","data":json.dumps(value)}}
        self.assertEqual(t.discovery(table,DAY,NOW),report)
        value["report_sha256"]="bad";table.get_item.return_value["Item"]["data"]=json.dumps(value)
        with self.assertRaises(ValueError):t.discovery(table,DAY,NOW)
    def test_intake_public_only_and_exact_dedupe(self):
        table=Mock();candidate={"url":"https://news.ycombinator.com/item?id=123","topic":"AWS","state":"REVIEW_REQUIRED","posted":NOW.isoformat()}
        with patch.object(t.d.friday,"sales_read",return_value=([],0)),patch.object(t.d.friday,"sales_suppressed",return_value=False),patch.object(t.d.friday,"sales_action",return_value={"statusCode":200}) as action:
            r=t.intake(table,OWNER,{"candidates":[candidate,candidate]},NOW)
            self.assertEqual(r["staged"],1)
            p=action.call_args.args[2]["payload"]
            self.assertEqual((p["channel"],p["recipient"]),("PUBLIC_RESPONSE",""))
    def test_not_migrated_no_provider_calls(self):
        with patch.object(t.n,"CRM") as cls,patch.object(t.e,"ReadMailbox") as mail:
            cls.return_value.summary.return_value={"state":"NOT_MIGRATED"}
            self.assertEqual(t.tick(Mock(),Mock(),Mock(),OWNER,clock=lambda:NOW)["state"],"NOT_MIGRATED")
            mail.assert_not_called()
    def test_no_send_by_default_or_failed_sync(self):
        with patch.object(t.n,"CRM") as cls,patch.object(t,"discovery",return_value=None),patch.object(t,"intake",return_value={}),patch.object(t.e,"secure_json",return_value={}),patch.object(t.e,"ReadMailbox"),patch.object(t.d,"execute") as execute:
            cls.return_value.summary.return_value={"state":"OBSERVED"}
            cls.return_value.sync_mail.return_value={"state":"RECORDED","held":1}
            t.tick(Mock(),Mock(),Mock(),OWNER,confirm_sync=True,execute_approved=True,clock=lambda:NOW)
            execute.assert_not_called()
    def test_native_contact_draft_requires_matching_consent(self):
        email="buyer@example.com";cid=t.n.ident("contact",email);company="c"
        crm=Mock();crm.sub=t.n.SUB;crm.read.return_value=({"contacts":{cid:{"email":email,"permission":"EXPLICIT_EMAIL_PERMISSION","company_id":company,"evidence_sha256":"a"*64}},"companies":{company:{"name":"Example"}},"activities":{}},1)
        crm.eligible.return_value=True
        ledger=Mock();ledger.get_item.side_effect=lambda Key,**kw:{"Item":{"state":"EXPLICIT_EMAIL_PERMISSION","verified_by":t.o.MAILBOX,"email":email,"contact_id":cid,"subscription_id":t.n.SUB,"evidence_sha256":"a"*64,"verified_at":NOW.isoformat()}} if Key["pk"].startswith(t.e.CONSENT) else {}
        mail=Mock();mail.clear_history.return_value=True
        with patch.object(t.d.friday,"sales_suppressed",return_value=False),patch.object(t.d,"stage",return_value={"status":"AWAITING_OWNER"}) as stage:
            r=t.prepare_contacts(crm,Mock(),ledger,mail,OWNER,NOW)
            self.assertEqual(r["staged"],1)
            self.assertEqual(stage.call_args.args[2],"nativecrm:contact:"+cid)
            mail.clear_history.return_value=False
            self.assertEqual(t.prepare_contacts(crm,Mock(),ledger,mail,OWNER,NOW)["staged"],0)
            self.assertEqual(stage.call_count,1)
    def test_review_only_approval_is_not_scheduled_send_authorization(self):
        item={"status":"APPROVED_PENDING_ELIGIBILITY","id":"a"*64}
        with patch.object(t.n,"CRM") as cls,patch.object(t,"discovery",return_value=None),patch.object(t,"intake",return_value={}),patch.object(t.e,"secure_json",return_value={}),patch.object(t.e,"ReadMailbox"),patch.object(t,"followups",return_value={}),patch.object(t,"prepare_contacts",return_value={}),patch.object(t.d.friday,"sales_read",return_value=([item],1)),patch.object(t.d,"execute") as execute:
            cls.return_value.summary.return_value={"state":"OBSERVED"}
            cls.return_value.sync_mail.return_value={"state":"RECORDED","held":0}
            t.tick(Mock(),Mock(),Mock(),OWNER,confirm_sync=True,execute_approved=True,clock=lambda:NOW)
            execute.assert_not_called()
            item.update(send_authorized_by=t.o.MAILBOX,send_authorized_hash=item["id"],send_authorized_at=NOW.isoformat())
            execute.return_value={"status":"SENT"}
            self.assertEqual(t.tick(Mock(),Mock(),Mock(),OWNER,confirm_sync=True,execute_approved=True,clock=lambda:NOW)["sent"],1)
    def test_mail_budget_stops_additional_requests(self):
        times=iter([0,1,181]);request=Mock(return_value={"ok":True})
        call=t.bounded_request(180,clock=lambda:next(times),request=request)
        self.assertEqual(call("test"),{"ok":True})
        with self.assertRaises(TimeoutError):call("test")
        self.assertEqual(request.call_count,1)
