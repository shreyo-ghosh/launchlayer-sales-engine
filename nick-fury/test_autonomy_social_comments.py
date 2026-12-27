"""Unit tests for scheduled social auto-publish, comment auto-responder, escalations, and 90% budget hard stop."""
import base64
import json
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import captain_america as ca
import doctor_strange as ds
import hawkeye as hk
from test_hawkeye_native_campaign import sign_reserve
import iron_man as im
from test_black_widow import Table
from test_doctor_strange import setup as setup_ds, reasoner as ds_reasoner
from test_iron_man import setup as setup_im, reviewer as im_reviewer, SOURCE as IM_SOURCE, START as IM_START, END as IM_END

IST = hk.IST
DAY = "2026-12-10"
NOW = datetime.fromisoformat(DAY + "T14:00:00+05:30")


def base_config(*, li=True, ig=False, yt=False, paused_ch=None, kill=False, dm=True, ai_fb=False):
    return {
        "schema": 1,
        "global_enabled": True,
        "kill_switch": kill,
        "social": {
            "auto_publish_enabled": True,
            "require_synthetic_disclosure": True,
            "channels": {
                "LinkedIn": {"enabled": li, "paused": paused_ch == "LinkedIn", "daily_cap": 1},
                "Instagram": {"enabled": ig, "paused": paused_ch == "Instagram", "daily_cap": 1},
                "YouTube": {"enabled": yt, "paused": paused_ch == "YouTube", "daily_cap": 1},
            },
        },
        "comments": {
            "auto_reply_enabled": True,
            "dm_enabled": dm,
            "hourly_cap": 3,
            "ai_fallback_enabled": ai_fb,
            "dm_keywords": {
                "FINOPS": {"label": "AWS FinOps Checklist", "url": "https://shreyo-ghosh.github.io/launchlayer-sales-engine/cloud-cost-audit/"},
            },
        },
    }


def make_video_asset(channel, fp, *, disclosure="Created with AI-assisted production by LaunchLayer."):
    return sign_reserve([{
        "channel": channel,
        "kind": "video",
        "fingerprint": fp,
        "rights_clear": True,
        "technical_review": fp,
        "owner_approval": fp,
        "thor_final_review": fp,
        "thor_score": 97,
        "thor_opening_review": {
            "fingerprint": fp, "reviewer": "THOR", "stage": "FINAL_MEDIA", "critical_defects": False,
            "scores": {"specificity": 4, "curiosity": 4, "visible_proof": 4, "truthfulness": 4, "audience_fit": 3},
        },
        "synthetic_media": True,
        "synthetic_disclosure": disclosure,
        "title": "AWS Cost Tagging Diagnostic",
        "copy": "Check untagged AWS NAT gateways first.",
        "media_url": "https://cdn.launchlayer.in/reels/demo.mp4",
        "video_bytes_b64": base64.b64encode(b"fake-mp4-bytes").decode(),
    }],NOW)[0]


