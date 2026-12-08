import unittest
from worker_release_preview import validate_config,config_digest,FUNCTION,ACCOUNT,REGION
class WorkerPreviewTest(unittest.TestCase):
    def test_review_only(self):
        owner="user#synthetic"
        c={"FunctionArn":f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:{FUNCTION}","FunctionName":FUNCTION,"State":"Active","LastUpdateStatus":"Successful","Runtime":"python3.12","PackageType":"Zip","Handler":"native_sales_tick.handler","Role":f"arn:aws:iam::{ACCOUNT}:role/{FUNCTION}","RevisionId":"test","Environment":{"Variables":{"NATIVE_CRM_OWNER":owner,"NATIVE_SEND_ENABLED":"false"}}}
        validate_config(c,owner)
        self.assertEqual(len(config_digest(c)),64)
        c["Environment"]["Variables"]["NATIVE_SEND_ENABLED"]="true"
        with self.assertRaises(PermissionError):validate_config(c,owner)
