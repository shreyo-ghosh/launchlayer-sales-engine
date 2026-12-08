import unittest
from datetime import datetime,timezone
from unittest.mock import Mock
import cost_baseline as c
class CostTests(unittest.TestCase):
    def test_scope_and_unknown(self):
        client=Mock()
        now=datetime(2026,12,8,tzinfo=timezone.utc)
        client.get_cost_and_usage.return_value={"ResultsByTime":[{"TimePeriod":{"Start":"2026-12-01","End":"2026-12-08"},"Total":{"UnblendedCost":{"Amount":"1.25","Unit":"USD"}},"Estimated":True}]}
        r=c.report(client,now)
        self.assertEqual(r["amount"],"1.25")
        self.assertTrue(r["estimated"])
        self.assertIn("UNVERIFIED",r["budget_compliance"])
        client.get_cost_and_usage.return_value={}
        with self.assertRaises(ValueError):c.report(client,now)
