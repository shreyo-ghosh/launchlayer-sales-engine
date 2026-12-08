import json,unittest
from datetime import datetime,timezone,timedelta
import chat
class Table:
    def __init__(self):self.rows={}
    def get_item(self,Key,**kw):return {"Item":self.rows[Key["pk"]]} if Key["pk"] in self.rows else {}
    def put_item(self,Item,**kw):self.rows[Item["pk"]]=Item
class RefreshTest(unittest.TestCase):
    def test_exact_refresh_and_old_evidence(self):
        t=Table();now=datetime(2026,12,8,12,tzinfo=timezone.utc);owner="user#synthetic"
        lead=dict(domain="example.com",source_url="https://example.com/job/1",observed_at=(now-timedelta(days=1)).isoformat(),intent_kind="FIT_HYPOTHESIS",score=40,next_action="REVIEW_EVIDENCE")
        def call(body):return chat.r5_business_operation(t,owner,body,now)
        p=json.loads(call({"action":"r5_leads_preview","leads":[lead]})["body"])
        call({"action":"r5_leads_commit","leads":[lead],"revision":p["revision"],"digest":p["digest"],"confirm":True})
        new=dict(lead,observed_at=now.isoformat(),score=45)
        p=json.loads(call({"action":"r5_refresh_preview","leads":[new]})["body"])
        self.assertEqual(p["refreshed"],1)
        self.assertEqual(call({"action":"r5_leads_commit","leads":[lead],"revision":p["revision"],"digest":p["digest"],"confirm":True})["statusCode"],409)
        req={"action":"r5_refresh_commit","leads":[new],"revision":p["revision"],"digest":p["digest"],"confirm":True}
        self.assertEqual(call(req)["statusCode"],200)
        rows,_=chat.r5_lead_load(t,owner)
        item=next(iter(rows.values()))
        self.assertEqual(item["permission"],"UNKNOWN");self.assertEqual(len(item["refresh_history"]),1)
        with self.assertRaises(ValueError):chat.r5_lead_refresh(rows,[new],now)
        with self.assertRaises(ValueError):chat.r5_lead_refresh(rows,[dict(new,observed_at=(now+timedelta(seconds=1)).isoformat(),intent_kind="EXPLICIT_REQUEST")],now+timedelta(seconds=1))
