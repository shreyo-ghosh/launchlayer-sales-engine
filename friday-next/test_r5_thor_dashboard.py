import unittest
from datetime import datetime,timezone
import chat
class EmptyTable:
    def get_item(self,**kw):return {}
    def put_item(self,**kw):raise AssertionError("review cannot write")
class ThorDashboardTest(unittest.TestCase):
    def test_unknown_is_not_zero(self):
        r=chat.r5_thor_view(EmptyTable(),"user#synthetic",datetime(2026,12,8,12,tzinfo=timezone.utc))
        self.assertIsNone(r["fresh_leads"]);self.assertIsNone(r["open_deals"])
        self.assertEqual(r["slots"][0]["state"],"NOT_OBSERVED")
        self.assertEqual(r["independent_closures"],0)
        self.assertFalse(r["send_authorized"])
