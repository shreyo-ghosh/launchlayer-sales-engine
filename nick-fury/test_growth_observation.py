import unittest
from manager import growth_observation

class GrowthObservationTests(unittest.TestCase):
    def setUp(self):
        self.post={"id":"test-video","format":"VIDEO_UNCLASSIFIED","published":"2026-01-01T00:00:00+00:00",
                   "metrics":{"views":100,"shares":0}}
    def test_late_checkpoint_retains_actual_age(self):
        r=growth_observation("YouTube",self.post,"2026-01-02T03:00:00+00:00")
        self.assertEqual(r["age_hours"],27)
        self.assertEqual(r["checkpoint_hours"],24)
        self.assertEqual(r["views"],100)
        self.assertEqual(r["post_id"],"test-video")
        self.assertIsNone(r["reach"])
        self.assertEqual(r["shares"],0)
        self.assertIsNone(r["stayed_to_watch"])
        self.assertIsNone(r["feed_exposure"])
        self.assertIsNone(r["engaged_views"])
    def test_outside_window(self):
        r=growth_observation("YouTube",self.post,"2026-01-01T06:00:00+00:00")
        self.assertIsNone(r["checkpoint_hours"])
    def test_invalid_time(self):
        self.assertIsNone(growth_observation("YouTube",self.post,"2025-12-31T23:00:00+00:00"))
        self.assertIsNone(growth_observation("YouTube",self.post,"2026-01-02T00:00:00"))
    def test_missing_counts_not_zero(self):
        self.post["metrics"]={}
        r=growth_observation("Instagram",self.post,"2026-01-01T01:00:00+00:00")
        self.assertIsNone(r["views"])
        self.assertEqual(r["checkpoint_hours"],1)
