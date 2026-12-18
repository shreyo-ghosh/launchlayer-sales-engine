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
                           ("15:29:59", "1500"), ("19:31", "1930"), ("20:00", "2000")]:
            self.assertEqual(self.dispatch(time), {"analytics_slot": slot, "analytics_dispatch": "ACCEPTED"})
            args = self.factory.return_value.invoke.call_args.kwargs
            self.assertEqual(json.loads(args["Payload"]), {
                "action": "captain_america_analytics", "day": "2026-12-14", "slot": slot})
        for time in ["06:59", "07:30", "11:30", "15:30", "19:29", "20:30"]:
            self.assertEqual(self.dispatch(time), {})
        self.assertEqual(self.table.get_item.call_count, 5)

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

    def test_buyer_window_claim_and_failure(self):
        os.environ["BLACK_WIDOW_FUNCTION"] = "widow"
        def dispatch(minute):
            now = datetime(2026, 12, 14, 7, minute, tzinfo=m.IST)
            return m.dispatch_buyers(self.table, now.astimezone(timezone.utc), self.factory)
        self.assertEqual(dispatch(14), {})
        self.table.get_item.assert_not_called()
        self.table.get_item.side_effect = [RuntimeError(), {"Item":{"status":"RUNNING"}}, {}]
        self.assertEqual(dispatch(15), {"buyer_dispatch":"FAILED"})
        self.assertEqual(dispatch(16), {"buyer_dispatch":"ALREADY_CLAIMED"})
        self.assertEqual(dispatch(17), {"buyer_dispatch":"ACCEPTED"})
        self.factory.return_value.invoke.assert_called_once()
        self.assertEqual(json.loads(self.factory.return_value.invoke.call_args.kwargs["Payload"]),
                         {"day":"2026-12-14", "action":"black_widow_buyers"})

    def test_buyer_dispatch_survives_analytics_and_editorial_failure(self):
        os.environ["BLACK_WIDOW_FUNCTION"] = "widow"
        self.table.get_item.side_effect = [RuntimeError(), {}]
        with patch("manager.datetime") as clock, patch("boto3.resource") as resource, \
                patch("boto3.client", self.factory), patch("manager.tick", side_effect=RuntimeError()):
            clock.now.return_value = datetime(2026, 12, 14, 7, 15, tzinfo=m.IST)
            resource.return_value.Table.return_value = self.table
            with self.assertRaises(RuntimeError):
                m.handler({"action":"nick_fury_tick"}, None)
            self.factory.return_value.invoke.assert_called_once()
            self.assertEqual(self.factory.return_value.invoke.call_args.kwargs["FunctionName"], "widow")

    def test_unreadable_editorial_result_prevents_invoke_but_preserves_other_work(self):
        os.environ["DOCTOR_STRANGE_FUNCTION"] = "doctor"
        plan = {"status":"MANAGED","day":"2026-12-14","next_assignment":"strategy"}
        with patch("manager.datetime") as clock, patch("boto3.resource") as resource, \
                patch("boto3.client", self.factory), patch("manager.tick", return_value=plan), \
                patch("manager.read_result", side_effect=RuntimeError()), patch("manager.revision_dispatch", return_value=None) as rev:
            clock.now.return_value = datetime(2026, 12, 14, 7, 15, tzinfo=m.IST)
            resource.return_value.Table.return_value = self.table
            result = m.handler({"action":"nick_fury_tick"}, None)
            self.assertEqual(result["strategy_dispatch"], "FAILED")
            self.assertEqual(result["analytics_dispatch"], "ACCEPTED")
            self.factory.return_value.invoke.assert_called_once()
            rev.assert_called_once()

