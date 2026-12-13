import unittest
from datetime import datetime
from chat import IST, pepper_growth_scorecard


class PepperGrowthScorecardTests(unittest.TestCase):
    now=datetime(2026,12,14,12,tzinfo=IST)

    def test_fresh_zero_stale_manual_and_missing(self):
        result=pepper_growth_scorecard({
            "YouTube":{"status":"ok","source":"youtube_analytics_api","fetched_at":self.now.isoformat(),
                       "metrics":{"views_28d":0,"subscribers_net_28d":-2}},
            "Instagram":{"status":"stale","metrics":{"views_28d":200}},
            "LinkedIn":{"status":"manual","metrics":{"followers":2,"impressions_total":70}},
        },{},self.now)
        rows=lambda name:{r["metric"]:r for r in result["channels"][name]["metrics"]}
        self.assertEqual(rows("YouTube")["views_28d"]["value"],0)
        self.assertEqual(rows("YouTube")["views_28d"]["state"],"CURRENT_PROVIDER")
        self.assertEqual(rows("YouTube")["subscribers_net_28d"]["value"],-2)
        self.assertEqual(rows("YouTube")["avg_viewed_pct"]["state"],"UNKNOWN")
        self.assertEqual(rows("Instagram")["views_28d"]["state"],"HISTORICAL_ONLY")
        self.assertEqual(rows("LinkedIn")["followers"]["state"],"OWNER_REPORTED")
        self.assertIsNone(rows("LinkedIn")["impressions_total"]["value"])
        self.assertIsNone(result["sprint_progress"])
        self.assertFalse(result["publish_authorized"])
        self.assertFalse(result["send_authorized"])

    def test_studio_owner_evidence_not_provider(self):
        result=pepper_growth_scorecard({},{"YouTube":{"stayed_to_watch_pct":65,"observed_at":"2026-12-13"}},self.now)
        self.assertEqual(result["studio_evidence"]["stayed_to_watch_pct"]["state"],"OWNER_REPORTED")
        self.assertIsNone(result["studio_evidence"]["ctr_pct"]["value"])
        self.assertEqual(result["studio_evidence"]["ctr_pct"]["state"],"REQUIRES_STUDIO")

    def test_outside_sprint(self):
        for d in (13,21):
            self.assertEqual(pepper_growth_scorecard({}, {}, datetime(2026,12,d,12,tzinfo=IST))["state"],"INACTIVE")
