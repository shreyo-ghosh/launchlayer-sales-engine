import json
import unittest
from unittest.mock import Mock
from datetime import datetime,timezone
import chat as c
NOW=datetime(2026,12,8,tzinfo=timezone.utc)
MANIFEST={"source":"HUBSPOT_GMAIL_RECONCILED","companies":[{"source_id":"1","domain":"example.com","name":"Example"}],"contacts":[{"source_id":"2","email":"buyer@example.com","domain":"example.com","name":"Buyer","title":"CTO","opt_out":None}],"deals":[],"activities":[{"email":"buyer@example.com","provider_id":"id1","thread_id":"thread1","direction":"OUTBOUND","at":NOW.isoformat(),"subject":"AWS"}]}
class NativeActivationTests(unittest.TestCase):
    def setUp(self):
        self.t=Mock();self.row=None
        self.t.get_item.side_effect=lambda **kw:{"Item":self.row} if self.row else {}
        self.t.put_item.side_effect=lambda **kw:setattr(self,"row",kw["Item"])
    def call(self,action,**kw):
        r=c.crm_operation(self.t,"user#synthetic",{"action":action,**kw},NOW)
        return r["statusCode"],json.loads(r["body"])
    def test_preview_confirm_replay_and_private_counts(self):
        status,p=self.call("native_crm_import_preview",manifest=MANIFEST)
        self.assertEqual(status,200);self.t.put_item.assert_not_called()
        self.assertEqual(p["counts"],{"companies":1,"contacts":1,"deals":0,"activities":1})
        args={"manifest":MANIFEST,"revision":p["revision"],"digest":p["digest"],"confirm":True}
        self.assertEqual(self.call("native_crm_import_commit",**args)[0],200)
        self.assertEqual(self.call("native_crm_import_commit",**args)[0],409)
        self.assertNotIn("expires",self.row)
        self.assertEqual(next(iter(json.loads(self.row["data"])["contacts"].values()))["permission"],"UNKNOWN")
        self.assertEqual(c.native_crm_status(self.t,"user#synthetic")["outbound"],1)
    def test_changed_manifest_cannot_commit(self):
        _,p=self.call("native_crm_import_preview",manifest=MANIFEST)
        changed={**MANIFEST,"activities":[]}
        self.assertEqual(self.call("native_crm_import_commit",manifest=changed,revision=p["revision"],digest=p["digest"],confirm=True)[0],409)
        self.t.put_item.assert_not_called()
    def test_deal_create_transition(self):
        _,p=self.call("native_crm_import_preview",manifest=MANIFEST)
        self.call("native_crm_import_commit",manifest=MANIFEST,revision=p["revision"],digest=p["digest"],confirm=True)
        _,r=self.call("native_crm_list")
        self.call("native_crm_deal_create",revision=r["revision"],confirm=True,company_id=r["companies"][0]["id"],name="AWS assessment",currency="INR",amount="15000",campaign="")
        _,r=self.call("native_crm_list");d=r["deals"][0]
        with self.assertRaises(ValueError):self.call("native_crm_deal_stage",revision=r["revision"],confirm=True,id=d["id"],stage="WON",note="Not a valid transition")
        self.assertEqual(self.call("native_crm_deal_stage",revision=r["revision"],confirm=True,id=d["id"],stage="DISCOVERY",note="Owner confirmed discovery call")[0],200)
        self.assertEqual(c.native_crm_status(self.t,"user#synthetic")["cash_received"],None)
    def test_native_source_is_exactly_bound_to_email(self):
        email="buyer@example.com";source="nativecrm:contact:"+c.crm_ident("contact",email)
        p={"source":source,"channel":"EMAIL_DRAFT","recipient":email,"subject":"AWS","body":"Copy"}
        self.assertEqual(c.sales_payload(p),p)
        with self.assertRaises(ValueError):c.sales_payload({**p,"recipient":"other@example.com"})
        with self.assertRaises(ValueError):c.sales_payload({**p,"channel":"PUBLIC_RESPONSE","recipient":""})
