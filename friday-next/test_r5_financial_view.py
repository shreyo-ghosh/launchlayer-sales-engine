import unittest,json
from datetime import datetime,timezone
import chat
class Table:
    def get_item(self,Key,**kw):
        if not Key["pk"].endswith("#crm-v1"):return {}
        data={"schema":1,"companies":{},"contacts":{},"activities":{},"deals":{"a":{"stage":"WON","amount":"100.50","currency":"USD"},"b":{"stage":"WON","amount":None,"currency":"INR"},"c":{"stage":"PROPOSAL","name":"Synthetic proposal","amount":"20000","currency":"INR"}}}
        return {"Item":{"rev":1,"data":json.dumps(data)}}
    def put_item(self,**kw):raise AssertionError("view must not write")
class FinanceViewTest(unittest.TestCase):
    def test_separate_cash_and_pipeline(self):
        r=json.loads(chat.r5_business_operation(Table(),"user#synthetic",{"action":"r5_business_view"},datetime.now(timezone.utc))["body"])
        self.assertEqual(r["stages"]["WON"],{"count":2,"known_value":{"USD":"100.50"},"missing_value":1})
        self.assertEqual(r["stages"]["PROPOSAL"]["known_value"],{"INR":"20000"})
        self.assertIsNone(r["cash_received"]);self.assertIsNone(r["project_cost_inr"])
        self.assertEqual(r["budget_target_inr"],300)
