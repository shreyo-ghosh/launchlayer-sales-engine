import json
import os
import unittest
from datetime import datetime, timezone
from unittest.mock import Mock, patch

import manager as m


@patch.dict(os.environ, {"WORKFLOW_TABLE": "workflow", "LEGACY_TABLE": "legacy",
                         "CAPTAIN_AMERICA_FUNCTION": "captain"}, clear=True)
class AnalyticsDispatchTests(unittest.TestCase):
    def setUp(self):
        self.table = Mock()
        self.table.get_item.return_value = {}
        self.factory = Mock()
        self.factory.return_value.invoke.return_value = {"StatusCode": 202}

    def dispatch(self, time):
        now = datetime.fromisoformat("2026-12-14T" + time + "+05:30")
        return m.dispatch_analytics(self.table, now.astimezone(timezone.utc), self.factory)

    def test_delayed_ist_ticks(self):
        for time, slot in [("07:15", "0700"), ("11:01", "1100"),
                           ("15:29:59", "1500"), ("19:31", "1930")]:
            self.assertEqual(self.dispatch(time), {"analytics_slot": slot, "analytics_dispatch": "ACCEPTED"})
            args = self.factory.return_value.invoke.call_args.kwargs
            self.assertEqual(json.loads(args["Payload"]), {
                "action": "captain_america_analytics", "day": "2026-12-14", "slot": slot})
        for time in ["06:59", "07:30", "11:30", "15:30", "19:29", "20:00"]:
            self.assertEqual(self.dispatch(time), {})
        self.assertEqual(self.table.get_item.call_count, 4)

    def test_recovery_only_when_no_claim(self):
        self.table.get_item.side_effect = [RuntimeError(), {}, {"Item": {"status": "RUNNING"}}]
        self.assertEqual(self.dispatch("07:00")["analytics_dispatch"], "FAILED")
        self.assertEqual(self.dispatch("07:15")["analytics_dispatch"], "ACCEPTED")
        self.assertEqual(self.dispatch("07:16")["analytics_dispatch"], "ALREADY_CLAIMED")
        self.factory.return_value.invoke.assert_called_once()

    def test_editorial_failure_does_not_suppress_checkpoint(self):
        with patch("manager.datetime") as clock, patch("boto3.resource") as resource, \
                patch("boto3.client", self.factory), patch("manager.tick", side_effect=RuntimeError()):
            clock.now.return_value = datetime(2026, 12, 14, 7, 15, tzinfo=m.IST)
            resource.return_value.Table.return_value = self.table
            with self.assertRaises(RuntimeError):
                m.handler({"action": "nick_fury_tick"}, None)
            self.factory.return_value.invoke.assert_called_once()
