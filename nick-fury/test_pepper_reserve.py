import copy
import json
import unittest
from datetime import timedelta
from unittest.mock import Mock
import manager as m
import hawkeye as h
from test_hawkeye import fixture, NOW, DAY, provider

class ReserveTests(unittest.TestCase):
    def setUp(self):
        self.table,self.plan=fixture()
        self.row=self.table.rows[m.key_for(DAY)]
        self.row.setdefault("rev",1)
        self.token, self.copy, self.batch=m.channel_token(self.plan,DAY,"LinkedIn")
        self.body={"action":"nick_fury_register_reserve","day":DAY,"channel":"LinkedIn",
                   "fingerprint":self.token,"confirm":True,"rights_clear":True}
    def register(self,**changes):
        return m.register_reserve(self.table,{**self.body,**changes},NOW)
    def current(self):
        return json.loads(self.table.rows[m.key_for(DAY)]["data"])
    def test_exact_registration_and_idempotence(self):
        r=self.register()
        self.assertEqual(r["statusCode"],200)
        self.assertEqual(json.loads(r["body"])["status"],"REGISTERED")
        record=self.current()["pepper_reserve"]
        self.assertEqual(record["sha256"],m.digest(record["manifest"]))
        self.assertEqual(record["manifest"]["copy_sha256"],m.digest(self.copy))
        self.assertEqual(json.loads(self.register()["body"])["status"],"ALREADY_REGISTERED")
        self.assertEqual(self.current()["pepper_reserve"],record)
    def test_requires_explicit_rights(self):
        self.assertEqual(self.register(rights_clear=False)["statusCode"],400)
        self.assertNotIn("pepper_reserve",self.current())
    def test_reject_stale_fingerprint_and_video(self):
        self.assertEqual(self.register(fingerprint="b"*64)["statusCode"],409)
        self.assertEqual(self.register(channel="YouTube")["statusCode"],400)
    def test_owner_approval_required(self):
        p=self.current()
        del p["channel_approvals"]
        self.row["data"]=json.dumps(p)
        self.assertEqual(self.register()["statusCode"],409)
    def test_registered_is_not_confirmed_unused(self):
        self.assertEqual(self.register()["statusCode"],200)
        r=m.reserve_projection(self.table,self.current(),NOW)
        self.assertEqual(r["registered_text"],1)
        self.assertEqual(r["requires_reconciliation"],1)
        self.assertIsNone(r["approved_unused"])
        self.assertIsNone(r["video_reserve"])
    def test_tampered_record_rejected(self):
        self.register()
        p=self.current()
        p["pepper_reserve"]["manifest"]["copy_sha256"]="b"*64
        r=m.reserve_projection(self.table,p,NOW)
        self.assertEqual(r["state"],"PARTIAL")
        self.assertEqual(r["registered_text"],0)
        self.assertIsNone(r["approved_unused"])
    def test_rehashed_record_still_revalidated(self):
        self.register()
        p=self.current()
        p["pepper_reserve"]["manifest"]["copy_sha256"]="b"*64
        p["pepper_reserve"]["sha256"]=m.digest(p["pepper_reserve"]["manifest"])
        self.assertEqual(m.reserve_projection(self.table,p,NOW)["registered_text"],0)
    def test_actual_native_delivery_excluded(self):
        self.register()
        api=provider(self.copy)
        self.assertEqual(h.publish(self.table,DAY,NOW,api,True,self.token)["status"],"PUBLISHED")
        r=m.reserve_projection(self.table,self.current(),NOW)
        self.assertEqual(r["entries"][0]["state"],"NATIVE_DELIVERY_PUBLISHED")
        self.assertEqual(r["requires_reconciliation"],0)
    def test_stale_reserve_outside_window(self):
        self.register()
        r=m.reserve_projection(self.table,{"day":(NOW+timedelta(days=7)).date().isoformat()},NOW+timedelta(days=7))
        self.assertEqual(r["registered_text"],0)
    def test_reserve_never_authorizes_publication(self):
        self.register()
        r=m.pepper_runtime_report(self.table,self.current(),NOW)
        self.assertFalse(r["publication_authorized"])
        self.assertFalse(r["approved_asset_ledger_verified"])
        self.assertIsNone(r["channels"]["LinkedIn"]["approved_buffer_days"])
        self.assertIn("RECONCILE_REGISTERED_RESERVE_USAGE",r["channels"]["LinkedIn"]["work_requests"])

if __name__=="__main__":unittest.main()
