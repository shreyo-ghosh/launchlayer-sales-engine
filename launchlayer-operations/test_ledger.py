import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ledger import PAGE, instant, run


class LedgerTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "test.db"
        self.now = instant("2026-12-07T08:30:00+05:30")
        self.slot = dict(action="reserve", at="2026-12-07T04:30:00Z", text="Drill",
                         monthly_remaining=11, queue_remaining=2, horizon="2026-12-13T23:59:59Z")

    def call(self, **data):
        return run({"page": PAGE, **data}, self.path, self.now)

    def published(self, day):
        return self.call(action="observe", state="published", at=f"2026-12-{day:02}T05:00:00Z",
                         text=f"Article {day}", group=str(day), post=f"post-{day}")

    def test_concurrent_reservations_and_uncertain_outcome(self):
        with ThreadPoolExecutor(max_workers=5) as pool:
            results = list(pool.map(lambda _: self.call(**self.slot), range(10)))
        self.assertEqual(sum(r["decision"] == "reserved" for r in results), 1)
        self.assertEqual(self.call(**{**self.slot, "at":"2026-12-09T04:30:00Z", "text":"new"})["decision"], "hold")

    def test_delayed_publication(self):
        key = self.call(**self.slot)["id"]
        self.call(action="observe", group="p", state="scheduled", text="Drill", at=self.slot["at"])
        self.assertEqual(self.call(**self.slot)["decision"], "hold")
        self.call(action="observe", group="p", state="published", post="post-7",
                  text="Drill", at="2026-12-07T19:05:00Z")
        rows = self.call(action="list")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["id"], key)
        self.assertTrue(rows[0]["at_ist"].startswith("2026-12-08"))
        self.assertEqual(self.call(**{**self.slot, "at":"2026-12-09T04:30:00Z", "text":" DRILL "})["decision"], "hold")

    def test_rollover(self):
        for day in (1, 3, 5):
            self.published(day)
        self.assertEqual(self.call(**self.slot)["decision"], "hold")
        self.assertEqual(self.call(**{**self.slot, "at":"2026-12-08T04:30:00Z"})["decision"], "reserved")

    def test_replies(self):
        args = dict(action="reply", post="post-4", parent="comment-22")
        with self.assertRaises(ValueError):
            self.call(**args)
        self.published(4)
        key = self.call(**args)["id"]
        self.assertEqual(self.call(**args)["decision"], "hold")
        self.call(action="confirm_reply", id=key)
        self.assertEqual(self.call(**args)["decision"], "hold")

    def test_identity_and_quota(self):
        with self.assertRaises(ValueError):
            self.call(page="other", **self.slot)
        for field in ("monthly_remaining", "queue_remaining"):
            self.assertEqual(self.call(**{**self.slot, field:0})["decision"], "hold")

    def test_actual_age_and_unknown_outcomes(self):
        self.published(4)
        self.call(action="measure", group="4", impressions=55, clicks=0, comments=0, evidence="admin table")
        self.now = instant("2026-12-07T13:30:00+05:30")
        review = self.call(action="review")[0]
        self.assertEqual(review["checkpoints"], {24:"missed", 72:"due", 168:"upcoming"})
        self.assertIsNone(review["latest"]["bookings"])
        self.assertIn("specific buyer problem", review["next_test"])
        self.call(action="measure", group="4", impressions=60, clicks=1, evidence="admin table")
        review = self.call(action="review")[0]
        self.assertEqual(review["checkpoints"][72]["impressions"], 60)
        self.assertIn("destination", review["next_test"])

    def test_no_attribution_without_evidence(self):
        self.published(4)
        with self.assertRaises(ValueError):
            self.call(action="measure", group="4", bookings=1, evidence="untagged meeting")
        self.call(action="measure", group="4", bookings=1, evidence="Calendly", attribution="matched slug")
        self.assertIn("attributed conversion", self.call(action="review")[0]["next_test"])

    def test_no_scheduled_post_metrics(self):
        self.call(action="observe", group="p", state="scheduled", text="Drill", at=self.slot["at"])
        with self.assertRaises(ValueError):
            self.call(action="measure", group="p", impressions=0, evidence="queue")
        self.assertFalse(self.call(action="review")[0]["delivery_check_due"])
        self.now = instant("2026-12-07T13:30:00+05:30")
        self.assertTrue(self.call(action="review")[0]["delivery_check_due"])

    def test_follow_up_uses_actual_delivery_and_observation(self):
        self.call(action="observe", group="p", state="scheduled", text="Test", at=self.slot["at"])
        follow_up = {**self.slot, "at":"2026-12-09T04:30:00Z", "learn_from":"p"}
        self.assertEqual(self.call(**follow_up)["decision"], "hold")
        self.now = instant("2026-12-07T13:30:00+05:30")
        self.call(action="observe", group="p", state="published", text="Test",
                  at="2026-12-07T05:30:00Z", post="live")
        self.call(action="measure", group="p", impressions=4, evidence="early feed")
        self.now = instant("2026-12-08T10:30:00+05:30")
        self.assertEqual(self.call(**follow_up)["due"], "2026-12-08T11:00:00+05:30")
        self.now = instant("2026-12-08T13:30:00+05:30")
        self.assertEqual(self.call(**follow_up)["decision"], "hold")
        self.call(action="measure", group="p", comments=2, evidence="admin comments")
        result = self.call(**follow_up)
        self.assertEqual(result["decision"], "reserved")
        self.assertIn("threads", result["next_test"])
        self.assertEqual(self.call(**follow_up)["decision"], "hold")
