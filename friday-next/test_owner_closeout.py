"""Owner walkthrough gaps: deal currency, unique packs, review queue, assistant context."""
import json
import unittest
from datetime import datetime,timezone
import chat

OWNER="user#synthetic"
NOW=datetime(2026,12,10,11,0,tzinfo=chat.IST)

class Table:
    def __init__(self):self.rows={}
    def get_item(self,Key,**kw):return {"Item":self.rows[Key["pk"]]} if Key["pk"] in self.rows else {}
    def put_item(self,Item,**kw):self.rows[Item["pk"]]=Item

def crm(t,currency="",amount=None):
    manifest={"source":"OWNER_REVIEWED","companies":[{"source_id":"1","domain":"acme.example","name":"Acme"}],"contacts":[],
              "deals":[{"source_id":"2","domain":"acme.example","name":"Assessment","stage":"QUALIFIED","currency":currency,"amount":amount,"closed_at":None,"campaign":""}],"activities":[]}
    p=json.loads(chat.crm_operation(t,OWNER,{"action":"native_crm_import_preview","manifest":manifest},NOW)["body"])
    chat.crm_operation(t,OWNER,{"action":"native_crm_import_commit","manifest":manifest,"revision":p["revision"],"digest":p["digest"],"confirm":True},NOW)
    listed=json.loads(chat.crm_operation(t,OWNER,{"action":"native_crm_list"},NOW)["body"])
    return listed["deals"][0]["id"],listed["revision"]

def stage(t,deal,rev,**extra):
    return chat.crm_operation(t,OWNER,dict({"action":"native_crm_deal_stage","revision":rev,"confirm":True,"id":deal,"stage":"DISCOVERY","note":"Scoping call done; budget agreed"},**extra),NOW)

class DealCurrencyTests(unittest.TestCase):
    def test_currency_less_deal_can_be_priced_and_proposed(self):
        t=Table();deal,rev=crm(t)
        self.assertEqual(stage(t,deal,rev,amount="120000",currency="INR")["statusCode"],200)
        d=json.loads(chat.crm_operation(t,OWNER,{"action":"native_crm_list"},NOW)["body"])["deals"][0]
        self.assertEqual((d["currency"],d["amount"]),("INR","120000"))
        p=chat.r5_business_operation(t,OWNER,{"action":"r5_proposal_preview","deal_id":deal,"scope":"AWS cost assessment scope","deliverables":"Prioritised action plan",
                                              "price":"120000","delivery_cost":"60000","min_margin_pct":"30","currency":"INR"},NOW)
        self.assertEqual(json.loads(p["body"])["state"],"PROPOSAL_PREVIEW")

    def test_amount_still_needs_a_currency(self):
        t=Table();deal,rev=crm(t)
        with self.assertRaises(ValueError):stage(t,deal,rev,amount="120000")

    def test_currency_validation_and_redenomination(self):
        for bad in ("inr","RUPEE","IN",1,None):
            t=Table();deal,rev=crm(t)
            with self.assertRaises(ValueError,msg=bad):stage(t,deal,rev,currency=bad)
        t=Table();deal,rev=crm(t,"INR","50000")
        with self.assertRaisesRegex(ValueError,"amount required"):stage(t,deal,rev,currency="USD")
        self.assertEqual(stage(t,deal,rev,currency="USD",amount="600")["statusCode"],200)
        t=Table();deal,rev=crm(t,"INR","50000")
        self.assertEqual(stage(t,deal,rev,currency="INR")["statusCode"],200)

class PackIdTests(unittest.TestCase):
    def test_same_topic_same_day_creates_distinct_packs(self):
        t=Table()
        good={"specificity":4,"curiosity":4,"visible_proof":4,"truthfulness":4,"audience_fit":3}
        hooks=[{"text":"Your NAT gateway is quietly doubling your AWS bill","scores":good}]+[{"text":"Hook "+str(i),"scores":dict.fromkeys(good,2)} for i in range(4)]
        body={"action":"r5_content_pack_create","topic":"NAT gateway bill shock","symptom":"Data processing charges doubled","lab_proof":"Lab bill before and after a gateway endpoint",
              "offer_tag":"r5-cost-assessment","dm_keyword":"NAT","hooks":hooks}
        ids=[json.loads(chat.r5_business_operation(t,OWNER,body,NOW)["body"])["pack"]["pack_id"] for _ in range(3)]
        self.assertEqual(len(set(ids)),3)
        self.assertTrue(all(len(i)==64 for i in ids))
        view=json.loads(chat.r5_business_operation(t,OWNER,{"action":"r5_growth_view"},NOW)["body"])
        self.assertEqual(view["pack_count"],3)

