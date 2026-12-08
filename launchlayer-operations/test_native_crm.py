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
    def test_permission_attestation_requires_confirmation_and_atomic_suppression(self):
        self.crm.import_manifest(manifest(),confirm=True)
        ledger=Mock();ledger.name="launchlayer-sales-dev-ledger"
        with self.assertRaises(PermissionError):self.crm.grant_permission(ledger,"buyer@example.com","a"*64)
        ledger.meta.client.transact_write_items.assert_not_called()
        self.crm.grant_permission(ledger,"buyer@example.com","a"*64,confirm=True)
        tx=ledger.meta.client.transact_write_items.call_args.kwargs["TransactItems"]
        self.assertEqual(len(tx),5)
        self.assertEqual(tx[1]["Put"]["Item"]["subscription_id"],n.SUB)
        self.assertEqual(tx[1]["Put"]["ConditionExpression"],"attribute_not_exists(pk)")
    def test_mailbox_sync_requires_confirmation_and_exact_metadata(self):
        self.crm.import_manifest(manifest(),confirm=True)
        mailbox=Mock();mailbox.request.side_effect=[{"messages":[{"id":"a"}],"resultSizeEstimate":1},{"id":"a","threadId":"b","labelIds":["SENT"],"internalDate":"1796688000000","payload":{"headers":[{"name":"From","value":"LaunchLayer <admin@launchlayer.in>"},{"name":"To","value":"buyer@example.com"},{"name":"Subject","value":"AWS"}]}}]
        before=self.row.copy()
        result=self.crm.sync_mail(mailbox)
        self.assertEqual(result["activities_observed"],1)
        self.assertEqual(result["held"],0)
        self.assertEqual(self.row,before)
    def test_followup_without_verified_permission_held(self):
        self.crm.import_manifest(manifest(),confirm=True)
        self.assertEqual(self.crm.followup_review()["due"],[])