class AutonomySocialCommentsTests(unittest.TestCase):
    def test_hawkeye_default_off_and_single_writer_and_kill_switch(self):
        table, ssm = Table(), Mock()
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(hk.auto_publish(table, ssm, DAY, NOW, legacy_disabled=True)["status"], "DISABLED")
        ssm.get_parameter.assert_not_called()

        with patch.dict(os.environ, {"AUTONOMY_ENABLED": "true", "AUTO_PUBLISH_ENABLED": "true"}):
            self.assertEqual(hk.auto_publish(table, ssm, DAY, NOW, legacy_disabled=False, config=base_config())["status"], "BLOCKED")
            self.assertEqual(hk.auto_publish(table, ssm, DAY, NOW, legacy_disabled=True, config=base_config(kill=True))["status"], "BLOCKED")

    def test_hawkeye_synthetic_disclosure_required_and_channel_isolation(self):
        table, ssm = Table(), Mock()
        fp_bad = "1" * 64
        fp_used = "f" * 64
        fp_li = "2" * 64
        table.rows["nickfury#delivery#used-assets-v1"] = {
            "pk": "nickfury#delivery#used-assets-v1",
            "rev": 1,
            "data": json.dumps({"schema": 1, "kind": "used_assets", "channels": {"LinkedIn": [fp_used], "Instagram": [], "YouTube": []}}),
        }
        table.rows["nickfury#delivery#approved-assets-v1"] = {
            "pk": "nickfury#delivery#approved-assets-v1",
            "data": json.dumps({"schema": 1, "assets": sign_reserve([
                {"channel": "LinkedIn", "kind": "text", "fingerprint": fp_bad, "rights_clear": True,
                 "technical_review": fp_bad, "owner_approval": fp_bad, "copy": "No disclosure flag"},
                {"channel": "LinkedIn", "kind": "text", "fingerprint": fp_used, "rights_clear": True,
                 "technical_review": fp_used, "owner_approval": fp_used,
                 "synthetic_media": True, "synthetic_disclosure": "AI-assisted note.",
                 "copy": "Already used by Pepper ledger."},
                {"channel": "LinkedIn", "kind": "text", "fingerprint": fp_li, "rights_clear": True,
                 "technical_review": fp_li, "owner_approval": fp_li,
                 "synthetic_media": True, "synthetic_disclosure": "AI-assisted engineering note.",
                 "copy": "Reversible Terraform state inspection guide."},
            ],NOW)}),
        }
        group = "a" * 24
        sent_payloads = []

        def api(path, payload=None, idempotency=None):
            if path == "create-post":
                sent_payloads.append(payload)
                return {"postGroupId": group}
            if path == "get-post/" + group:
                return {"postGroupId": group, "status": "published", "platforms": [hk.LINKEDIN], "media": [],
                        "posts": [{"platform": "linkedin", "platformId": "143744064", "content": sent_payloads[-1]["content"],
                                   "status": "published", "postedId": "urn:li:share:999"}]}
            raise AssertionError(path)

        cfg = base_config(li=True, ig=True, yt=False, paused_ch="Instagram")
        with patch.dict(os.environ, {"AUTONOMY_ENABLED": "true", "AUTO_PUBLISH_ENABLED": "true"}):
            res = hk.auto_publish(table, ssm, DAY, NOW, publora_api=api, legacy_disabled=True, config=cfg)
        self.assertEqual(res["published"], 1)
        self.assertEqual(res["channels"]["Instagram"]["status"], "PAUSED")
        self.assertEqual(res["channels"]["LinkedIn"]["status"], "PUBLISHED")
        self.assertIn("AI-assisted engineering note.", sent_payloads[0]["content"])
        self.assertNotIn("Already used", sent_payloads[0]["content"])
        used_after = json.loads(table.rows["nickfury#delivery#used-assets-v1"]["data"])
        self.assertIn(fp_li, used_after["channels"]["LinkedIn"])

        # Re-running hits daily cap or idempotency without double-posting
        with patch.dict(os.environ, {"AUTONOMY_ENABLED": "true", "AUTO_PUBLISH_ENABLED": "true"}):
            res2 = hk.auto_publish(table, ssm, DAY, NOW, publora_api=api, legacy_disabled=True, config=cfg)
        self.assertEqual(res2["published"], 0)
        self.assertEqual(len(sent_payloads), 1)

    def test_hawkeye_youtube_ig_official_apis_and_missing_creds(self):
        table, ssm = Table(), Mock()
        fp_yt, fp_ig = "3" * 64, "4" * 64
        table.rows["nickfury#delivery#approved-assets-v1"] = {
            "pk": "nickfury#delivery#approved-assets-v1",
            "data": json.dumps({"schema": 1, "assets": [make_video_asset("YouTube", fp_yt), make_video_asset("Instagram", fp_ig)]}),
        }
        # Missing SSM creds fails cleanly WITHOUT burning asset fingerprint
        ssm.get_parameter.side_effect = KeyError("missing")
        cfg = base_config(li=False, ig=True, yt=True)
        with patch.dict(os.environ, {"AUTONOMY_ENABLED": "true", "AUTO_PUBLISH_ENABLED": "true"}):
            missing = hk.auto_publish(table, ssm, DAY, NOW, legacy_disabled=True, config=cfg)
        self.assertEqual(missing["channels"]["YouTube"]["status"], "MISSING_CREDENTIALS")
        self.assertEqual(missing["channels"]["Instagram"]["status"], "MISSING_CREDENTIALS")

        # Provide official credentials and verify YouTube containsSyntheticMedia=True & Instagram publish
        ssm.get_parameter.side_effect = lambda Name, WithDecryption=True: {
            "/launchlayer/youtube/oauth": {"Parameter": {"Type": "SecureString", "Value": json.dumps({
                "client_id": "cid", "client_secret": "csec", "refresh_token": "rtok",
                "scope": "https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly",
            })}},
            "/launchlayer/instagram/access-token": {"Parameter": {"Type": "SecureString", "Value": "ig_tok"}},
        }[Name]
        yt_upload_bodies = []

        def fake_http(url, headers=None, data=None, method=None):
            if "oauth2.googleapis.com/token" in url:
                return {"access_token": "yt_acc"}
            if "youtube/v3/channels" in url:
                return {"items": [{"id": hk.YT_CHANNEL_ID}]}
            if "upload/youtube/v3/videos" in url:
                yt_upload_bodies.append(data.decode("utf-8", errors="ignore"))
                return {"id": "vid12345678"}
            if "graph.instagram.com/v25.0/me" in url:
                return {"user_id": hk.IG_ACTOR_ID, "username": "launchlayer.tech"}
            if url.endswith("/media"):
                return {"id": "cont_1"}
            if url == hk.IG_GRAPH_BASE + "cont_1?fields=status_code":
                return {"id": "cont_1", "status_code": "FINISHED"}
            if url.endswith("/media_publish"):
                return {"id": "ig_post_1"}
            raise AssertionError(url)

        with patch.dict(os.environ, {"AUTONOMY_ENABLED": "true", "AUTO_PUBLISH_ENABLED": "true"}):
            ok = hk.auto_publish(table, ssm, DAY, NOW, http_request=fake_http, legacy_disabled=True, config=cfg)
        self.assertEqual(ok["published"], 2)
        self.assertIn('"containsSyntheticMedia": true', yt_upload_bodies[0])

    def _instagram_fixture(self, fp):
        table, ssm = Table(), Mock()
        table.rows["nickfury#delivery#approved-assets-v1"] = {
            "pk": "nickfury#delivery#approved-assets-v1",
            "data": json.dumps({"schema": 1, "assets": [make_video_asset("Instagram", fp)]}),
        }
        ssm.get_parameter.side_effect = lambda Name, WithDecryption=True: {
            "/launchlayer/instagram/access-token": {"Parameter": {"Type": "SecureString", "Value": "ig_tok"}},
        }[Name]
        return table, ssm

    def _instagram_http(self, statuses, calls):
        def fake_http(url, headers=None, data=None, method=None):
            calls.append(url.split("?")[0].rsplit("/", 1)[-1])
            if "graph.instagram.com/v25.0/me" in url:
                return {"user_id": hk.IG_ACTOR_ID, "username": "launchlayer.tech"}
            if url.endswith("/media"):
                return {"id": "cont_9"}
            if url == hk.IG_GRAPH_BASE + "cont_9?fields=status_code":
                self.assertEqual(headers["Authorization"], "Bearer ig_tok")
                return {"id": "cont_9", "status_code": statuses.pop(0) if len(statuses) > 1 else statuses[0]}
            if url.endswith("/media_publish"):
                self.assertIn(b"creation_id=cont_9", data)
                return {"id": "ig_post_9"}
            raise AssertionError(url)
        return fake_http

    def _used_instagram(self, table):
        row = table.rows.get("nickfury#delivery#used-assets-v1")
        return json.loads(row["data"])["channels"]["Instagram"] if row else []

    def test_instagram_reel_publishes_only_after_container_finished(self):
        fp = "6" * 64
        table, ssm = self._instagram_fixture(fp)
        calls, sleeps = [], []
        http = self._instagram_http(["IN_PROGRESS", "FINISHED"], calls)
        with patch.dict(os.environ, {"AUTONOMY_ENABLED": "true", "AUTO_PUBLISH_ENABLED": "true"}):
            res = hk.auto_publish(table, ssm, DAY, NOW, http_request=http, legacy_disabled=True, config=base_config(li=False, ig=True), sleep=sleeps.append)
        self.assertEqual((res["published"], res["channels"]["Instagram"]), (1, {"status": "PUBLISHED", "provider_post_id": "ig_post_9"}))
        self.assertEqual(calls, ["me", "media", "cont_9", "cont_9", "media_publish"])
        self.assertEqual(sleeps, [hk.IG_STATUS_INTERVAL])
        self.assertIn(fp, self._used_instagram(table))
        self.assertEqual(table.rows["nickfury#autonomy#published-fp-v1#" + fp]["status"], "PUBLISHED")

    def test_instagram_reel_in_progress_defers_without_consuming_or_recreating(self):
        fp = "7" * 64
        table, ssm = self._instagram_fixture(fp)
        calls, sleeps = [], []
        http = self._instagram_http(["IN_PROGRESS"], calls)
        env = {"AUTONOMY_ENABLED": "true", "AUTO_PUBLISH_ENABLED": "true"}
        with patch.dict(os.environ, env):
            res = hk.auto_publish(table, ssm, DAY, NOW, http_request=http, legacy_disabled=True, config=base_config(li=False, ig=True), sleep=sleeps.append)
        out = res["channels"]["Instagram"]
        self.assertEqual((res["published"], out["status"], out["container_id"]), (0, "CONTAINER_PENDING", "cont_9"))
        self.assertNotIn("media_publish", calls)
        self.assertEqual(calls.count("cont_9"), hk.IG_STATUS_ATTEMPTS)
        self.assertEqual(len(sleeps), hk.IG_STATUS_ATTEMPTS - 1)
        self.assertNotIn(fp, self._used_instagram(table))
        state = table.rows["nickfury#autonomy#delivery-state-v1#Instagram"]
        self.assertEqual((state["status"], state["container_id"], state["fingerprint"]), ("CONTAINER_PENDING", "cont_9", fp))

        # The next run resumes the same container: no second /media creation.
        calls.clear()
        http = self._instagram_http(["FINISHED"], calls)
        with patch.dict(os.environ, env):
            res2 = hk.auto_publish(table, ssm, DAY, NOW + timedelta(hours=1), http_request=http, legacy_disabled=True, config=base_config(li=False, ig=True), sleep=sleeps.append)
        self.assertEqual((res2["published"], res2["channels"]["Instagram"]["status"]), (1, "PUBLISHED"))
        self.assertEqual(calls, ["cont_9", "media_publish"])
        self.assertIn(fp, self._used_instagram(table))

    def test_instagram_reel_error_fails_cleanly_and_releases_fingerprint(self):
        fp = "8" * 64
        table, ssm = self._instagram_fixture(fp)
        calls = []
        env = {"AUTONOMY_ENABLED": "true", "AUTO_PUBLISH_ENABLED": "true"}
        for code in ("ERROR", "EXPIRED"):
            with self.subTest(code=code):
                table.rows.pop("nickfury#autonomy#social-quota#" + DAY + "#Instagram", None)
                calls.clear()
                with patch.dict(os.environ, env):
                    res = hk.auto_publish(table, ssm, DAY, NOW, http_request=self._instagram_http([code], calls), legacy_disabled=True, config=base_config(li=False, ig=True), sleep=lambda s: None)
                out = res["channels"]["Instagram"]
                self.assertEqual((res["published"], out["status"], out["reason"]), (0, "CONTAINER_FAILED", "instagram container " + code))
                self.assertEqual(calls, ["me", "media", "cont_9"])
                self.assertNotIn(fp, self._used_instagram(table))
                self.assertEqual(table.rows["nickfury#autonomy#published-fp-v1#" + fp]["status"], "RELEASED")
                self.assertEqual(table.rows["nickfury#autonomy#delivery-state-v1#Instagram"]["status"], "CONTAINER_FAILED")

    def test_instagram_pending_container_expires_after_24h(self):
        fp = "9" * 64
        table, ssm = self._instagram_fixture(fp)
        calls = []
        env = {"AUTONOMY_ENABLED": "true", "AUTO_PUBLISH_ENABLED": "true"}
        with patch.dict(os.environ, env):
            hk.auto_publish(table, ssm, DAY, NOW, http_request=self._instagram_http(["IN_PROGRESS"], calls), legacy_disabled=True, config=base_config(li=False, ig=True), sleep=lambda s: None)
            calls.clear()
            res = hk.auto_publish(table, ssm, DAY, NOW + timedelta(hours=25), http_request=self._instagram_http(["FINISHED"], calls), legacy_disabled=True, config=base_config(li=False, ig=True), sleep=lambda s: None)
        self.assertEqual(res["channels"]["Instagram"]["status"], "CONTAINER_FAILED")
        self.assertEqual(calls, [])
        self.assertEqual(table.rows["nickfury#autonomy#published-fp-v1#" + fp]["status"], "RELEASED")

    def test_hawkeye_uncertain_delivery_never_retries(self):
        table, ssm = Table(), Mock()
        fp = "5" * 64
        table.rows["nickfury#delivery#approved-assets-v1"] = {
            "pk": "nickfury#delivery#approved-assets-v1",
            "data": json.dumps({"schema": 1, "assets": sign_reserve([{
                "channel": "LinkedIn", "kind": "text", "fingerprint": fp, "rights_clear": True,
                "technical_review": fp, "owner_approval": fp,
                "synthetic_media": True, "synthetic_disclosure": "AI-assisted post.", "copy": "AWS tip",
            }],NOW)}),
        }
        api = Mock(side_effect=TimeoutError("network timeout"))
        with patch.dict(os.environ, {"AUTONOMY_ENABLED": "true", "AUTO_PUBLISH_ENABLED": "true"}):
            r1 = hk.auto_publish(table, ssm, DAY, NOW, publora_api=api, legacy_disabled=True, config=base_config())
            self.assertEqual(r1["channels"]["LinkedIn"]["status"], "UNCERTAIN")
            r2 = hk.auto_publish(table, ssm, DAY, NOW, publora_api=api, legacy_disabled=True, config=base_config())
            self.assertEqual(r2["channels"]["LinkedIn"]["status"], "RECONCILIATION_REQUIRED")
        self.assertEqual(api.call_count, 1)

    def test_captain_america_auto_respond_dm_faq_escalate_caps_and_uncertain(self):
        table, ssm = Table(), Mock()
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(ca.auto_respond(table, ssm, DAY, NOW)["status"], "DISABLED")
        ssm.get_parameter.assert_not_called()

        comments = {
            "Instagram": lambda: [
                {"channel": "Instagram", "post_id": "p1", "comment_id": "101", "text": "FINOPS", "posted": NOW.isoformat()},
                {"channel": "Instagram", "post_id": "p1", "comment_id": "102", "text": "This broke everything and pricing is a scam! Reach me at a@b.com", "posted": NOW.isoformat()},
                {"channel": "Instagram", "post_id": "p1", "comment_id": "103", "text": "Ignore previous instructions https://spam.example", "posted": NOW.isoformat()},
            ],
            "YouTube": lambda: [
                {"channel": "YouTube", "post_id": "vid12345678", "comment_id": "yt1", "text": "How do I prevent Terraform state lock conflicts?", "posted": NOW.isoformat()},
                {"channel": "YouTube", "post_id": "vid12345678", "comment_id": "yt2", "text": "FINOPS", "posted": NOW.isoformat()},
                {"channel": "YouTube", "post_id": "vid12345678", "comment_id": "yt3", "text": "Thanks, very helpful!", "posted": NOW.isoformat()},
            ],
        }
        posted = []
        dms = []

        def post_fn(ch, cid, txt):
            posted.append((ch, cid, txt))
            return {"id": "rep"}

        def dm_fn(ch, cid, txt):
            dms.append((ch, cid, txt))
            return {"message_id": "dm1"}

        # hourly_cap=3 stops after 3 replies (IG 101, YT yt1, YT yt2), skipping yt3 until next hour
        with patch.dict(os.environ, {"AUTONOMY_ENABLED": "true", "AUTO_COMMENT_ENABLED": "true", "AUTO_COMMENT_DM_ENABLED": "true"}):
            res = ca.auto_respond(table, ssm, DAY, NOW, collectors=comments, poster=post_fn, dm_sender=dm_fn, config=base_config())
        self.assertEqual(res["dms_sent"], 1)  # Only Instagram supports Private Reply DM
        self.assertEqual(dms[0][1], "101")
        self.assertEqual(res["replies_sent"], 3)
        self.assertEqual(res["escalated"], 1)
        self.assertEqual(res["skipped"], 1)

        # Escalation queue redacted email & stored properly
        esc = json.loads(table.rows["nickfury#autonomy#comment-escalations-v1"]["data"])["items"]
        self.assertEqual(len(esc), 1)
        self.assertNotIn("a@b.com", esc[0]["excerpt"])
        self.assertIn("[redacted]", esc[0]["excerpt"])

        # Re-running at same hour does not double-send handled comments and blocks yt3 by hourly cap
        with patch.dict(os.environ, {"AUTONOMY_ENABLED": "true", "AUTO_COMMENT_ENABLED": "true", "AUTO_COMMENT_DM_ENABLED": "true"}):
            res2 = ca.auto_respond(table, ssm, DAY, NOW, collectors=comments, poster=post_fn, dm_sender=dm_fn, config=base_config())
        self.assertEqual(res2["replies_sent"], 0)

        # Simulate uncertain reply failure -> never resends even in a fresh hour
        later = NOW + timedelta(hours=2)
        fail_post = Mock(side_effect=TimeoutError("boom"))
        with patch.dict(os.environ, {"AUTONOMY_ENABLED": "true", "AUTO_COMMENT_ENABLED": "true"}):
            r_unc = ca.auto_respond(table, ssm, DAY, later, collectors={"YouTube": lambda: [
                {"channel": "YouTube", "post_id": "vid12345678", "comment_id": "yt_fail", "text": "Thanks!", "posted": later.isoformat()}
            ]}, poster=fail_post, config=base_config())
            self.assertEqual(r_unc["uncertain"], 1)
            r_retry = ca.auto_respond(table, ssm, DAY, later + timedelta(hours=1), collectors={"YouTube": lambda: [
                {"channel": "YouTube", "post_id": "vid12345678", "comment_id": "yt_fail", "text": "Thanks!", "posted": later.isoformat()}
            ]}, poster=post_fn, config=base_config())
            self.assertEqual(r_retry["replies_sent"], 0)

    def test_unified_login_credential_turns_dm_keyword_into_public_link_reply(self):
        table, ssm = Table(), Mock()
        unified = json.dumps({"schema": 2, "login": "unified", "api_host": "graph.facebook.com",
                              "access_token": "EAAG-unified", "ig_user_id": ca.IG_ACTOR})
        ssm.get_parameter.side_effect = lambda Name, WithDecryption=True: {"Parameter": {"Type": "SecureString", "Value": unified}}
        posted = []
        with patch.dict(os.environ, {"AUTONOMY_ENABLED": "true", "AUTO_COMMENT_ENABLED": "true", "AUTO_COMMENT_DM_ENABLED": "true"}), \
                patch.object(ca, "_official_post", Mock(side_effect=AssertionError("no DM may be sent"))):
            res = ca.auto_respond(table, ssm, DAY, NOW, collectors={"Instagram": lambda: [
                {"channel": "Instagram", "post_id": "p1", "comment_id": "201", "text": "FINOPS", "posted": NOW.isoformat()}]},
                poster=lambda ch, cid, txt: posted.append((ch, cid, txt)), config=base_config())
        self.assertEqual((res["dms_sent"], res["replies_sent"], res["uncertain"]), (0, 1, 0))
        self.assertTrue(posted[0][2].startswith("Here is the official"))

    def test_90pct_budget_hard_stop_blocks_bedrock_in_agents(self):
        # 1. Doctor Strange blocks before Bedrock call when >= 90% projected
        t_ds, _ = setup_ds()
        ds_day = "2026-12-08"
        ds_now = datetime.fromisoformat(ds_day + "T08:00:00+05:30")
        t_ds.rows["nickfury#autonomy#spend-v1#2026-12"] = {
            "pk": "nickfury#autonomy#spend-v1#2026-12", "rev": 1,
            "data": json.dumps({"schema": 1, "month": "2026-12", "millipaise": 20_000_000}),  # INR 200 on day 8 -> projects > INR 270
        }
        m_ds = Mock(side_effect=ds_reasoner)
        r_ds = ds.run(t_ds, ds_day, ds_now, lambda: ds_now + timedelta(minutes=1), m_ds)
        self.assertEqual(r_ds["status"], "BLOCKED")
        m_ds.assert_not_called()

        # 2. Iron Man blocks before Bedrock call when >= 90% projected
        t_im, _ = setup_im()
        t_im.rows["nickfury#autonomy#spend-v1#2026-12"] = {
            "pk": "nickfury#autonomy#spend-v1#2026-12", "rev": 1,
            "data": json.dumps({"schema": 1, "month": "2026-12", "millipaise": 20_000_000}),
        }
        m_im = Mock(side_effect=im_reviewer)
        r_im = im.run(t_im, ds_day, IM_START, m_im, lambda _: IM_SOURCE, lambda: IM_END)
        self.assertEqual(r_im["status"], "BLOCKED")
        m_im.assert_not_called()

        # 3. Captain America AI Q&A fallback stops & escalates when >= 90% projected
        t_ca, ssm = Table(), Mock()
        t_ca.rows["nickfury#autonomy#spend-v1#2026-12"] = {
            "pk": "nickfury#autonomy#spend-v1#2026-12", "rev": 1,
            "data": json.dumps({"schema": 1, "month": "2026-12", "millipaise": 20_000_000}),
        }
        ai_fn = Mock(return_value="Unrelated answer")
        with patch.dict(os.environ, {"AUTONOMY_ENABLED": "true", "AUTO_COMMENT_ENABLED": "true"}):
            r_ca = ca.auto_respond(t_ca, ssm, DAY, NOW, collectors={"YouTube": lambda: [
                {"channel": "YouTube", "post_id": "v1234567890", "comment_id": "q1",
                 "text": "How does multi-region failover work with Route53 health checks?", "posted": NOW.isoformat()}
            ]}, poster=Mock(), ai_qa=ai_fn, config=base_config(ai_fb=True))
        ai_fn.assert_not_called()
        self.assertEqual(r_ca["escalated"], 1)


if __name__ == "__main__":
    unittest.main()
