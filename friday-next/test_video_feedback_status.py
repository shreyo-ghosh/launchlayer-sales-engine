import unittest
from chat import video_feedback_status, executive_answer

class VideoFeedbackStatusTests(unittest.TestCase):
    def test_missing_not_zero(self):
        self.assertEqual(video_feedback_status({}, "2026-12-19")["state"], "UNOBSERVED")

    def test_recorded_feedback_available_in_friday(self):
        v={"id":"abcdefghijk","topic":"Kubernetes","format":"SHORTS",
           "checkpoints":{"24":{"age_hours":24.5,"views":100}},
           "checkpoint_status":{"24":"MEASURED","48":"AWAITING_OBSERVATION"},
           "detail":{"metrics":{"engaged_views":30},"requested_end_date":"2026-12-16"}}
        row={"schema":"video_feedback_v1","state":"OBSERVED","videos":[v],
             "creative_experiments":[{"variable":"Opening hook","action":"Show the failure first.","video_id":v["id"]}],
             "experiment_outcomes":[{"video_id":v["id"],"baseline_video_id":"bcdefghijkl","variable":"Opening hook","checkpoint_hours":24,"views_change":20}]}
        plan={"previous_day_social":{"day":"2026-12-18","channels":{"YouTube":{"video_feedback":row}}}}
        f=video_feedback_status(plan,"2026-12-19")
        self.assertEqual(f["channels"]["YouTube"]["videos"][0]["analytics"]["engaged_views"],30)
        text=executive_answer("video feedback",{"video_feedback":f})
        self.assertIn("24h: 100 views",text)
        self.assertIn("20 signed view change",text)
        self.assertIn("not live",text)
