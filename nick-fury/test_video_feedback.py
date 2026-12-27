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


    def test_receipt_experiment_binding_and_measured_outcome(self):
        import hawkeye as h
        from test_hawkeye_native_campaign import asset,sign_proof
        t=Table()
        a=asset(at=NOW-timedelta(hours=24))
        exp={"brief_sha256":"a"*64,"topic":"Kubernetes","variable":"Opening hook","baseline_video_id":"bcdefghijkl"}
        a["native_payload"].update(schema=2,experiment=exp)
        fp=h.digest({k:a[k] for k in ("channel","kind","native_payload")})
        a["fingerprint"]=fp
        for key in h.REVIEWER_ROLES:
            a[key]=sign_proof(a,fp,key,issued_at=NOW-timedelta(days=3),expires_at=NOW+timedelta(days=3))
        a["thor_opening_review"]["fingerprint"]=fp
        with self.assertRaises(ValueError):h.validate_approved_assets([a],now=NOW)
        a["thor_experiment_review"]={"fingerprint":fp,"experiment_sha256":h.digest(exp),"reviewer":"THOR","stage":"FINAL_MEDIA","conforms":True,"evidence":"Actual terminal symptom appears at second zero."}
        self.assertEqual(h.validate_approved_assets([a],now=NOW),m.validate_pepper_assets([a]))
        h.stage_native_campaign(t,NOW.date().isoformat(),NOW-timedelta(days=2),[a],h.digest([a]))
        t.put_item({"pk":"nickfury#autonomy#published-fp-v1#"+fp,"status":"PUBLISHED","channel":"YouTube","provider_post_id":"abcdefghijk"})
        h.record_native_observation(t,NOW,h.native_campaign_status(t,NOW),True)
        posts=[{"id":ident,"format":"SHORTS","published":(NOW-timedelta(hours=24)).isoformat(),"metrics":{"views":views}} for ident,views in (("abcdefghijk",100),("bcdefghijkl",25))]
        c.analytics_run(t,NOW.date().isoformat(),"1100",NOW,{"YouTube":lambda now:{"state":"OBSERVED","posts":posts,"account":{}}},lambda:NOW)
        feedback=m.video_feedback(t,(NOW+timedelta(days=1)).date().isoformat())["YouTube"]
        self.assertEqual(feedback["experiment_outcomes"][0]["views_change"],75)
        self.assertEqual(feedback["experiment_outcomes"][0]["asset_fingerprint"],fp)
        self.assertEqual(feedback["videos"][0]["checkpoint_status"]["48"],"AWAITING_OBSERVATION")
        a["thor_experiment_review"]["experiment_sha256"]="0"*64
        with self.assertRaises(ValueError):h.validate_approved_assets([a],now=NOW)

    def test_late_capture_is_available_without_changing_legacy_cadence(self):
        t=Table()
        now=NOW.replace(hour=20)
        out=c.analytics_run(t,now.date().isoformat(),"2000",now,{"YouTube":lambda unused:{"state":"OBSERVED","account":{},"posts":[]}},lambda:now)
        self.assertEqual(out["status"],"OBSERVED")
        self.assertEqual(m.social_day(t,now.date().isoformat())["expected"],4)
