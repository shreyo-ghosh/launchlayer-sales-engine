import json
import unittest
from datetime import datetime
from unittest.mock import Mock
import chat

NOW=datetime.fromisoformat("2026-12-08T09:00:00+05:30")
KEY="user#synthetic"
P={"source":"https://news.ycombinator.com/item?id=123","channel":"PUBLIC_RESPONSE","recipient":"","subject":"Test","body":"Synthetic draft."}
class Table:
    def __init__(self):self.rows={}
    def get_item(self,Key,**kw):return {"Item":self.rows[Key["pk"]]} if Key["pk"] in self.rows else {}
    def put_item(self,Item,**kw):self.rows[Item["pk"]]=Item
class SalesTests(unittest.TestCase):
    def setUp(self):self.t=Table()
    def call(self,action,**kw):
        r=chat.sales_action(self.t,KEY,{"action":action,**kw},NOW)
        return r["statusCode"],json.loads(r["body"])
    def test_persistent_review_and_exact_approval(self):
        code,report=self.call("sales_create",revision=0,payload=P)
        self.assertEqual(code,200);self.assertFalse(report["sending_enabled"])
        ident=report["items"][0]["id"]
        self.assertIn(KEY+"#sales-review-v1",self.t.rows)
        self.assertEqual(self.call("sales_decide",revision=0,id=ident,decision="APPROVE",confirm=True)[0],409)
        self.assertEqual(self.call("sales_decide",revision=1,id=ident,decision="APPROVE",confirm=False)[0],400)
        code,report=self.call("sales_decide",revision=1,id=ident,decision="APPROVE",confirm=True)
        self.assertEqual(report["items"][0]["status"],"APPROVED_MANUAL_RESPONSE")
        self.assertFalse(report["sending_enabled"])
        self.assertEqual(self.call("sales_read")[1]["revision"],2)
    def test_email_held_and_tender_restriction(self):
        p={**P,"channel":"EMAIL_DRAFT","recipient":"buyer@example.com"}
        _,r=self.call("sales_create",revision=0,payload=p)
        _,r=self.call("sales_decide",revision=1,id=r["items"][0]["id"],decision="APPROVE",confirm=True)
        self.assertEqual(r["items"][0]["status"],"APPROVED_PENDING_ELIGIBILITY")
        with self.assertRaises(ValueError):chat.sales_payload({**p,"source":"https://www.find-tender.service.gov.uk/Notice/012345-2026"})
    def test_no_unapproved_sources_or_other_identity(self):
        self.assertEqual(self.call("sales_create",revision=0,payload={**P,"source":"https://example.com"})[0],400)
        self.call("sales_create",revision=0,payload=P)
        r=chat.sales_action(self.t,"user#other",{"action":"sales_read"},NOW)
        self.assertEqual(json.loads(r["body"])["items"],[])

    def test_manual_linkedin_and_pipeline(self):
        p={**P,"source":"https://www.linkedin.com/feed/update/urn:li:activity:1234567890123456789/"}
        _,r=self.call("sales_create",revision=0,payload=p)
        ident=r["items"][0]["id"]
        _,r=self.call("sales_decide",revision=1,id=ident,decision="APPROVE",confirm=True)
        fields={"id":ident,"note":"Owner checked the buyer request and service fit.","follow_up":"2026-12-09","confirm":True}
        self.assertEqual(self.call("sales_track",revision=2,stage="WON",**fields)[0],400)
        self.assertEqual(self.call("sales_track",revision=2,stage="QUALIFIED",**fields)[0],409)
        factors={k:True for k in chat.SALES_WEIGHTS}
        self.assertEqual(self.call("sales_score",revision=2,id=ident,factors=factors,note=fields["note"],confirm=True)[0],200)
        code,r=self.call("sales_track",revision=3,stage="QUALIFIED",**fields)
        self.assertEqual(code,200)
        self.assertEqual(r["summary"]["pipeline_QUALIFIED"],1)
        self.assertFalse(r["sending_enabled"])
        self.assertEqual(r["items"][0]["payload"],p)
        self.assertEqual(self.call("sales_track",revision=4,stage="CONTACTED",**fields)[0],200)
        common={"id":ident,"note":"Observed an actual owner-reviewed event.","confirm":True}
        code,r=self.call("sales_followup",revision=5,follow_up="2026-12-08",**common)
        self.assertEqual(code,200)
        self.assertEqual(r["summary"]["followups_due"],1)
        code,r=self.call("sales_crm_link",revision=6,contact_id="123",deal_id="",**common)
        self.assertEqual(code,200)
        self.assertEqual(r["items"][0]["crm_link"]["state"],"REFERENCE_ONLY_NOT_SYNCED")
        code,r=self.call("sales_stop",revision=7,reason="OPT_OUT",**common)
        self.assertEqual(code,200)
        self.assertEqual(r["summary"]["followups_due"],0)
        self.assertEqual(self.call("sales_track",revision=8,stage="REPLIED",**fields)[0],409)
        self.assertEqual(self.call("sales_create",revision=8,payload={**p,"body":"Different draft."})[0],409)
        with self.assertRaises(ValueError):chat.sales_payload({**p,"channel":"EMAIL_DRAFT","recipient":"buyer@example.com"})

    def test_durable_hold_survives_review_expiry(self):
        p={**P,"channel":"EMAIL_DRAFT","recipient":"buyer@example.com"}
        _,r=self.call("sales_create",revision=0,payload=p)
        ident=r["items"][0]["id"]
        self.assertEqual(self.call("sales_stop",revision=1,id=ident,reason="OPT_OUT",note="Buyer requested no future communications.",confirm=True)[0],200)
        holds=[v for k,v in self.t.rows.items() if "#sales-suppression-v1#" in k]
        self.assertEqual(len(holds),2)
        self.assertTrue(all("expires" not in v and "buyer@example.com" not in json.dumps(v) for v in holds))
        del self.t.rows[KEY+"#sales-review-v1"]
        self.assertEqual(self.call("sales_create",revision=0,payload={**p,"source":"https://news.ycombinator.com/item?id=456"})[0],409)
        self.assertEqual(self.call("sales_create",revision=0,payload={**P,"body":"New text"})[0],409)

    def test_archive_only_terminal(self):
        _,r=self.call("sales_create",revision=0,payload=P)
        ident=r["items"][0]["id"]
        self.assertEqual(self.call("sales_archive",revision=1,id=ident,confirm=True)[0],409)
        self.assertEqual(self.call("sales_decide",revision=1,id=ident,decision="REJECT",confirm=True)[0],200)
        code,r=self.call("sales_archive",revision=2,id=ident,confirm=True)
        self.assertEqual(code,200)
        self.assertEqual(r["items"],[])
        self.assertTrue(any("#sales-archive-v1#" in k for k in self.t.rows))
