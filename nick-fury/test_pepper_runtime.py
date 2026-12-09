import inspect
import json
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import manager
import pepper

class Table:
    def __init__(self, report=None):
        self.report=report
    def get_item(self, **kwargs):
        if self.report is None:return {}
        return {"Item":{"data":json.dumps(self.report)}}

class PepperRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,12,9,12,0,tzinfo=manager.IST)
        self.day=self.now.date().isoformat()
        self.plan={"day":self.day,"tasks":[]}
        self.report={"status":"CHECKED","day":self.day,"observed_at":self.now.isoformat(),
                     "channels":{ch:{"target":target,"connected":True,"connection_status":"active",
                         "token_status":"valid","remaining_monthly":3}
                         for ch,target in manager.PEPPER_TARGETS.items()}}
    def review(self):
        return manager.pepper_runtime_report(Table(self.report),self.plan,self.now)
    def test_policy_mirror(self):
        source=inspect.getsource(pepper.plan).strip()
        source=source.replace("def plan(","def pepper_policy(").replace("CHANNELS","PEPPER_CHANNELS").replace("MAX_BUFFER_DAYS","PEPPER_MAX_BUFFER_DAYS")
        self.assertEqual(source,inspect.getsource(manager.pepper_policy).strip())
    def test_no_inventory_means_no_reservation(self):
        r=self.review()
        self.assertFalse(r["publication_authorized"])
        self.assertFalse(r["inventory_complete"])
        self.assertTrue(all(x["policy"]["action"]=="RECONCILE" for x in r["channels"].values()))
        self.assertTrue(all(x["approved_buffer_days"] is None for x in r["channels"].values()))
    def test_independent_connection_recovery(self):
        self.report["channels"]["Instagram"].update(connection_status="reconnect_required",token_status="expired")
        r=self.review()["channels"]
        self.assertIn("RESTORE_CONNECTION",r["Instagram"]["work_requests"])
        self.assertEqual(r["YouTube"]["connection"],"HEALTHY")
        self.assertNotIn("RESTORE_CONNECTION",r["LinkedIn"]["work_requests"])
        self.assertIn("PREPARE_REVIEWED_SCRIPT",r["YouTube"]["work_requests"])
    def test_stale_evidence(self):
        self.report["observed_at"]=(self.now-timedelta(hours=7)).isoformat()
        self.assertEqual(self.review()["channels"]["LinkedIn"]["connection"],"UNKNOWN")
    def test_target_mismatch(self):
        self.report["channels"]["LinkedIn"]["target"]="personal-profile"
        self.assertEqual(self.review()["channels"]["LinkedIn"]["connection"],"UNKNOWN")
    def test_zero_capacity(self):
        self.report["channels"]["YouTube"]["remaining_monthly"]=0
        self.assertIn("PREPARE_ONLY_NO_CAPACITY",self.review()["channels"]["YouTube"]["work_requests"])
    def test_no_preflight(self):
        self.report=None
        r=self.review()
        self.assertIsNone(r["preflight_observed_at"])
        self.assertFalse(r["budget_verified"])
    def test_reviewed_script_not_final_video(self):
        with patch.object(manager,"channel_readiness",return_value={"channels":{
            "YouTube":{"technical_review":"PASS","approval":"APPROVED"},
            "LinkedIn":{"technical_review":"PASS","approval":"AWAITING_OWNER"}}}):
            r=self.review()["channels"]
        self.assertIn("BUILD_AND_REVIEW_FINAL_MEDIA",r["YouTube"]["work_requests"])
        self.assertIsNone(r["YouTube"]["final_media_verified"])
        self.assertIn("REQUEST_EXACT_OWNER_APPROVAL",r["LinkedIn"]["work_requests"])
    def test_approved_linkedin_still_needs_reconciliation(self):
        with patch.object(manager,"channel_readiness",return_value={"channels":{"LinkedIn":{"technical_review":"PASS","approval":"APPROVED"}}}):
            r=self.review()["channels"]["LinkedIn"]
        self.assertIn("RECONCILE_BEFORE_RESERVATION",r["work_requests"])
        self.assertEqual(r["policy"]["action"],"RECONCILE")

if __name__=="__main__":
    unittest.main()
