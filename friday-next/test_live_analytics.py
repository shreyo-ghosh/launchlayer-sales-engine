"""R11 live analytics hub: collectors, storage, rate limiting, monetization and contract."""
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
import unittest
import urllib.error
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parent.parent
for folder in ("friday-next", "bootstrap"):
    if str(ROOT / folder) not in sys.path:
        sys.path.append(str(ROOT / folder))

from botocore.exceptions import ClientError
import chat
import avengers_cd

IST = chat.IST
NOW = datetime(2026, 12, 10, 12, 0, tzinfo=IST)
OWNER = "user#synthetic"
SECRET = "SECRET-TOKEN-never-in-output"


class Table:
    """In-memory DynamoDB table with the condition expressions chat.py uses."""

    def __init__(self):
        self.items = {}

    def get_item(self, Key, ConsistentRead=True):
        item = self.items.get(Key["pk"])
        return {"Item": dict(item)} if item else {}

    def put_item(self, Item, ConditionExpression=None, ExpressionAttributeValues=None):
        old = self.items.get(Item["pk"])
        values = ExpressionAttributeValues or {}
        ok = True
        if ConditionExpression == "attribute_not_exists(pk) OR next_allowed <= :now":
            ok = old is None or old["next_allowed"] <= values[":now"]
        elif ConditionExpression == "attribute_not_exists(pk)":
            ok = old is None
        elif ConditionExpression in ("rev=:rev", "rev = :rev"):
            ok = old is not None and old.get("rev") == values[":rev"]
        if not ok:
            raise ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "PutItem")
        self.items[Item["pk"]] = dict(Item)


def http_error(url, code):
    return urllib.error.HTTPError(url, code, "denied", {}, io.BytesIO(b"{}"))


def secret_store(values):
    def load(names):
        for name in names:
            if name in values:
                return values[name]
        raise chat.AnalyticsNotConnected("credential_missing")
    return load


YT_CFG = json.dumps({"client_id": "cid", "client_secret": SECRET, "refresh_token": "rt"})
ALL_SECRETS = {
    "/launchlayer/youtube/oauth": YT_CFG,
    "/launchlayer/instagram/access-token": SECRET,
    "/launchlayer/linkedin/analytics-token": json.dumps({"access_token": SECRET, "version": "202611"}),
    "/launchlayer/publora/secure-key": SECRET,
    "/launchlayer/calendly/read-token": SECRET,
}


