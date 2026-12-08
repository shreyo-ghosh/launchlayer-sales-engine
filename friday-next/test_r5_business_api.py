import json
import unittest
from datetime import datetime,timezone
import chat
class Table:
    def __init__(self):self.rows={}
    def get_item(self,Key,**kw):return {"Item":self.rows[Key["pk"]]} if Key["pk"] in self.rows else {}
    def put_item(self,Item,**kw):self.rows[Item["pk"]]=Item
class R5BusinessTest(unittest.TestCase):
    def test_lead_cas_and_owner_scope(self):
        t=Table();now=datetime(2026,12,8,12,tzinfo=timezone.utc);owner="user#synthetic"
        lead=dict(domain="example.com",source_url="https://example.com/jobs/1",observed_at=now.isoformat(),intent_kind="FIT_HYPOTHESIS",score=40,next_action="REVIEW_EVIDENCE")
        def call(body):return chat.r5_business_operation(t,owner,body,now)
        p=json.loads(call({"action":"r5_leads_preview","leads":[lead]})["body"])
        self.assertEqual(t.rows,{})
        req={"action":"r5_leads_commit","leads":[lead],"revision":p["revision"],"digest":p["digest"],"confirm":True}
        self.assertEqual(call(req)["statusCode"],200)
        self.assertEqual(call(req)["statusCode"],409)
        self.assertEqual(chat.r5_lead_load(t,"user#other"),({},0))
        rows,_=chat.r5_lead_load(t,owner)
        self.assertEqual(next(iter(rows.values()))["permission"],"UNKNOWN")
        self.assertNotIn("expires",t.rows[owner+"#business-leads-v1"])
        with self.assertRaises(ValueError):chat.r5_lead_candidate(dict(lead,score=99),now)
    def test_unknown_and_decimal(self):
        r=json.loads(chat.r5_business_operation(Table(),"user#synthetic",{"action":"r5_business_view"},datetime.now(timezone.utc))["body"])
        self.assertIsNone(r["cash_received"]);self.assertIsNone(r["stages"])
        self.assertEqual(str(chat.r5_money("120.50")),"120.50")
        with self.assertRaises(ValueError):chat.r5_money("NaN")
