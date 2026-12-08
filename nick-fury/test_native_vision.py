import json
import unittest
from unittest.mock import Mock
from datetime import datetime,timezone
import vision as v
NOW=datetime(2026,12,8,10,tzinfo=timezone.utc)
class NativeVisionTests(unittest.TestCase):
    def test_missing_migration_is_unknown(self):
        t=Mock();t.get_item.return_value={}
        self.assertEqual(v.native_crm(t,"user#synthetic",NOW,[]),{"state":"NOT_MIGRATED"})
    def test_tagged_native_wins_not_cash(self):
        t=Mock();deals={"a":{"stage":"WON","closed_at":NOW.isoformat(),"campaign":"ll-li-2026-12-07","currency":"INR","amount":"15000"},"b":{"stage":"WON","closed_at":NOW.isoformat(),"campaign":"","currency":"USD","amount":"50"}}
        t.get_item.return_value={"Item":{"data":json.dumps({"schema":1,"deals":deals})}}
        r=v.native_crm(t,"user#synthetic",NOW,[{"campaign":"ll-li-2026-12-07","published_at":"2026-12-07T10:00:00+00:00"}])
        self.assertEqual((r["closed_won_deals"],r["matched_wins"],r["attributed_deal_value"]),(2,1,{"INR":"15000"}))
        self.assertNotIn("cash_received",r)
        t.get_item.assert_called_once_with(Key={"pk":"user#synthetic#crm-v1"},ConsistentRead=True)
