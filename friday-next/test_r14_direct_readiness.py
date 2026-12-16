import json
import unittest
from datetime import datetime
from test_r12_content_execution_lane import Table
import chat

NOW=datetime(2026,12,16,17,tzinfo=chat.IST)

class DirectReadinessTests(unittest.TestCase):
    def test_missing_rows_are_not_ready(self):
        t=Table()
        out=chat.r14_direct_campaign_readiness(t,NOW)
        self.assertEqual(out["campaign"],"NOT_STAGED")
        self.assertEqual(out["budget"],"MISSING")
        self.assertFalse(out["publication_authorized"])
        self.assertFalse(t.items)

    def test_valid_ledger_and_stale_budget(self):
        t=Table()
        asset={"channel":"YouTube","kind":"video","native_payload":{"publish_at":"2026-12-16T18:00:00+05:30"}}
        asset["fingerprint"]=chat.fingerprint(asset)
        t.items["nickfury#delivery#native-campaign-v1"]={"data":json.dumps({"schema":1,"assets":[asset],"assets_sha256":chat.fingerprint([asset])})}
        t.items["nickfury#delivery#budget-v1"]={"data":json.dumps({"schema":1,"kind":"budget_check","budget_ok":True,"observed_at":"2026-12-15T16:00:00+05:30"})}
        before=json.dumps(t.items,sort_keys=True)
        out=chat.r14_direct_campaign_readiness(t,NOW)
        self.assertEqual(out["campaign"],"LEDGER_PRESENT")
        self.assertEqual(out["channels"]["YouTube"],{"future":1,"due_window":0,"elapsed":0})
        self.assertEqual(out["budget"],"STALE")
        self.assertFalse(out["s3_live_read_verified"])
        self.assertEqual(before,json.dumps(t.items,sort_keys=True))
        asset["native_payload"]["publish_at"]="2026-12-16T19:00:00+05:30"
        t.items["nickfury#delivery#native-campaign-v1"]={"data":json.dumps({"schema":1,"assets":[asset],"assets_sha256":chat.fingerprint([asset])})}
        self.assertEqual(chat.r14_direct_campaign_readiness(t,NOW)["campaign"],"UNAVAILABLE_OR_INVALID")

    def test_fresh_negative_budget_remains_blocked(self):
        t=Table()
        t.items["nickfury#delivery#budget-v1"]={"data":json.dumps({"schema":1,"kind":"budget_check","budget_ok":False,"observed_at":"2026-12-16T16:00:00+05:30"})}
        self.assertEqual(chat.r14_direct_campaign_readiness(t,NOW)["budget"],"FRESH_RECORDED_BLOCK")
