import json
import unittest
from unittest.mock import Mock
from datetime import datetime,timezone
import native_crm as n

NOW=datetime(2026,12,8,tzinfo=timezone.utc)
def manifest():
    return {"source":"HUBSPOT_EXPORT","companies":[{"source_id":"1","domain":"example.com","name":"Example"}],"contacts":[{"source_id":"2","email":"buyer@example.com","domain":"example.com","name":"Buyer","title":"CTO","opt_out":False},{"source_id":"3","email":"","domain":"example.com","name":"No email","title":"","opt_out":None}],"deals":[],"activities":[]}
class NativeTests(unittest.TestCase):
    def setUp(self):
        self.t=Mock();self.t.name="launchlayer-friday-next";self.row=None
        self.t.get_item.side_effect=lambda **kw:{"Item":self.row} if self.row else {}
        def put(**kw):self.row=kw["Item"]
        self.t.put_item.side_effect=put
        self.crm=n.CRM(self.t,"user#synthetic",lambda:NOW)
    def test_preview_no_write_and_import_idempotent(self):
        self.assertEqual(self.crm.import_manifest(manifest())["counts"]["contacts"],2)
        self.t.put_item.assert_not_called()
        self.crm.import_manifest(manifest(),confirm=True)
        self.assertNotIn("expires",self.row)
        self.crm.import_manifest(manifest(),confirm=True)
        self.assertEqual(self.crm.summary()["counts"]["contacts"],2)
        self.assertEqual(self.t.put_item.call_args.kwargs["ConditionExpression"],"rev=:rev")
    def test_exact_contact_and_no_inferred_consent(self):
        self.crm.import_manifest(manifest(),confirm=True)
        c=self.crm.reconcile("buyer@example.com","example.com")
        self.assertEqual(c["contact_id"],n.ident("contact","buyer@example.com"))
        self.assertFalse(self.crm.eligible("buyer@example.com",c["contact_id"],n.SUB))
        self.assertIsNone(self.crm.reconcile("unknown@example.com","example.com")["contact_id"])
    def test_optout_monotonic(self):
        m=manifest();m["contacts"][0]["opt_out"]=True
        self.crm.import_manifest(m,confirm=True)
        self.crm.import_manifest(manifest(),confirm=True)
        data,_=self.crm.read()
        self.assertEqual(data["contacts"][n.ident("contact","buyer@example.com")]["permission"],"SUPPRESSED")
    def test_conflict_no_overwrite(self):
        self.crm.import_manifest(manifest(),confirm=True)
        before=self.row.copy();m=manifest();m["companies"][0]["name"]="Changed"
        with self.assertRaises(ValueError):self.crm.import_manifest(m,confirm=True)
        self.assertEqual(self.row,before)
    def test_confirmed_activity_idempotent(self):
        self.crm.import_manifest(manifest(),confirm=True)
        row={"email":"buyer@example.com","provider_id":"abc","thread_id":"def","direction":"OUTBOUND","at":NOW.isoformat(),"subject":"AWS"}
        self.crm.record_confirmed(row);self.crm.record_confirmed(row)
        self.assertEqual(self.crm.summary()["outbound"],1)
        with self.assertRaises(ValueError):self.crm.record_confirmed({**row,"subject":"Changed"})
    def test_unknown_migration_not_zero(self):
        self.assertEqual(self.crm.summary(),{"state":"NOT_MIGRATED"})
