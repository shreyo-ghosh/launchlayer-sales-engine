import io
import json
import os
import sys
import unittest
from unittest.mock import Mock, patch
from pathlib import Path
from src import instagram as ig, friday_cloud as f

UNIFIED = json.dumps({"schema": 2, "login": "unified", "api_host": "graph.facebook.com",
                      "access_token": "EAAG-unified", "ig_user_id": ig.ACCOUNT_ID})


class LegacyInstagramOff(unittest.TestCase):
    def review(self, env):
        names = []
        ssm = Mock()

        def get_parameter(Name, WithDecryption=True):
            names.append(Name)
            raise RuntimeError("no AWS in tests")
        ssm.get_parameter.side_effect = get_parameter
        boto3 = Mock()
        boto3.client.return_value = ssm
        boto3.resource.return_value.Table.return_value.get_item.return_value = {}
        context = Mock(invoked_function_arn="arn:aws:lambda:ap-south-1:197517025619:function:launchlayer-friday")
        context.get_remaining_time_in_millis.return_value = 900000
        with patch.dict(sys.modules, {"boto3": boto3}), patch.dict(os.environ, env, clear=True), \
                patch.object(f, "review") as review:
            f.handler({"action": "review"}, context)
        saved = json.loads(boto3.resource.return_value.Table.return_value.put_item.call_args.kwargs["Item"]["data"])
        return names, review.call_args.args[5], saved

    def test_review_never_reads_the_instagram_token_without_the_flag(self):
        for env in ({"TABLE": "t", "ACCESS_HASH": "h"}, {"TABLE": "t", "ACCESS_HASH": "h", "LEGACY_INSTAGRAM_ENABLED": "yes"}):
            names, ig_arg, saved = self.review(env)
            self.assertNotIn("/launchlayer/instagram/access-token", names)
            self.assertIsNone(ig_arg)
            self.assertIn("handled by the Avengers", saved["instagram_status"])

    def test_unified_credential_is_read_only_in_the_legacy_module(self):
        with patch.object(ig, "urlopen", Mock(side_effect=AssertionError("must not send"))):
            with self.assertRaises(PermissionError):
                ig.api(UNIFIED, "17/replies", payload={"message": "hi"})
            with self.assertRaises(PermissionError):
                ig.api(UNIFIED, ig.ACCOUNT_ID + "/media_publish", payload={"creation_id": "1"})
        seen = []

        def urlopen(req, timeout=None):
            seen.append((req.full_url, req.get_method()))
            return io.BytesIO(b'{"id": "17841476097716229", "username": "launchlayer.tech"}')
        with patch.object(ig, "urlopen", urlopen):
            self.assertEqual(ig.verify(UNIFIED), ig.ACCOUNT_ID)
        self.assertEqual(seen, [("https://graph.facebook.com/v25.0/17841476097716229?fields=id%2Cusername", "GET")])

    def test_rule_is_disabled_and_token_grant_removed_in_terraform(self):
        tf = (Path(__file__).resolve().parents[1] / "infra" / "friday.tf").read_text()
        rule = tf[tf.index('resource "aws_cloudwatch_event_rule" "review"'):]
        self.assertIn('state = "DISABLED"', rule[:rule.index("\n}")])
        self.assertNotIn("instagram/access-token", tf)


class Instagram(unittest.TestCase):
    @patch.object(ig,"api")
    def test_wrong_profile(self, api):
        api.return_value={"username":"other","user_id":"12"}
        with self.assertRaises(ValueError):
            ig.verify("token")

    @patch.object(ig,"api")
    def test_community(self, api):
        p=dict(channel="Instagram",posted_id="33",state="scheduled",provider="instagram",at="2026-12-07")
        c={"id":"17","from":{"id":"47","username":"viewer"},"text":"question"}
        api.side_effect=[dict(data=[dict(id="33",username=ig.HANDLE,like_count=5)]),
                         dict(data=[dict(c,hidden=True),dict(c,replies={"data":[{}]}),c]),
                         dict(data=[]),dict(id="100")]
        ig.observe("token","12",[p],f.datetime.now(f.IST),lambda _:True,lambda _:"answer")
        self.assertEqual(p["latest"]["likes"],5)
        self.assertEqual(api.call_count,4)
        self.assertEqual(api.call_args.args[1],"17/replies")

    @patch.object(ig,"api")
    def test_reel(self, api):
        data=dict(posts=[dict(channel="Instagram",state="published",at="2026-12-01T19:00:00+05:30")])
        now=f.datetime(2026,12,8,13,30,tzinfo=f.IST)
        args=(lambda _:True,"token","12",f.VIDEOS,lambda _:Path("docs/videos/cost.mp4").read_bytes())
        api.side_effect=[dict(id="123"),dict(status_code="IN_PROGRESS"),dict(status_code="FINISHED"),dict(id="555")]
        ig.reel(data,now,*args)
        self.assertIn("reel_container",data)
        ig.reel(data,now.replace(hour=19),*args)
        self.assertEqual(len(data["posts"]),1)
        ig.reel(data,now.replace(hour=19),*args)
        self.assertEqual(data["posts"][-1]["posted_id"],"555")
        self.assertEqual(data["posts"][-1]["state"],"scheduled")
        self.assertNotIn("reel_container",data)
