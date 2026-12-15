import json
import unittest
from datetime import datetime
from unittest.mock import Mock

import captain_america
import doctor_strange
import iron_man


class BudgetGuard(unittest.TestCase):
    def check_all(self, table, expected):
        now = datetime(2026, 12, 31, 12, tzinfo=captain_america.IST)
        self.assertEqual(captain_america._budget_allows_ai_ca(table, now, 1), expected)
        for specialist in (doctor_strange, iron_man):
            self.assertEqual(specialist._autonomy_allows_ai(table, now, 1)[0], expected)

    def test_estimate_at_90_percent_stops_all_three(self):
        table = Mock()
        for actual, expected in [(26_999_998, True), (26_999_999, False)]:
            table.get_item.return_value = {"Item": {"data": json.dumps({"schema":1,"month":"2026-12","millipaise": actual})}}
            self.check_all(table, expected)

    def test_absent_month_allowed_but_corrupt_meter_denied(self):
        table = Mock()
        table.get_item.return_value = {}
        self.check_all(table, True)
        valid = {"schema": 1, "month": "2026-12", "millipaise": 0}
        invalid = [{}, {"schema": 1, "month": "2026-12"}, dict(valid, month="2026-11"),
                   dict(valid, schema=True), dict(valid, schema=2)]
        invalid.extend(dict(valid, millipaise=value) for value in [-1, 0.1, False, "0", None])
        rows = [{}, {"data": ""}, {"data": "{"}] + [{"data": json.dumps(item)} for item in invalid]
        for row in rows:
            with self.subTest(row=row):
                table.get_item.side_effect = lambda Key, ConsistentRead: (
                    {"Item": row} if "#spend-v1#" in Key["pk"] else {})
                self.check_all(table, False)

    def test_unreadable_meter_blocks_paid_ai(self):
        table = Mock()
        table.get_item.side_effect = RuntimeError("unavailable")
        self.check_all(table, False)
