import unittest
from datetime import timedelta
from unittest.mock import Mock
import captain_america as c
import manager as m
import doctor_strange as d
import spiderman as s
from test_social_checkpoints import Table, NOW

class VideoFeedbackTests(unittest.TestCase):
    def test_delayed_analytics_not_live_counters(self):
        post={"id":"abcdefghijk","published":(NOW-timedelta(days=4)).isoformat(),"format":"VIDEO_UNCLASSIFIED"}
        def read(url, token):
            self.assertIn("video%3D%3Dabcdefghijk",url)
            if "elapsedVideoTimeRatio" in url:
                names=["elapsedVideoTimeRatio","audienceWatchRatio","relativeRetentionPerformance"]
                rows=[[.05,.55,.4],[.5,.25,.2]]
            else:
                self.assertNotIn("dimensions=",url)
                names=["views","engagedViews","averageViewDuration","averageViewPercentage"]
                rows=[[90,30,12.5,45.0]]
            return {"columnHeaders":[{"name":x} for x in names],"rows":rows}
        detail=c.youtube_video_detail(post,NOW,"fake",read)
        self.assertEqual(post["format"],"VIDEO_UNCLASSIFIED")
        self.assertEqual(detail["metrics"]["engaged_views"],30)
        self.assertEqual(detail["retention"][0]["watch_ratio"],.55)
        self.assertNotIn("metrics",post)

    def test_new_upload_pending_without_calls(self):
        post={"id":"abcdefghijk","published":NOW.isoformat()}
        read=Mock()
        self.assertEqual(c.youtube_video_detail(post,NOW,"fake",read)["state"],"PENDING")
        read.assert_not_called()

    def test_feedback_drives_prompt(self):
        table=Table()
        def source(now):
            return {"state":"OBSERVED","account":{},"posts":[
                {"id":"abcdefghijk","title":"Kubernetes lab","format":"SHORTS","published":(NOW-timedelta(hours=24)).isoformat(),"metrics":{"views":100},"detail":{"source":"youtube_analytics_api","state":"OBSERVED","metrics":{"average_view_duration":12},"retention":[{"position":.05,"watch_ratio":.55}]}},
                {"id":"bcdefghijkl","title":"Terraform lab","format":"SHORTS","published":(NOW-timedelta(hours=24)).isoformat(),"metrics":{"views":20}}]}
        day=NOW.date().isoformat()
        c.analytics_run(table,day,"1100",NOW,{"YouTube":source},lambda:NOW)
        next_day=(NOW+timedelta(days=1)).date().isoformat()
        summary=m.social_strategy_evidence(table,next_day)
        f=summary["channels"]["YouTube"]["video_feedback"]
        self.assertEqual(f["comparisons"][0]["leading_video_id"],"abcdefghijk")
        self.assertEqual(f["creative_experiments"][0]["variable"],"Opening hook")
        self.assertEqual(f["videos"][0]["checkpoints"]["24"]["age_hours"],24)
        history=d.social_history({"previous_day_social":summary},NOW+timedelta(days=1))
        self.assertEqual(history[0]["kind"],"native_social_checkpoint_summary")
        self.assertTrue(any(x["kind"]=="pepper_video_feedback" for x in history))
        brief={k:"example" for k in ("selected_signal","audience","offer","campaign_objective","problem_hypothesis","creative_direction","cta","channels","experiment","limitations")}
        brief["measurement"]={"used_observations":history}
        self.assertIn("audience_performance_evidence",s.prompt_for(brief))
        self.assertNotIn("Kubernetes lab",s.prompt_for(brief))
        self.assertFalse(f["publication_authorized"])

    def test_ambiguous_labels_and_invalid_metrics(self):
        self.assertIsNone(m.video_topic("AWS and Kubernetes"))
        self.assertIsNone(m.video_detail({"detail":{"source":"youtube_analytics_api","metrics":{"engaged_views":True}}})["metrics"]["engaged_views"])

