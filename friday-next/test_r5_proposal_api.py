import unittest,json
from datetime import datetime,timezone
import chat
class Table:
    def get_item(self,Key,**kw):
        return {"Item":{"rev":1,"data":json.dumps({"schema":1,"companies":{},"contacts":{},"activities":{},"deals":{"d":{"name":"Synthetic pilot","stage":"DISCOVERY","currency":"INR"}}})}}
    def put_item(self,**kw):raise AssertionError("preview must not write")
class ProposalApiTest(unittest.TestCase):
    def test_preview_margin_and_currency(self):
        q={"action":"r5_proposal_preview","deal_id":"d","scope":"Review agreed synthetic cloud environment","deliverables":"Prioritized assessment and handover","price":"40000.00","delivery_cost":"30000","min_margin_pct":"30","currency":"INR"}
        result=json.loads(chat.r5_business_operation(Table(),"user#synthetic",q,datetime.now(timezone.utc))["body"])
        self.assertEqual(result["margin_pct"],"25.00")
        self.assertFalse(result["margin_met"])
        self.assertFalse(result["send_authorized"])
        with self.assertRaises(ValueError):chat.r5_business_operation(Table(),"user#synthetic",dict(q,currency="USD"),datetime.now(timezone.utc))