class ReviewQueueTests(unittest.TestCase):
    def test_runtime_status_exposes_sanitised_latest_queue(self):
        t=Table();crm(t)
        day=NOW.date().isoformat();cid="c"*64
        queue=[{"priority":2,"kind":"VERIFIED_REQUEST","source":"black_widow","next_action":"VERIFY_PUBLIC_REQUEST","ref":"https://news.ycombinator.com/item?id=42","send_authorized":False},
               {"priority":0,"kind":"INBOUND_REPLY","source":"native_crm","next_action":"REVIEW_INBOUND_REPLY","ref":cid,"send_authorized":False},
               {"priority":1,"kind":"DUE_FOLLOWUP","source":"native_crm","next_action":"REVIEW_FOLLOWUP_DRAFT","ref":"buyer@example.com","send_authorized":False,"body":"secret text"},
               {"priority":1,"kind":"DUE_FOLLOWUP","source":"native_crm","next_action":"REVIEW_FOLLOWUP_DRAFT","ref":cid,"send_authorized":True},
               {"priority":1,"kind":"SEND_NOW","source":"native_crm","next_action":"SEND","ref":cid,"send_authorized":False},
               {"priority":2,"kind":"VERIFIED_REQUEST","source":"black_widow","next_action":"<b>x</b>","ref":"https://evil.example/","send_authorized":False}]
        t.rows[OWNER+"#native-sales-slot#"+day+"#08:00"]={"state":"OBSERVED","data":json.dumps({"state":"OBSERVED","day":day,"daily_review_queue":[]})}
        t.rows[OWNER+"#native-sales-slot#"+day+"#12:00"]={"state":"OBSERVED","data":json.dumps({"state":"OBSERVED","day":day,"daily_review_queue":queue})}
        r=json.loads(chat.crm_operation(t,OWNER,{"action":"native_crm_runtime_status"},NOW)["body"])
        q=r["daily_review_queue"]
        self.assertEqual(q["slot"],"12:00")
        self.assertEqual([(i["kind"],i.get("contact_id"),i.get("url")) for i in q["items"]],
                         [("INBOUND_REPLY",cid,None),("DUE_FOLLOWUP",None,None),("VERIFIED_REQUEST",None,"https://news.ycombinator.com/item?id=42")])
        self.assertNotIn("example.com",json.dumps(q));self.assertNotIn("secret",json.dumps(q))
        self.assertTrue(all(i["send_authorized"] is False for i in q["items"]))

    def test_no_slot_report_means_null_queue(self):
        t=Table()
        r=json.loads(chat.crm_operation(t,OWNER,{"action":"native_crm_runtime_status"},NOW)["body"])
        self.assertIsNone(r["daily_review_queue"])

class AssistantContextTests(unittest.TestCase):
    def test_summary_is_compact_and_owner_scoped(self):
        t=Table();crm(t,"INR","90000")
        lead={"domain":"agency.example","source_url":"https://agency.example/req","observed_at":NOW.isoformat(),"intent_kind":"EXPLICIT_REQUEST","score":85,"next_action":"VERIFY_PUBLIC_REQUEST"}
        p=json.loads(chat.r5_business_operation(t,OWNER,{"action":"r5_leads_preview","leads":[lead]},NOW)["body"])
        chat.r5_business_operation(t,OWNER,{"action":"r5_leads_commit","leads":[lead],"revision":p["revision"],"digest":p["digest"],"confirm":True},NOW)
        s=chat.r5_assistant_summary(t,OWNER)
        self.assertEqual(s["leads"],{"total":1,"explicit_requests":1,"review_required":1})
        self.assertEqual((s["crm"]["stages"]["QUALIFIED"],s["crm"]["open_value"]),(1,{"INR":"90000"}))
        self.assertIsNone(s["cash_received"])
        self.assertEqual(s["growth"],{"snapshots":{},"packs":0})
        raw=json.dumps(s)
        self.assertLess(len(raw),1500)
        for private in ("agency.example","Acme","Assessment"):self.assertNotIn(private,raw)
        self.assertEqual(chat.r5_assistant_summary(Table(),"user#other"),{"leads":None,"crm":None,"cash_received":None,"growth":{"snapshots":{},"packs":0}})

    def test_unreadable_sources_degrade_to_unavailable(self):
        class Broken:
            def get_item(self,**kw):raise RuntimeError("denied")
        self.assertEqual(set(chat.r5_assistant_summary(Broken(),OWNER).values()),{"UNAVAILABLE"})

if __name__=="__main__":
    unittest.main()