def iso(delta_days):
    return (NOW - timedelta(days=delta_days)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def youtube_router(analytics_code=None, channel=chat.YT_CHANNEL):
    def read(url, headers=None, form=None):
        if url == "https://oauth2.googleapis.com/token":
            assert form["grant_type"] == "refresh_token"
            return {"access_token": "access"}
        assert headers["Authorization"] == "Bearer access"
        parts = urlsplit(url)
        q = {k: v[0] for k, v in parse_qs(parts.query).items()}
        if url.startswith(chat.YT_API + "channels"):
            return {"items": [{"id": channel, "statistics": {"subscriberCount": "1200", "viewCount": "90000", "videoCount": "40"},
                               "contentDetails": {"relatedPlaylists": {"uploads": "UUOafZATka7QRig0GFKX9n6w"}}}]}
        if url.startswith(chat.YT_API + "playlistItems"):
            return {"items": [{"contentDetails": {"videoPublishedAt": iso(d), "videoId": ident}} for d,ident in zip((2, 10, 40, 80, 200),("abcdefghijk","bcdefghijkl","cdefghijklm","defghijklmn","efghijklmno"))]}
        if url.startswith(chat.YT_API + "videos"):
            return {"items": [{"id": "abcdefghijk", "snippet": {"channelId": chat.YT_CHANNEL, "title": "AWS cost teardown https://x.y", "publishedAt": iso(2)},
                               "status": {"privacyStatus":"public"}, "statistics":{"viewCount":"425","likeCount":"9"}},
                              {"id": "bcdefghijkl", "snippet":{"channelId":chat.YT_CHANNEL}, "status":{"privacyStatus":"private"}, "statistics":{"viewCount":"99"}}]}
        if url.startswith(chat.YT_REPORTS):
            if analytics_code:
                raise http_error(url, analytics_code)
            assert q["ids"] == "channel==MINE"
            if q.get("dimensions") == "creatorContentType" and "estimatedMinutesWatched" in q["metrics"]:
                return {"columnHeaders": [{"name": "creatorContentType"}, {"name": "views"}, {"name": "estimatedMinutesWatched"}],
                        "rows": [["VIDEO_ON_DEMAND", 50000, 240000], ["LIVE_STREAM", 1000, 6000], ["SHORTS", 900000, 30000]]}
            if q.get("dimensions") == "creatorContentType":
                return {"columnHeaders": [{"name": "creatorContentType"}, {"name": "views"}], "rows": [["SHORTS", 1_250_000], ["VIDEO_ON_DEMAND", 9000]]}
            if q.get("dimensions") == "video":
                return {"columnHeaders": [{"name": "video"}, {"name": "views"}, {"name": "estimatedMinutesWatched"}, {"name": "averageViewPercentage"}],
                        "rows": [["abcdefghijk", 4000, 9000, 41.5]]}
            return {"columnHeaders": [{"name": n} for n in ("views", "estimatedMinutesWatched", "averageViewPercentage", "subscribersGained", "subscribersLost")],
                    "rows": [[12000, 30000, 38.25, 90, 10]]}
        raise AssertionError("unexpected URL " + url)
    return read


def instagram_router(account_ok=True):
    def read(url, headers=None, form=None):
        assert headers["Authorization"] == "Bearer " + SECRET
        q = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        if url.startswith(chat.IG_API + "me?"):
            return {"user_id": chat.IG_ACTOR, "username": "LaunchLayer.Tech", "followers_count": 2500, "media_count": 30}
        if url.startswith(chat.IG_API + chat.IG_ACTOR + "/insights"):
            if not account_ok:
                raise http_error(url, 400)
            return {"data": [{"name": q["metric"], "period": "day", "total_value": {"value": {"reach": 10000, "views": 20000, "saves": 200, "shares": 150, "total_interactions": 900, "profile_links_taps": 12}[q["metric"]]}}]}
        if url.startswith(chat.IG_API + chat.IG_ACTOR + "/media"):
            return {"data": [{"id": "111", "caption": "Reel mail me a@b.co", "media_product_type": "REELS", "timestamp": iso(3), "like_count": 50, "comments_count": 4, "permalink": "https://www.instagram.com/reel/abc/"},
                             {"id": "222", "caption": "Old", "media_type": "IMAGE", "timestamp": iso(45), "like_count": 5, "comments_count": 0}]}
        if "/insights" in url:
            ident = url[len(chat.IG_API):].split("/")[0]
            vals = {"111": (5000, 100, 60, 9000), "222": (1000, 10, 5, 1500)}[ident]
            return {"data": [{"name": n, "values": [{"value": v}]} for n, v in zip(("reach", "saved", "shares", "views"), vals)]}
        raise AssertionError("unexpected URL " + url)
    return read


def linkedin_read(url, headers=None, form=None):
    assert headers["LinkedIn-Version"] == "202611" and headers["X-Restli-Protocol-Version"] == "2.0.0"
    if url.startswith(chat.LI_API + "networkSizes/"):
        return {"firstDegreeSize": 640}
    if url.startswith(chat.LI_API + "organizationalEntityShareStatistics"):
        return {"elements": [{"organizationalEntity": "urn:li:organization:" + chat.LI_ORG, "totalShareStatistics": {
            "impressionCount": 50000, "uniqueImpressionsCount": 21000, "clickCount": 800, "likeCount": 600, "commentCount": 70, "shareCount": 40, "engagement": 0.031}}]}
    raise AssertionError("unexpected URL " + url)


def publora_read(url, headers=None, form=None):
    assert headers["x-publora-key"] == SECRET
    return {"success": True, "pagination": {"hasNextPage": False}, "posts": [
        {"publishedAt": iso(2), "platforms": [{"platformId": "linkedin-143744064", "status": "published"}, {"platformId": "instagram-17841476097716229", "status": "failed"}]},
        {"publishedAt": iso(40), "platforms": [{"platformId": "linkedin-143744064", "status": "published"}]},
        {"scheduledTime": iso(-2), "platforms": [{"platformId": "youtube-UCOafZATka7QRig0GFKX9n6w", "status": "scheduled"}]}]}


def calendly_read(url, headers=None, form=None):
    if url == chat.CAL_API + "users/me":
        return {"resource": {"scheduling_url": chat.CAL_URL + "/", "uri": "https://api.calendly.com/users/U1"}}
    if url.startswith(chat.CAL_API + "scheduled_events?"):
        return {"collection": [{"uri": "https://api.calendly.com/scheduled_events/E1", "start_time": iso(5)},
                               {"uri": "https://api.calendly.com/scheduled_events/E2", "start_time": iso(-3)}], "pagination": {"next_page": None}}
    if "/invitees?" in url:
        tag = {"utm_campaign": "r5_offer", "utm_medium": "website"} if "E1" in url else {"utm_medium": "organic_social", "utm_campaign": "delivery_review"}
        return {"collection": [{"tracking": tag}], "pagination": {}}
    raise AssertionError("unexpected URL " + url)


def full_router(url, headers=None, form=None):
    if url.startswith(("https://oauth2.googleapis.com", chat.YT_API, chat.YT_REPORTS)):
        return youtube_router()(url, headers, form)
    if url.startswith(chat.IG_API):
        return instagram_router()(url, headers, form)
    if url.startswith(chat.LI_API):
        return linkedin_read(url, headers, form)
    if url.startswith("https://api.publora.com"):
        return publora_read(url, headers, form)
    return calendly_read(url, headers, form)


def live_runtime(secrets=None, read=full_router):
    return lambda: (True, secret_store(ALL_SECRETS if secrets is None else secrets), read)


class CollectorNormalizationTests(unittest.TestCase):
    def test_youtube_normalizes_data_and_analytics_api(self):
        r = chat.analytics_youtube(secret_store(ALL_SECRETS), youtube_router(), NOW)
        m = r["metrics"]
        self.assertEqual(r["status"], "ok")
        self.assertEqual(r["source"], "youtube_data_api+youtube_analytics_api")
        self.assertEqual((m["subscribers"], m["total_views"], m["uploads_90d"], m["uploads_30d"]), (1200, 90000, 4, 2))
        self.assertEqual(m["watch_hours_365d"], 4100.0)  # long-form only: (240000+6000)/60; Shorts minutes excluded
        self.assertEqual(m["shorts_views_90d"], 1_250_000)
        self.assertEqual((m["views_28d"], m["watch_hours_28d"], m["avg_viewed_pct"], m["subscribers_net_28d"]), (12000, 500.0, 38.25, 80))
        self.assertIsNone(m["ctr_pct"])
        self.assertEqual(r["top"][0]["title"], "AWS cost teardown [redacted]")
        self.assertEqual(r["top"][0]["watch_hours_28d"], 150.0)
        self.assertEqual(len(r["recent"]), 1)
        self.assertEqual(r["recent"][0]["metrics"], {"views":425,"likes":9,"comments":None})
        self.assertEqual(r["recent"][0]["scope"], "lifetime_public_counters")

    def test_youtube_without_analytics_scope_is_partial_not_fabricated(self):
        r = chat.analytics_youtube(secret_store(ALL_SECRETS), youtube_router(analytics_code=403), NOW)
        self.assertEqual(r["status"], "partial")
        self.assertEqual(r["source"], "youtube_data_api")
        self.assertEqual(r["metrics"]["subscribers"], 1200)
        for k in ("watch_hours_365d", "shorts_views_90d", "views_28d", "avg_viewed_pct"):
            self.assertIsNone(r["metrics"][k])
        self.assertTrue(any("yt-analytics.readonly" in n for n in r["notes"]))

    def test_youtube_wrong_channel_is_error(self):
        out = chat.analytics_guard("youtube", lambda: chat.analytics_youtube(secret_store(ALL_SECRETS), youtube_router(channel="UCother"), NOW))
        self.assertEqual(out, {"status": "error", "reason": "ValueError", "http_status": None})

    def test_youtube_reads_unified_credential_then_legacy_name(self):
        seen = []

        def load(names):
            seen.append(names)
            return YT_CFG
        chat.analytics_youtube(load, youtube_router(), NOW)
        self.assertEqual(seen[0], ("/launchlayer/youtube/oauth", "/launchlayer/youtube/analytics-oauth"))

    def test_instagram_normalizes_account_and_posts(self):
        r = chat.analytics_instagram(secret_store(ALL_SECRETS), instagram_router(), NOW)
        m = r["metrics"]
        self.assertEqual(r["status"], "ok")
        self.assertEqual((m["followers"], m["reach_28d"], m["views_28d"], m["saves_28d"], m["shares_28d"], m["posts_30d"]), (2500, 10000, 20000, 200, 150, 1))
        self.assertEqual(m["save_share_basis"], "account_28d")
        self.assertEqual(m["save_share_rate_pct"], 3.5)
        self.assertIsNone(m["impressions_28d"])
        self.assertEqual(r["top"][0]["id"], "111")
        self.assertEqual(r["top"][0]["metrics"]["saves"], 100)
        self.assertNotIn("a@b.co", json.dumps(r))

    def test_instagram_falls_back_to_recent_posts_basis(self):
        r = chat.analytics_instagram(secret_store(ALL_SECRETS), instagram_router(account_ok=False), NOW)
        m = r["metrics"]
        self.assertEqual(r["status"], "partial")
        self.assertIsNone(m["reach_28d"])
        self.assertEqual(m["save_share_basis"], "recent_posts")
        self.assertEqual(m["save_share_rate_pct"], round((110 + 65) * 100 / 6000, 2))

    def test_linkedin_official_api_normalization(self):
        r = chat.analytics_linkedin(secret_store(ALL_SECRETS), linkedin_read, NOW)
        self.assertEqual(r["status"], "ok")
        self.assertEqual(r["metrics"]["followers"], 640)
        self.assertEqual(r["metrics"]["impressions_total"], 50000)
        self.assertEqual(r["metrics"]["engagement_rate_pct"], 3.1)

    def test_publora_counts_published_posts_per_channel(self):
        r = chat.analytics_publora(secret_store(ALL_SECRETS), publora_read, NOW)
        ch = r["metrics"]["channels"]
        self.assertEqual(ch["LinkedIn"], {"published": 2, "published_30d": 1, "scheduled": 0, "failed": 0})
        self.assertEqual(ch["Instagram"]["failed"], 1)
        self.assertEqual(ch["YouTube"]["scheduled"], 1)

    def test_calendly_bookings_and_utm_attribution(self):
        r = chat.analytics_calendly(secret_store(ALL_SECRETS), calendly_read, NOW)
        self.assertEqual(r["metrics"], {"bookings_30d": 2, "held_30d": 1, "upcoming": 1, "attributed_sample": 2, "from_offer_pages": 1, "from_social": 1})

    def test_calendly_wrong_account_rejected(self):
        bad = lambda url, headers=None, form=None: {"resource": {"scheduling_url": "https://calendly.com/someone", "uri": "https://api.calendly.com/users/U1"}}
        self.assertEqual(chat.analytics_guard("calendly", lambda: chat.analytics_calendly(secret_store(ALL_SECRETS), bad, NOW))["status"], "error")


class ConnectionAndErrorTests(unittest.TestCase):
    def ssm(self, code=None, kind="SecureString"):
        ssm = Mock()
        if code:
            ssm.get_parameter.side_effect = ClientError({"Error": {"Code": code}}, "GetParameter")
        else:
            ssm.get_parameter.return_value = {"Parameter": {"Type": kind, "Value": " tok "}}
        return ssm

    def test_secret_loader_states(self):
        self.assertEqual(chat.analytics_secret_loader(self.ssm())(("/a",)), "tok")
        for code, reason in (("ParameterNotFound", "credential_missing"), ("AccessDeniedException", "runtime_permission_missing")):
            with self.assertRaises(chat.AnalyticsNotConnected) as ctx:
                chat.analytics_secret_loader(self.ssm(code))(("/a", "/b"))
            self.assertEqual(str(ctx.exception), reason)
        with self.assertRaises(chat.AnalyticsNotConnected):
            chat.analytics_secret_loader(self.ssm(kind="String"))(("/a",))
        ssm = self.ssm()
        chat.analytics_secret_loader(ssm)(("/a",))
        ssm.get_parameter.assert_called_once_with(Name="/a", WithDecryption=True)

    def test_secret_loader_falls_back_to_second_name(self):
        ssm = Mock()
        ssm.get_parameter.side_effect = [ClientError({"Error": {"Code": "ParameterNotFound"}}, "GetParameter"),
                                         {"Parameter": {"Type": "SecureString", "Value": "fallback"}}]
        self.assertEqual(chat.analytics_secret_loader(ssm)(("/first", "/second")), "fallback")

    def test_guard_maps_failures_without_leaking_messages(self):
        def boom():
            raise RuntimeError("upstream said " + SECRET)
        out = chat.analytics_guard("x", boom)
        self.assertEqual(out, {"status": "error", "reason": "RuntimeError", "http_status": None})
        def expired():
            raise http_error("https://graph.instagram.com/v25.0/me", 401)
        self.assertEqual(chat.analytics_guard("x", expired), {"status": "not_connected", "reason": "token_rejected", "http_status": 401})
        def missing():
            raise chat.AnalyticsNotConnected("credential_missing")
        self.assertEqual(chat.analytics_guard("x", missing)["status"], "not_connected")

    def test_http_allowlist_blocks_before_network(self):
        with patch("urllib.request.build_opener") as opener:
            for url in ("https://evil.example/", "http://graph.instagram.com/v25.0/me", "https://api.linkedin.com/v2/me", "https://graph.instagram.com/v25.0/me x"):
                with self.assertRaises(ValueError):
                    chat.analytics_http(url)
            with self.assertRaises(ValueError):
                chat.analytics_http("https://graph.instagram.com/v25.0/me", form={"a": "b"})
            opener.assert_not_called()

    def test_collect_disabled_makes_no_calls(self):
        called = Mock()
        out = chat.analytics_collect(NOW, False, called, called)
        self.assertEqual({v["status"] for v in out.values()}, {"disabled"})
        self.assertEqual(set(out), set(chat.ANALYTICS_EXTERNAL))
        called.assert_not_called()

    def test_collect_not_connected_everywhere_without_credentials(self):
        out = chat.analytics_collect(NOW, True, secret_store({}), Mock(side_effect=AssertionError("no HTTP without credentials")))
        self.assertEqual({k: v["status"] for k, v in out.items()}, {k: "not_connected" for k in chat.ANALYTICS_EXTERNAL})

    def test_collect_deadline_marks_timeout(self):
        slow = {**chat.ANALYTICS_COLLECTORS, "youtube": lambda s, r, n: time.sleep(1.0)}
        with patch.dict(chat.ANALYTICS_COLLECTORS, slow):
            out = chat.analytics_collect(NOW, True, secret_store(ALL_SECRETS), full_router, deadline=0.3)
        self.assertEqual(out["youtube"], {"status": "error", "reason": "timeout", "http_status": None})
        self.assertEqual(out["linkedin"]["status"], "ok")


class StorageViewAndRateLimitTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {"ANALYTICS_LIVE_ENABLED": "true"})
        self.env.start()

    def tearDown(self):
        self.env.stop()

    def refresh(self, table, now=NOW, runtime=None):
        return chat.analytics_operation(table, OWNER, "r5_analytics_refresh", now, runtime or live_runtime())

    def test_refresh_stores_normalized_snapshot_without_secrets(self):
        t = Table()
        view = self.refresh(t)
        self.assertEqual(view["refresh"]["state"], "REFRESHED")
        stored = json.loads(t.items[OWNER + chat.ANALYTICS_LIVE]["data"])
        self.assertEqual(stored["fetched_at"], NOW.isoformat())
        self.assertEqual({k: v["status"] for k, v in stored["sources"].items()}, {k: "ok" for k in chat.ANALYTICS_EXTERNAL})
        self.assertTrue(all(v["data_fetched_at"] == NOW.isoformat() for v in stored["sources"].values()))
        self.assertNotIn(SECRET, json.dumps(t.items, default=str))
        self.assertNotIn(SECRET, json.dumps(view))
        self.assertNotIn("_history_point", view)
        self.assertEqual(view["platforms"]["YouTube"]["status"], "ok")
        self.assertEqual(view["platforms"]["YouTube"]["recent"][0]["metrics"]["views"],425)
        self.assertEqual(view["platforms"]["Instagram"]["recent"][0]["scope"],"lifetime_media_counters")
        self.assertEqual(view["platforms"]["LinkedIn"]["publishing"]["published_30d"], 1)
        kpi = {k["id"]: k for k in view["kpis"]}
        self.assertEqual(kpi["audience"]["value"], 1200 + 2500 + 640)
        self.assertEqual(kpi["views_28d"]["value"], 12000 + 20000)
        self.assertEqual(kpi["content_30d"]["value"], 2 + 1 + 1)
        self.assertEqual(kpi["bookings_30d"]["value"], 2)
        self.assertEqual(kpi["bookings_30d"]["source"], "calendly_api")

    def test_rate_limit_ten_minutes(self):
        t = Table()
        first = self.refresh(t)
        calls = Mock(side_effect=AssertionError("collectors must not run while rate limited"))
        second = self.refresh(t, NOW + timedelta(minutes=3), runtime=calls)
        self.assertEqual(second["refresh"], {"state": "RATE_LIMITED", "retry_after_seconds": 420})
        self.assertEqual(second["last_refresh"]["fetched_at"], first["last_refresh"]["fetched_at"])
        third = self.refresh(t, NOW + timedelta(minutes=10, seconds=1))
        self.assertEqual(third["refresh"]["state"], "REFRESHED")

    def test_failed_refresh_keeps_last_good_data_marked_stale(self):
        t = Table()
        self.refresh(t)
        later = NOW + timedelta(minutes=30)
        def broken(url, headers=None, form=None):
            raise OSError("network down")
        view = self.refresh(t, later, runtime=live_runtime(read=broken))
        yt = view["platforms"]["YouTube"]
        self.assertEqual((yt["status"], yt["last_attempt"]), ("stale", "error"))
        self.assertEqual(yt["fetched_at"], NOW.isoformat())
        self.assertEqual(yt["age_minutes"], 30)
        self.assertEqual(yt["metrics"]["subscribers"], 1200)
        self.assertTrue(yt["hint"])

    def test_old_data_becomes_stale_after_six_hours(self):
        t = Table()
        self.refresh(t)
        view = chat.analytics_operation(t, OWNER, "r5_analytics_view", NOW + timedelta(hours=7))
        self.assertEqual(view["platforms"]["Instagram"]["status"], "stale")
        self.assertEqual(view["platforms"]["Instagram"]["age_minutes"], 420)

    def test_view_is_read_only(self):
        t = Table()
        before = dict(t.items)
        chat.analytics_operation(t, OWNER, "r5_analytics_view", NOW)
        self.assertEqual(t.items, before)

    def test_history_is_bounded_and_produces_trends(self):
        t = Table()
        self.refresh(t)
        bigger = dict(ALL_SECRETS)
        def grown(url, headers=None, form=None):
            out = full_router(url, headers, form)
            if url.startswith(chat.LI_API + "networkSizes/"):
                out = {"firstDegreeSize": 700}
            return out
        view = self.refresh(t, NOW + timedelta(hours=25), runtime=live_runtime(bigger, grown))
        self.assertEqual(view["trends"]["li_followers"]["change_24h"], 60)
        self.assertEqual(len(view["trends"]["li_followers"]["points"]), 2)
        # Same-hour refreshes replace the latest point rather than growing history.
        self.refresh(t, NOW + timedelta(hours=25, minutes=11))
        points = json.loads(t.items[OWNER + chat.ANALYTICS_HISTORY]["data"])
        self.assertEqual(len(points), 2)
        many = [{"t": (NOW - timedelta(hours=h)).isoformat(), "k": {"li_followers": h}} for h in range(400, 0, -1)]
        t.items[OWNER + chat.ANALYTICS_HISTORY] = {"pk": OWNER + chat.ANALYTICS_HISTORY, "rev": 9, "data": json.dumps(many)}
        chat.analytics_history_append(t, OWNER, {"t": NOW.isoformat(), "k": {}}, NOW)
        self.assertEqual(len(json.loads(t.items[OWNER + chat.ANALYTICS_HISTORY]["data"])), chat.ANALYTICS_HISTORY_LIMIT)

    def test_linkedin_falls_back_to_labelled_manual_snapshot(self):
        t = Table()
        manual = {"LinkedIn": {"channel": "LinkedIn", "observed_at": "2026-12-09T10:00:00+05:30", "subscribers_or_followers": 610, "reach": 9000, "shares": 12, "monetized_streams": []}}
        t.items[OWNER + "#growth-snapshots-v1"] = {"pk": OWNER + "#growth-snapshots-v1", "rev": 1, "data": json.dumps(manual)}
        secrets = {k: v for k, v in ALL_SECRETS.items() if "linkedin" not in k}
        view = self.refresh(t, runtime=live_runtime(secrets))
        li = view["platforms"]["LinkedIn"]
        self.assertEqual((li["status"], li["source"], li["last_attempt"]), ("manual", "manual", "not_connected"))
        self.assertEqual(li["metrics"]["followers"], 610)
        self.assertIn("Community Management", li["hint"])
        self.assertEqual(view["monetization"]["LinkedIn"]["source"], "manual")
        fresh = {f["source"]: f for f in view["freshness"]}
        self.assertEqual(fresh["linkedin"]["status"], "manual")

    def test_flag_off_refresh_records_disabled_with_hint_and_no_provider_calls(self):
        t = Table()
        with patch.dict(os.environ, {"ANALYTICS_LIVE_ENABLED": "false"}):
            with patch("chat.analytics_http", side_effect=AssertionError("no provider calls")):
                view = chat.analytics_operation(t, OWNER, "r5_analytics_refresh", NOW)
        self.assertFalse(view["live_enabled"])
        self.assertEqual(view["platforms"]["YouTube"]["status"], "disabled")
        self.assertIn("ANALYTICS_LIVE_ENABLED", view["platforms"]["YouTube"]["hint"])


class MonetizationAndBusinessTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {"ANALYTICS_LIVE_ENABLED": "true"})
        self.env.start()

    def tearDown(self):
        self.env.stop()

    def test_live_youtube_drives_ypp_progress(self):
        t = Table()
        view = chat.analytics_operation(t, OWNER, "r5_analytics_refresh", NOW, live_runtime())
        yt = view["monetization"]["YouTube"]
        self.assertEqual(yt["source"], "live")
        self.assertEqual((yt["subscribers"], yt["watch_hours_365d"], yt["shorts_views_90d"], yt["uploads_90d"]), (1200, 4100.0, 1_250_000, 4))
        self.assertTrue(yt["ypp_tier1_fan_funding"]["eligible"])
        self.assertTrue(yt["ypp_tier2_adsense"]["eligible"])
        ig = view["monetization"]["Instagram"]
        self.assertEqual((ig["followers"], ig["creator_10k_pct"], ig["save_share_rate_pct"], ig["viral_benchmark_3pct_met"]), (2500, 25.0, 3.5, True))

    def test_manual_fills_fields_live_cannot_read(self):
        manual = {"YouTube": {"observed_at": "2026-12-01T10:00:00+05:30", "subscribers_or_followers": 900, "watch_hours_365d": 2500, "monetized_streams": ["affiliate"]}}
        cards = {"youtube": {"status": "partial", "fetched_at": NOW.isoformat(), "metrics": {"subscribers": 1200, "uploads_90d": 4, "watch_hours_365d": None, "shorts_views_90d": None, "avg_viewed_pct": None}}}
        snap = chat.analytics_growth_snapshots(manual, cards)["YouTube"]
        self.assertEqual((snap["subscribers_or_followers"], snap["watch_hours_365d"], snap["source"]), (1200, 2500, "live+manual"))
        self.assertEqual(snap["fields_from_manual"], ["watch_hours_365d"])
        self.assertEqual(snap["monetized_streams"], ["affiliate"])
        out = chat.r5_monetization_status({"YouTube": snap}, None)["YouTube"]
        self.assertEqual(out["fields_from_manual"], ["watch_hours_365d"])

    def test_newer_manual_snapshot_wins_over_older_live(self):
        manual = {"Instagram": {"observed_at": NOW.isoformat(), "subscribers_or_followers": 3000}}
        cards = {"instagram": {"status": "stale", "fetched_at": (NOW - timedelta(days=2)).isoformat(), "metrics": {"followers": 2500}}}
        self.assertEqual(chat.analytics_growth_snapshots(manual, cards)["Instagram"]["subscribers_or_followers"], 3000)

    def test_growth_view_uses_live_data(self):
        t = Table()
        chat.analytics_operation(t, OWNER, "r5_analytics_refresh", NOW, live_runtime())
        gv = json.loads(chat.r5_business_operation(t, OWNER, {"action": "r5_growth_view"}, NOW)["body"])
        self.assertEqual(gv["monetization"]["YouTube"]["subscribers"], 1200)
        self.assertEqual(gv["monetization"]["YouTube"]["source"], "live")

    def test_business_kpis_and_funnel_from_ledgers(self):
        t = Table()
        crm = chat.crm_empty()
        crm["companies"]["c1"] = {"domain": "acme.io", "name": "Acme", "source_id": "1", "source": "OWNER_REVIEWED"}
        crm["deals"]["d1"] = {"company_id": "c1", "name": "Audit", "stage": "PROPOSAL", "currency": "INR", "amount": "50000", "closed_at": None, "campaign": "", "source_id": "1", "source": "OWNER_REVIEWED"}
        crm["deals"]["d2"] = {"company_id": "c1", "name": "Pilot", "stage": "WON", "currency": "INR", "amount": "75000", "closed_at": (NOW - timedelta(days=4)).isoformat(), "campaign": "", "source_id": "2", "source": "OWNER_REVIEWED"}
        crm["activities"]["a1"] = {"contact_id": "x", "provider_id": "p1", "thread_id": "t1", "direction": "INBOUND", "at": (NOW - timedelta(days=2)).isoformat(), "subject": "Re"}
        t.items[OWNER + "#crm-v1"] = {"pk": OWNER + "#crm-v1", "rev": 3, "data": json.dumps(crm)}
        receipts = {"R1": {"receipt_id": "R1", "deal_id": "d2", "amount": "75000", "currency": "INR", "received_at": (NOW - timedelta(days=3)).isoformat(), "evidence_sha256": "0" * 64, "verified": True},
                    "R0": {"receipt_id": "R0", "deal_id": "d2", "amount": "100", "currency": "USD", "received_at": (NOW - timedelta(days=90)).isoformat(), "evidence_sha256": "1" * 64, "verified": True}}
        t.items[OWNER + "#business-receipts-v1"] = {"pk": OWNER + "#business-receipts-v1", "rev": 1, "data": json.dumps(receipts)}
        day = NOW.date().isoformat()
        t.items[OWNER + "#native-sales-slot#" + day + "#08:00"] = {"pk": "s", "state": "OBSERVED", "data": json.dumps({"sent": 3, "uncertain": 0, "first_contact_drafts": {"staged": 2}})}
        view = chat.analytics_operation(t, OWNER, "r5_analytics_refresh", NOW, live_runtime())
        kpi = {k["id"]: k for k in view["kpis"]}
        self.assertEqual(kpi["cash_30d"]["value"], "75000")
        self.assertEqual(kpi["cash_30d"]["by_currency"], {"INR": "75000"})
        self.assertEqual((kpi["open_deals"]["value"], kpi["wins_30d"]["value"], kpi["emails_sent_7d"]["value"]), (1, 1, 3))
        pipe = view["business"]["pipeline"]["metrics"]
        self.assertEqual((pipe["open_value"], pipe["won_value_30d"], pipe["replies_in_30d"]), ({"INR": "50000"}, {"INR": "75000"}, 1))
        self.assertEqual(view["business"]["cash"]["metrics"]["cash_total"], {"INR": "75000", "USD": "100"})
        funnel = {f["stage"]: f for f in view["funnel"]}
        self.assertEqual([f["stage"] for f in view["funnel"]], ["content", "reach", "clicks", "bookings", "deals", "won", "cash"])
        self.assertIsNone(funnel["clicks"]["value"])
        self.assertEqual(funnel["bookings"]["value"], 2)
        self.assertEqual(funnel["deals"]["conversion_pct"], 50.0)
        self.assertEqual(funnel["cash"]["value"], "75000")
        self.assertEqual(view["business"]["website"]["status"], "not_connected")
        self.assertEqual(view["business"]["calendly"]["status"], "ok")

    def test_empty_ledgers_are_unknown_not_zero(self):
        view = chat.analytics_operation(Table(), OWNER, "r5_analytics_view", NOW)
        kpi = {k["id"]: k for k in view["kpis"]}
        for k in ("cash_30d", "open_deals", "bookings_30d", "audience", "views_28d", "emails_sent_7d"):
            self.assertIsNone(kpi[k]["value"], k)
        self.assertEqual(view["business"]["pipeline"]["status"], "not_connected")


