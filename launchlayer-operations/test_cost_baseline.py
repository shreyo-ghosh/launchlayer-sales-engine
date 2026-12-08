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

    def test_tagged_cost_requires_active_tag(self):
        client=Mock();now=datetime(2026,12,8,tzinfo=timezone.utc)
        client.list_cost_allocation_tags.return_value={"CostAllocationTags":[]}
        with self.assertRaises(ValueError):c.report(client,now,project_tagged=True)
        client.get_cost_and_usage.assert_not_called()
        client.list_cost_allocation_tags.return_value={"CostAllocationTags":[{"TagKey":"Project","Status":"Active"}]}
        client.get_cost_and_usage.return_value={"ResultsByTime":[{"TimePeriod":{"Start":"2026-12-01","End":"2026-12-08"},"Total":{"UnblendedCost":{"Amount":"0.25","Unit":"USD"}},"Estimated":True}]}
        r=c.report(client,now,project_tagged=True)
        self.assertIn("untagged",r["scope"])
        self.assertIn("UNVERIFIED",r["budget_compliance"])
        self.assertEqual(client.get_cost_and_usage.call_args.kwargs["Filter"]["Tags"]["Values"],["LaunchLayer"])
