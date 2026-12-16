import json
import unittest
from datetime import datetime
from unittest.mock import patch
import chat
from test_r12_content_execution_lane import Table, command

NOW=datetime(2026,12,22,8,tzinfo=chat.IST)
OWNER="user#test"

class LocalJobTests(unittest.TestCase):
    def test_owner_scope_and_exact_request(self):
        t=Table()
        with patch.dict("os.environ",{"ANALYTICS_OWNER":OWNER,"ANALYTICS_LIVE_ENABLED":"true"}):
            self.assertEqual(chat.r5_business_operation(t,"user#other",{"action":"r14_local_job_pull"},NOW)["statusCode"],403)
            with self.assertRaises(ValueError):
                chat.r5_business_operation(t,OWNER,{"action":"r14_local_job_pull","command":"bad"},NOW)
            self.assertEqual(chat.r14_local_job(t,OWNER,NOW)["state"],"WAITING_DRAFT")
        self.assertFalse(t.items)

    def test_export_private_bound_template_without_approval(self):
        t=Table()
        lane=chat.r12_lane_build(command(),{},NOW)
        t.items[OWNER+"#r12-content-execution#2026-12-22"]={"status":"COMPLETE","data":json.dumps(lane)}
        before=json.dumps(t.items,sort_keys=True)
        with patch.dict("os.environ",{"ANALYTICS_OWNER":OWNER,"ANALYTICS_LIVE_ENABLED":"true"}):
            response=chat.r5_business_operation(t,OWNER,{"action":"r14_local_job_pull"},NOW)
            self.assertEqual(response["statusCode"],200)
            out=json.loads(response["body"])
            self.assertEqual(out["state"],"DRAFT_AVAILABLE")
            self.assertEqual(out["job_sha256"],chat.fingerprint(out["job"]))
            self.assertEqual(out["job"]["template"]["episode"],"ep01")
            self.assertFalse(out["job"]["publication_authorized"])
            self.assertNotIn(OWNER,response["body"])
            self.assertEqual(before,json.dumps(t.items,sort_keys=True))

    def test_tampered_lane_never_exported(self):
        t=Table()
        lane=chat.r12_lane_build(command(),{},NOW)
        lane["stages"][3]["evidence"]["output"]["title"]="tampered"
        t.items[OWNER+"#r12-content-execution#2026-12-22"]={"status":"COMPLETE","data":json.dumps(lane)}
        with patch.dict("os.environ",{"ANALYTICS_OWNER":OWNER,"ANALYTICS_LIVE_ENABLED":"true"}):
            self.assertEqual(chat.r14_local_job(t,OWNER,NOW)["state"],"WAITING_DRAFT")