class EntryPointAndContractTests(unittest.TestCase):
    def test_scheduled_collector_off_by_default(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ANALYTICS_LIVE_ENABLED", None)
            self.assertEqual(chat.analytics_scheduled(Table(), NOW, Mock(side_effect=AssertionError)), {"status": "DISABLED"})

    def test_scheduled_collector_requires_owner(self):
        with patch.dict(os.environ, {"ANALYTICS_LIVE_ENABLED": "true", "ANALYTICS_OWNER": "bad owner"}):
            self.assertEqual(chat.analytics_scheduled(Table(), NOW, Mock(side_effect=AssertionError)), {"status": "OWNER_NOT_CONFIGURED"})

    def test_scheduled_collector_collects_and_respects_rate_limit(self):
        t = Table()
        with patch.dict(os.environ, {"ANALYTICS_LIVE_ENABLED": "true", "ANALYTICS_OWNER": OWNER}):
            out = chat.analytics_scheduled(t, NOW, live_runtime())
            self.assertEqual(out["status"], "COLLECTED")
            self.assertEqual(out["sources"]["youtube"], "ok")
            self.assertIn(OWNER + chat.ANALYTICS_HISTORY, t.items)
            self.assertEqual(chat.analytics_scheduled(t, NOW + timedelta(minutes=1), live_runtime())["status"], "RATE_LIMITED")

    def test_handler_routes_exact_scheduled_event_only(self):
        t = Table()
        db = Mock()
        db.Table.return_value = t
        with patch.dict(os.environ, {"CHAT_TABLE": "launchlayer-friday-next"}), patch("boto3.resource", return_value=db):
            os.environ.pop("ANALYTICS_LIVE_ENABLED", None)
            self.assertEqual(chat.handler({"action": "analytics_live_collect"}, None), {"status": "DISABLED"})
            # Any extra field is treated as an HTTP request and requires an authenticated principal.
            self.assertEqual(chat.handler({"action": "analytics_live_collect", "x": 1}, None)["statusCode"], 403)

    def test_http_actions_require_exact_body(self):
        with self.assertRaises(ValueError):
            chat.r5_business_operation(Table(), OWNER, {"action": "r5_analytics_view", "force": True}, NOW)
        with self.assertRaises(ValueError):
            chat.r5_business_operation(Table(), OWNER, {"action": "r5_analytics_refresh", "source": "youtube"}, NOW)
        r = chat.r5_business_operation(Table(), OWNER, {"action": "r5_analytics_view"}, NOW)
        self.assertEqual(r["statusCode"], 200)
        body = json.loads(r["body"])
        for field in ("kpis", "platforms", "business", "funnel", "monetization", "trends", "freshness", "last_refresh"):
            self.assertIn(field, body)
        self.assertFalse(body["publish_authorized"] or body["send_authorized"])

    def test_actions_registered_and_allowlisted(self):
        html = (ROOT / "docs/friday-next/index.html").read_text()
        allow = re.search(r"if\(!\[(.*?)\]\.includes\(action\)\)", html, re.S).group(1)
        names = set(re.findall(r"'([a-z0-9_]+)'", allow))
        for action in ("r5_analytics_view", "r5_analytics_refresh"):
            self.assertIn(action, chat.R5_ACTIONS)
            self.assertIn(action, names)
        self.assertTrue(set(chat.R5_ACTIONS) <= names)

    def test_panel_is_self_contained_and_valid(self):
        html = (ROOT / "docs/friday-next/index.html").read_text()
        ids = re.findall(r'\bid="([^"]+)"', html)
        self.assertEqual(len(ids), len(set(ids)))
        for ident in ("analyticsLivePanel", "analyticsRefresh", "analyticsKpis", "analyticsPlatforms", "analyticsFunnel", "analyticsMoney", "analyticsBusiness", "analyticsFreshness"):
            self.assertIn('id="' + ident + '"', html)
        scripts = re.findall(r"<script>(.*?)</script>", html, re.S)
        self.assertEqual(len(scripts), 1)
        node = shutil.which("node")
        if node:
            result = subprocess.run([node, "--check", "-"], input=scripts[0], encoding="utf-8", capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr[-2000:])

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_panel_renders_backend_payload(self):
        html = (ROOT / "docs/friday-next/index.html").read_text()
        script = re.findall(r"<script>(.*?)</script>", html, re.S)[0]
        start = script.index("// Live analytics panel")
        block = script[start:script.index("el('analyticsRefresh').onclick")]
        with patch.dict(os.environ, {"ANALYTICS_LIVE_ENABLED": "true"}):
            t = Table()
            manual = {"LinkedIn": {"observed_at": "2026-12-09T10:00:00+05:30", "subscribers_or_followers": 610}}
            t.items[OWNER + "#growth-snapshots-v1"] = {"pk": OWNER + "#growth-snapshots-v1", "rev": 1, "data": json.dumps(manual)}
            secrets = {k: v for k, v in ALL_SECRETS.items() if "linkedin" not in k}
            payload = chat.analytics_operation(t, OWNER, "r5_analytics_refresh", NOW, live_runtime(secrets))
            empty = chat.analytics_operation(Table(), OWNER, "r5_analytics_view", NOW)
        harness = """
const els={};function fake(){return {children:[],textContent:'',className:'',style:{},disabled:false,
 append(...n){this.children.push(...n)},prepend(n){this.children.unshift(n)},replaceChildren(...n){this.children=n}}}
const el=id=>els[id]||(els[id]=fake());
const document={createElement:()=>fake()};
function node(tag,value,cls=''){const n=fake();n.textContent=value;n.className=cls;return n}
const date=t=>String(t);
""" + block + """
const text=n=>[n.textContent,...n.children.map(text)].join(' ');
let all='';
for(const payload of PAYLOADS){renderAnalytics(payload);
 for(const id of ['analyticsKpis','analyticsPlatforms','analyticsFunnel','analyticsMoney','analyticsBusiness','analyticsFreshness'])if(!el(id).children.length)throw Error('empty '+id);
 all+=Object.values(els).map(text).join(' ');}
for(const bad of ['undefined','NaN'])if(all.includes(bad))throw Error('render '+bad+': '+all.slice(Math.max(0,all.indexOf(bad)-200),all.indexOf(bad)+50));if(!all.includes('Manual snapshot')||!all.includes('Not connected'))throw Error('render badges');
console.log('RENDER_OK');
""".replace("PAYLOADS", json.dumps([payload, empty]))
        result = subprocess.run([shutil.which("node"), "-"], input=harness, capture_output=True, encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        self.assertIn("RENDER_OK", result.stdout)

    def test_friday_and_worker_packages_build(self):
        name = "launchlayer-friday-next"
        raw = avengers_cd.build_package(name, avengers_cd.candidate_sources(name))
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            self.assertEqual(z.namelist(), ["chat.py"])
            compile(z.read("chat.py"), "chat.py", "exec")
        self.assertEqual(avengers_cd.package_sources(raw, name), avengers_cd.candidate_sources(name))
        worker = avengers_cd.build_package(avengers_cd.WORKER, avengers_cd.candidate_sources(avengers_cd.WORKER))
        self.assertIn("chat.py", avengers_cd.package_sources(worker, avengers_cd.WORKER))

    def test_no_credentials_in_source(self):
        source = (ROOT / "friday-next/chat.py").read_text()
        self.assertNotRegex(source, r"(?i)(EAA[A-Za-z0-9]{20,}|ya29\.[A-Za-z0-9_-]{20,}|AQ[A-Za-z0-9_-]{60,}|1//[A-Za-z0-9_-]{20,})")
        self.assertNotIn('"sending_enabled":True', source)


if __name__ == "__main__":
    unittest.main()
