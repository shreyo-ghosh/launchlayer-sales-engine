import json
import unittest
from datetime import timedelta

import manager as m
import captain_america as captain
import doctor_strange as strategy
from test_social_checkpoints import DAY, NOW, Table, source


class PepperEditorialTests(unittest.TestCase):
    def setUp(self):
        self.table = Table()
        self.today = NOW + timedelta(days=1)

    def collect(self, metrics, channel="YouTube", age=24):
        data = source(999)
        data["state"] = "PARTIAL"
        data["posts"][0].update(metrics=metrics, published=(NOW - timedelta(hours=age)).isoformat(),
                                format="REELS" if channel == "Instagram" else "VIDEO_UNCLASSIFIED",
                                title="private caption")
        captain.analytics_run(self.table, DAY, "1100", NOW, {channel: lambda _: data}, lambda: NOW)

    def report(self):
        social = m.social_strategy_evidence(self.table, self.today.date().isoformat())
        plan = {"previous_day_social": social, "tasks": [], "day": self.today.date().isoformat()}
        runtime = m.pepper_runtime_report(self.table, plan, self.today)
        self.assertFalse(runtime["publication_authorized"])
        self.assertFalse(runtime["editorial"]["publication_authorized"])
        return plan, runtime["editorial"]["channels"]

    def test_zero_is_measured_and_reaches_strategy(self):
        self.collect({"views": 10, "comments": 0})
        plan, channels = self.report()
        decision = channels["YouTube"]
        self.assertEqual(decision["action"], "TEST_CTA")
        self.assertEqual(decision["evidence"]["comments"], 0)
        self.assertEqual(decision["evidence"]["views"], 10)
        self.assertEqual(strategy.social_history(plan, self.today)[0]["editorial_decision"], decision)
        self.assertNotIn("private caption", json.dumps(decision))
        self.assertIsNone(channels["LinkedIn"]["evidence"])
        stale = m.pepper_editorial_report(plan, self.today + timedelta(days=1))
        self.assertIsNone(stale["channels"]["YouTube"]["evidence"])

    def test_comments_require_review(self):
        self.collect({"views": 10, "comments": 1})
        self.assertEqual(self.report()[1]["YouTube"]["action"], "REVIEW_COMMENTS")

    def test_instagram_uses_saves(self):
        self.collect({"views": 10, "saved": 2, "comments": 0}, "Instagram", 30)
        decision = self.report()[1]["Instagram"]
        self.assertEqual(decision["action"], "TEST_CTA")
        self.assertEqual(decision["evidence"]["saved"], 2)
        self.assertIn("save prompt", decision["next_step"])

    def test_missing_invalid_or_unmatched_evidence(self):
        for views, comments, age in [(10, None, 24), (10, False, 24), (0, 0, 24),
                                     (None, 0, 24), (10, 0, 23), (10, 0, 31)]:
            with self.subTest(views=views, comments=comments, age=age):
                self.table = Table()
                self.collect({"views": views, "comments": comments}, age=age)
                self.assertEqual(self.report()[1]["YouTube"]["action"], "COLLECT_EVIDENCE")

    def test_rejected_report_cannot_drive_a_test(self):
        self.collect({"views": 10, "comments": 0})
        row = self.table.rows[m.analytics_key(DAY, "1100")]
        record = json.loads(row["data"])
        record["report_sha256"] = "0" * 64
        row["data"] = json.dumps(record)
        self.assertIsNone(self.report()[1]["YouTube"]["evidence"])
