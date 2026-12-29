"""Comprehensive unit and integration tests for Hawkeye autonomous scheduling engine."""
import hashlib
import io
import json
import os
import sys
import unittest
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hawkeye as h
import manager as m

IST = h.IST
DAY = "2026-12-28"
NOW = datetime.fromisoformat("2026-12-28T19:00:00+05:30")
VIDEO_SHORT = b"short-video-bytes-h264-aac" * 100
VIDEO_LONG = b"longform-video-bytes-1080p24" * 200
COVER_JPG = b"\xff\xd8\xff\xe0fake-jpeg-thumbnail-bytes"
COVER_PNG = b"\x89PNG\r\n\x1a\nfake-png-thumbnail-bytes"


class MemTable:
    """In-memory DynamoDB table supporting exact conditional writes used by Hawkeye."""

    def __init__(self):
        self.rows = {}

    def get_item(self, Key, **kw):
        pk = Key["pk"]
        return {"Item": dict(self.rows[pk])} if pk in self.rows else {}

    def put_item(self, Item, **kw):
        pk = Item["pk"]
        cond = kw.get("ConditionExpression")
        vals = kw.get("ExpressionAttributeValues") or {}
        names = kw.get("ExpressionAttributeNames") or {}
        existing = self.rows.get(pk)
        if cond == "attribute_not_exists(pk)" and existing is not None:
            raise h.ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "PutItem")
        if cond == "attribute_not_exists(rev)" and existing is not None and "rev" in existing:
            raise h.ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "PutItem")
        if cond in ("rev = :r", "rev = :rev"):
            expected = vals.get(":r", vals.get(":rev"))
            if existing is None or existing.get("rev") != expected:
                raise h.ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "PutItem")
        if cond == "count = :c":
            if existing is None or existing.get("count") != vals[":c"]:
                raise h.ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "PutItem")
        if cond == "#s = :s":
            attr = names.get("#s", "status")
            if existing is None or existing.get(attr) != vals[":s"]:
                raise h.ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "PutItem")
        if cond == "#d = :previous":
            if existing is None or existing.get("data") != vals[":previous"]:
                raise h.ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "PutItem")
        self.rows[pk] = dict(Item)


class MemS3:
    """Private versioned S3 mock enforcing ExpectedBucketOwner and VersionId."""

    def __init__(self):
        self.objects = {}

    def put(self, key, raw, version_id="v1"):
        self.objects[(key, version_id)] = raw
        return {"sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw), "version_id": version_id}

    def get_object(self, Bucket, Key, ExpectedBucketOwner=None, VersionId=None):
        assert Bucket == h.NATIVE_BUCKET
        assert ExpectedBucketOwner == h.NATIVE_ACCOUNT
        vid = VersionId or "v1"
        if (Key, vid) not in self.objects:
            raise h.ClientError({"Error": {"Code": "NoSuchKey", "Message": "Not found"}}, "GetObject")
        raw = self.objects[(Key, vid)]
        return {"Body": io.BytesIO(raw), "ContentLength": len(raw), "VersionId": vid}

    def generate_presigned_url(self, op, Params=None, ExpiresIn=3600):
        assert op == "get_object"
        return f"https://s3.ap-south-1.amazonaws.com/{Params['Bucket']}/{Params['Key']}?versionId={Params['VersionId']}"


def make_schema3_asset(
    s3,
    *,
    channel="YouTube",
    content_type=None,
    publish_at="2026-12-29T19:30:00+05:30",
    video_raw=VIDEO_SHORT,
    cover_raw=COVER_JPG,
    cover_ext=".jpg",
    title="Cloud Architect vs FDE | After Deployment Ep 1",
    copy="12,000 orders stuck on Friday at 7:42 PM. Watch the full architecture breakdown.",
    tags=None,
    asset_id="ep01-reel01",
    package_id="after-deployment-ep01-20261228",
    recovery_window_minutes=360,
    version_id="v1",
    thor_score=97,
    opening_score=4,
    include_pepper=True,
    include_owner=True,
    rights_clear=True,
):
    ctype = content_type or ("reel" if channel == "Instagram" else "short")
    vsha = hashlib.sha256(video_raw).hexdigest()
    csha = hashlib.sha256(cover_raw).hexdigest()
    vref = s3.put(f"{h.NATIVE_PREFIX}{vsha}.mp4", video_raw, version_id=version_id)
    cref = s3.put(f"{h.NATIVE_PREFIX}{csha}{cover_ext}", cover_raw, version_id=version_id)
    payload = {
        "schema": 3,
        "content_type": ctype,
        "timezone": "Asia/Kolkata",
        "publish_at": publish_at,
        "video": vref,
        "cover": cref,
        "title": title,
        "copy": copy,
        "tags": ["AWS", "DevOps", "AfterDeployment"] if tags is None else tags,
        "synthetic_disclosure": "AI-generated hosts with illustrative production scenarios by LaunchLayer.",
        "asset_id": asset_id,
        "package_id": package_id,
        "recovery_window_minutes": recovery_window_minutes,
    }
    base = {"channel": channel, "kind": "video", "native_payload": payload}
    fp = h.digest(base)
    out = dict(
        base,
        fingerprint=fp,
        rights_clear=rights_clear,
        technical_review=fp,
        thor_final_review=fp,
        thor_score=thor_score,
        thor_opening_review={
            "fingerprint": fp,
            "reviewer": "THOR",
            "stage": "FINAL_MEDIA",
            "critical_defects": False,
            "scores": {k: opening_score for k in h.OPENING_DIMS},
        },
    )
    if include_pepper:
        out["pepper_review"] = fp
    if include_owner:
        out["owner_approval"] = fp
    return out


def make_ssm(*, yt_scope="https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly", ig_token=None):
    ssm = Mock()
    ig_val = ig_token if ig_token is not None else json.dumps({
        "schema": 2,
        "login": "unified",
        "api_host": "graph.facebook.com",
        "ig_user_id": h.IG_ACTOR_ID,
        "access_token": "ig-live-tok",
    })
    params = {
        "/launchlayer/youtube/oauth": {
            "Parameter": {
                "Type": "SecureString",
                "Value": json.dumps({
                    "client_id": "yt-cid",
                    "client_secret": "yt-csec",
                    "refresh_token": "yt-rtok",
                    "scope": yt_scope,
                }),
            }
        },
        "/launchlayer/instagram/access-token": {
            "Parameter": {"Type": "SecureString", "Value": ig_val}
        },
    }
    ssm.get_parameter.side_effect = lambda Name, WithDecryption=True: params[Name]
    return ssm


def make_config(*, yt=True, ig=True, yt_cap=3, ig_cap=3, kill=False):
    return {
        "schema": 1,
        "global_enabled": True,
        "kill_switch": kill,
        "social": {
            "auto_publish_enabled": True,
            "channels": {
                "LinkedIn": {"enabled": False, "paused": False, "daily_cap": 1},
                "YouTube": {"enabled": yt, "paused": False, "daily_cap": yt_cap},
                "Instagram": {"enabled": ig, "paused": False, "daily_cap": ig_cap},
            },
        },
    }


def record_fresh_budget(table, now):
    h.record_budget(
        table,
        now.astimezone(IST).date().isoformat(),
        now,
        True,
        "AWS Budgets DescribeBudget",
        "USD actual=0.07; limit=2.50; forecast=0.08",
        now.isoformat(),
    )


def http_error(code, payload_dict=None):
    body = json.dumps(payload_dict or {}).encode("utf-8")
    return urllib.error.HTTPError("https://api.example.test", code, "err", {}, io.BytesIO(body))


class HawkeyeAutonomousSchedulingTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {"AUTONOMY_ENABLED": "true", "AUTO_PUBLISH_ENABLED": "true"})
        self.env.start()

    def tearDown(self):
        self.env.stop()

    def test_01_timezone_ist_to_utc_and_future_scheduled_publication(self):
        table, s3, ssm = MemTable(), MemS3(), make_ssm()
        record_fresh_budget(table, NOW)
        # Scheduled for tomorrow 19:30 IST == 14:00 UTC
        yt = make_schema3_asset(s3, channel="YouTube", content_type="short", publish_at="2026-12-29T19:30:00+05:30")
        # Validator parity between Hawkeye and Nick Fury manager
        self.assertEqual(h.validate_approved_assets([yt]), m.validate_pepper_assets([yt]))

        sched = h.schedule_approved_assets(table, DAY, NOW, [yt], h.digest([yt]), s3=s3)
        self.assertEqual(sched["status"], "SCHEDULED")
        self.assertFalse(sched["publication_authorized"])
        status = h.schedule_status(table, NOW)
        self.assertEqual(status["items"][0]["publish_at_utc"], "2026-12-29T14:00:00+00:00")
        self.assertEqual(status["items"][0]["timezone"], "Asia/Kolkata")
        self.assertEqual(status["items"][0]["state"], "SCHEDULED")

        calls = []

        def fake_http(url, headers=None, data=None, method=None):
            calls.append(("json", url))
            if "oauth2.googleapis.com/token" in url:
                return {"access_token": "yt-acc"}
            if "youtube/v3/channels" in url:
                return {"items": [{"id": h.YT_CHANNEL_ID}]}
            if "youtube/v3/videos" in url:
                return {"items": [{"id": "ytVid12345A", "snippet": {"channelId": h.YT_CHANNEL_ID}, "status": {"uploadStatus": "processed", "privacyStatus": "public"}}]}
            raise AssertionError(url)

        def fake_raw(url, headers=None, data=None, method=None, timeout=30):
            calls.append(("raw", method, url))
            if "uploadType=resumable" in url:
                return 200, {"location": "https://upload.googleapis.com/resumable/sess1"}, b""
            if "upload.googleapis.com/resumable/sess1" in url:
                return 200, {}, json.dumps({"id": "ytVid12345A"}).encode()
            if "thumbnails/set" in url:
                return 200, {}, json.dumps({"items": [{"default": {"url": "https://i.ytimg.com/thumb.jpg"}}]}).encode()
            raise AssertionError(url)

        # 1 minute BEFORE due time: must NOT publish early!
        early = datetime.fromisoformat("2026-12-29T19:29:00+05:30")
        record_fresh_budget(table, early)
        r_early = h.run_scheduled_queue(table, ssm, "2026-12-29", early, http_request=fake_http, raw_http_request=fake_raw, legacy_disabled=True, config=make_config(), s3=s3)
        self.assertEqual(r_early["published"], 0)
        self.assertEqual(calls, [])

        # At exact due time (19:30 IST == 14:00 UTC): publishes + applies custom thumbnail!
        due = datetime.fromisoformat("2026-12-29T14:00:00+00:00")
        r_due = h.run_scheduled_queue(table, ssm, "2026-12-29", due, http_request=fake_http, raw_http_request=fake_raw, legacy_disabled=True, config=make_config(), s3=s3)
        self.assertEqual(r_due["published"], 1)
        item = r_due["channels"]["YouTube"]["items"][0]
        self.assertEqual(item["status"], "PUBLISHED")
        self.assertEqual(item["provider_post_id"], "ytVid12345A")
        self.assertTrue(item["thumbnail_applied"])
        # Durable duplicate claim has NO TTL expiration
        fp_claim = table.rows[f"nickfury#autonomy#published-fp-v1#{yt['fingerprint']}"]
        self.assertEqual(fp_claim["status"], "PUBLISHED")
        self.assertNotIn("expires", fp_claim)

    def test_02_same_day_publication(self):
        table, s3, ssm = MemTable(), MemS3(), make_ssm()
        record_fresh_budget(table, NOW)
        # Same-day slot at 19:15 IST (non-half-hour slot supported in schema 3!)
        ig = make_schema3_asset(s3, channel="Instagram", content_type="reel", publish_at="2026-12-28T19:15:00+05:30", asset_id="same-day-reel")
        h.schedule_approved_assets(table, DAY, NOW, [ig], h.digest([ig]), s3=s3)

        def fake_http(url, headers=None, data=None, method=None):
            if url.endswith(f"{h.IG_ACTOR_ID}?fields=id,username"):
                return {"id": h.IG_ACTOR_ID, "username": "launchlayer.tech"}
            if url.endswith(f"{h.IG_ACTOR_ID}/media"):
                body = data.decode()
                self.assertIn("cover_url=", body)
                self.assertIn("media_type=REELS", body)
                return {"id": "ig_cont_01"}
            if "ig_cont_01?fields=status_code" in url:
                return {"status_code": "FINISHED"}
            if url.endswith(f"{h.IG_ACTOR_ID}/media_publish"):
                return {"id": "17900000000000001"}
            raise AssertionError(url)

        due = datetime.fromisoformat("2026-12-28T19:15:00+05:30")
        res = h.run_scheduled_queue(table, ssm, DAY, due, http_request=fake_http, legacy_disabled=True, config=make_config(), sleep=lambda _: None, s3=s3)
        self.assertEqual(res["published"], 1)
        self.assertEqual(res["channels"]["Instagram"]["items"][0]["provider_post_id"], "17900000000000001")

    def test_03_multiple_assets_both_platforms_independent_schedules_and_longform_s3_package(self):
        table, s3, ssm = MemTable(), MemS3(), make_ssm()
        # Independent schedules across multiple days:
        # Day 1 18:00 IST: YouTube long-form (PNG thumbnail)
        # Day 1 20:15 IST: YouTube Short (late evening IST, same day as long-form!)
        # Day 2 19:30 IST: Instagram Reel (independent time from YouTube)
        yt_long = make_schema3_asset(
            s3, channel="YouTube", content_type="long_form", publish_at="2026-12-29T18:00:00+05:30",
            video_raw=VIDEO_LONG, cover_raw=COVER_PNG, cover_ext=".png",
            title="After Deployment Ep 1 (Full Debate)", copy="Full 9-minute debate with chapters.",
            tags=["CloudArchitect", "FDE", "Terraform"], asset_id="ep01-longform",
        )
        yt_short = make_schema3_asset(
            s3, channel="YouTube", content_type="short", publish_at="2026-12-29T20:15:00+05:30",
            video_raw=VIDEO_SHORT, cover_raw=COVER_JPG,
            title="He Pushed to Prod at 7:42 PM Friday", copy="12,000 orders stuck.",
            tags=["Shorts", "AWS"], asset_id="ep01-reel01-yt",
        )
        ig_reel = make_schema3_asset(
            s3, channel="Instagram", content_type="reel", publish_at="2026-12-30T19:30:00+05:30",
            video_raw=VIDEO_SHORT, cover_raw=COVER_JPG,
            title="Friday 7:42 PM Hotfix", copy="7:42 PM Friday. 12,000 orders stuck in a dead queue.",
            tags=[], asset_id="ep01-reel01-ig",
        )
        manifest = {
            "schema": h.PACKAGE_SCHEMA,
            "package_id": "after-deployment-ep01-20261228",
            "timezone": "Asia/Kolkata",
            "native_only": True,
            "publora_fallback": False,
            "account_bindings": {
                "youtube_channel_id": h.YT_CHANNEL_ID,
                "instagram_account_id": h.IG_ACTOR_ID,
                "instagram_handle": "launchlayer.tech",
            },
            "assets": [yt_long, yt_short, ig_reel],
        }
        mkey = "hawkeye-campaign/packages/after-deployment-ep01-20261228/manifest.json"
        s3.put(mkey, json.dumps(manifest).encode("utf-8"), version_id="mv1")

        ingested = h.ingest_s3_content_package(table, DAY, NOW, s3, mkey, manifest_version_id="mv1")
        self.assertEqual(ingested["status"], "SCHEDULED")
        self.assertEqual(ingested["scheduled_count"], 3)
        self.assertFalse(ingested["publication_authorized"])
        # Re-ingesting the same S3 package is idempotent
        again = h.ingest_s3_content_package(table, DAY, NOW, s3, mkey, manifest_version_id="mv1")
        self.assertEqual(again["status"], "ALREADY_SCHEDULED")
        self.assertEqual(again["already_scheduled_count"], 3)

        uploaded_meta = []
        uploaded_thumbs = []
        yt_counter = [0]

        def fake_http(url, headers=None, data=None, method=None):
            if "oauth2.googleapis.com/token" in url:
                return {"access_token": "yt-acc"}
            if "youtube/v3/channels" in url:
                return {"items": [{"id": h.YT_CHANNEL_ID}]}
            if "youtube/v3/videos" in url:
                vid = url.split("id=")[-1]
                return {"items": [{"id": vid, "snippet": {"channelId": h.YT_CHANNEL_ID}, "status": {"uploadStatus": "processed", "privacyStatus": "public"}}]}
            if url.endswith(f"{h.IG_ACTOR_ID}?fields=id,username"):
                return {"id": h.IG_ACTOR_ID, "username": "launchlayer.tech"}
            if url.endswith(f"{h.IG_ACTOR_ID}/media"):
                return {"id": "ig_cont_day2"}
            if "ig_cont_day2?fields=status_code" in url:
                return {"status_code": "FINISHED"}
            if url.endswith(f"{h.IG_ACTOR_ID}/media_publish"):
                return {"id": "ig_post_day2"}
            raise AssertionError(url)

        def fake_raw(url, headers=None, data=None, method=None, timeout=30):
            if "uploadType=resumable" in url:
                uploaded_meta.append(json.loads(data.decode()))
                yt_counter[0] += 1
                return 200, {"location": f"https://upload.googleapis.com/sess/{yt_counter[0]}"}, b""
            if "upload.googleapis.com/sess/" in url:
                idx = url.rsplit("/", 1)[-1]
                return 200, {}, json.dumps({"id": f"ytVid00000{idx}"}).encode()
            if "thumbnails/set" in url:
                uploaded_thumbs.append((url, headers["Content-Type"]))
                return 200, {}, json.dumps({"items": [{"ok": True}]}).encode()
            raise AssertionError(url)

        # Tick on Day 1 at 20:30 IST: BOTH YouTube long-form & YouTube Short publish; IG stays SCHEDULED!
        t1 = datetime.fromisoformat("2026-12-29T20:30:00+05:30")
        record_fresh_budget(table, t1)
        r1 = h.run_scheduled_queue(table, ssm, "2026-12-29", t1, http_request=fake_http, raw_http_request=fake_raw, legacy_disabled=True, config=make_config(), sleep=lambda _: None, s3=s3)
        self.assertEqual(r1["published"], 2)
        self.assertEqual(len(uploaded_meta), 2)
        self.assertEqual(uploaded_thumbs[0][1], "image/png")
        self.assertEqual(uploaded_thumbs[1][1], "image/jpeg")
        self.assertIn("#Shorts", uploaded_meta[1]["snippet"]["description"])
        self.assertEqual(r1["channels"]["Instagram"]["published"], 0)

        # Tick on Day 2 at 19:30 IST: Instagram publishes independently!
        t2 = datetime.fromisoformat("2026-12-30T19:30:00+05:30")
        record_fresh_budget(table, t2)
        r2 = h.run_scheduled_queue(table, ssm, "2026-12-30", t2, http_request=fake_http, raw_http_request=fake_raw, legacy_disabled=True, config=make_config(), sleep=lambda _: None, s3=s3)
        self.assertEqual(r2["published"], 1)
        self.assertEqual(r2["channels"]["Instagram"]["items"][0]["provider_post_id"], "ig_post_day2")

    def test_04_missed_schedule_recovery_and_missed_expiry_alert(self):
        table, s3, ssm = MemTable(), MemS3(), make_ssm()
        # Asset 1: recoverable within 360 min window (outage lasted 2 hours)
        recoverable = make_schema3_asset(
            s3, channel="YouTube", content_type="short", publish_at="2026-12-29T10:00:00+05:30",
            video_raw=b"recoverable-video-bytes", recovery_window_minutes=360, asset_id="recover-1",
        )
        # Asset 2: short 60 min recovery window (outage exceeded deadline -> MISSED_EXPIRED + alert!)
        expired = make_schema3_asset(
            s3, channel="Instagram", content_type="reel", publish_at="2026-12-29T10:00:00+05:30",
            video_raw=b"expired-video-bytes", recovery_window_minutes=60, asset_id="expired-1",
        )
        h.schedule_approved_assets(table, DAY, NOW, [recoverable, expired], h.digest([recoverable, expired]), s3=s3)

        def fake_http(url, headers=None, data=None, method=None):
            if "oauth2.googleapis.com/token" in url:
                return {"access_token": "yt-acc"}
            if "youtube/v3/channels" in url:
                return {"items": [{"id": h.YT_CHANNEL_ID}]}
            if "youtube/v3/videos" in url:
                return {"items": [{"id": "ytRec123456", "snippet": {"channelId": h.YT_CHANNEL_ID}, "status": {"uploadStatus": "processed", "privacyStatus": "public"}}]}
            raise AssertionError(url)

        def fake_raw(url, headers=None, data=None, method=None, timeout=30):
            if "uploadType=resumable" in url:
                return 200, {"location": "https://upload.googleapis.com/sess/rec"}, b""
            if "upload.googleapis.com/sess/rec" in url:
                return 200, {}, json.dumps({"id": "ytRec123456"}).encode()
            if "thumbnails/set" in url:
                return 200, {}, json.dumps({"items": [{"ok": True}]}).encode()
            raise AssertionError(url)

        # Service comes back 2 hours late (12:00 IST)
        recovered_at = datetime.fromisoformat("2026-12-29T12:00:00+05:30")
        record_fresh_budget(table, recovered_at)
        res = h.run_scheduled_queue(table, ssm, "2026-12-29", recovered_at, http_request=fake_http, raw_http_request=fake_raw, legacy_disabled=True, config=make_config(), s3=s3)
        self.assertEqual(res["published"], 1)
        self.assertTrue(res["channels"]["YouTube"]["items"][0]["recovered"])
        self.assertEqual(res["channels"]["Instagram"]["items"][0]["status"], "MISSED_EXPIRED")

        st = h.schedule_status(table, recovered_at)
        alert_codes = [a["code"] for a in st["alerts_today"]]
        self.assertIn("MISSED_SCHEDULE", alert_codes)

    def test_05_duplicate_scheduler_invocation_blocked(self):
        table, s3, ssm = MemTable(), MemS3(), make_ssm()
        ig = make_schema3_asset(s3, channel="Instagram", content_type="reel", publish_at="2026-12-28T19:00:00+05:30")
        h.schedule_approved_assets(table, DAY, NOW, [ig], h.digest([ig]), s3=s3)
        record_fresh_budget(table, NOW)

        publish_calls = [0]

        def fake_http(url, headers=None, data=None, method=None):
            if url.endswith(f"{h.IG_ACTOR_ID}?fields=id,username"):
                return {"id": h.IG_ACTOR_ID, "username": "launchlayer.tech"}
            if url.endswith(f"{h.IG_ACTOR_ID}/media"):
                return {"id": "ig_c_dup"}
            if "ig_c_dup?fields=status_code" in url:
                return {"status_code": "FINISHED"}
            if url.endswith(f"{h.IG_ACTOR_ID}/media_publish"):
                publish_calls[0] += 1
                return {"id": "ig_p_dup"}
            raise AssertionError(url)

        r1 = h.run_scheduled_queue(table, ssm, DAY, NOW, http_request=fake_http, legacy_disabled=True, config=make_config(), sleep=lambda _: None, s3=s3)
        r2 = h.run_scheduled_queue(table, ssm, DAY, NOW + timedelta(minutes=1), http_request=fake_http, legacy_disabled=True, config=make_config(), sleep=lambda _: None, s3=s3)
        self.assertEqual(r1["published"], 1)
        self.assertEqual(r2["published"], 0)
        self.assertEqual(publish_calls[0], 1)

        # Even attempting to schedule the same video with a brand-new title/slot on Instagram is blocked!
        ig_clone = make_schema3_asset(s3, channel="Instagram", content_type="reel", publish_at="2026-12-30T19:00:00+05:30", title="Different Title Same Video")
        with self.assertRaises(ValueError):
            h.schedule_approved_assets(table, DAY, NOW, [ig_clone], h.digest([ig_clone]), s3=s3)

    def test_06_expired_credentials_terminal_no_retry_and_alert(self):
        table, s3, ssm = MemTable(), MemS3(), make_ssm()
        ig = make_schema3_asset(s3, channel="Instagram", content_type="reel", publish_at="2026-12-28T19:00:00+05:30")
        h.schedule_approved_assets(table, DAY, NOW, [ig], h.digest([ig]), s3=s3)
        record_fresh_budget(table, NOW)

        attempts = [0]

        def expired_http(url, headers=None, data=None, method=None):
            attempts[0] += 1
            raise http_error(401, {"error": {"code": 190, "message": "Session has expired"}})

        r1 = h.run_scheduled_queue(table, ssm, DAY, NOW, http_request=expired_http, legacy_disabled=True, config=make_config(), s3=s3)
        self.assertEqual(r1["channels"]["Instagram"]["items"][0]["status"], "FAILED_TERMINAL")
        self.assertEqual(r1["channels"]["Instagram"]["items"][0]["reason"], "CREDENTIALS_EXPIRED")
        # Subsequent tick must NOT retry a terminal credential failure
        h.run_scheduled_queue(table, ssm, DAY, NOW + timedelta(minutes=15), http_request=expired_http, legacy_disabled=True, config=make_config(), s3=s3)
        self.assertEqual(attempts[0], 1)
        alerts = h.schedule_status(table, NOW)["alerts_today"]
        self.assertTrue(any(a["code"] == "CREDENTIALS_EXPIRED" for a in alerts))

    def test_07_insufficient_permissions_blocked_terminal(self):
        table, s3 = MemTable(), MemS3()
        ssm = make_ssm(yt_scope="https://www.googleapis.com/auth/youtube.readonly")
        yt = make_schema3_asset(s3, channel="YouTube", content_type="short", publish_at="2026-12-28T19:00:00+05:30")
        h.schedule_approved_assets(table, DAY, NOW, [yt], h.digest([yt]), s3=s3)
        record_fresh_budget(table, NOW)

        res = h.run_scheduled_queue(table, ssm, DAY, NOW, legacy_disabled=True, config=make_config(), s3=s3)
        self.assertEqual(res["channels"]["YouTube"]["items"][0]["status"], "FAILED_TERMINAL")
        self.assertEqual(res["channels"]["YouTube"]["items"][0]["reason"], "INSUFFICIENT_PERMISSIONS")
        self.assertTrue(any(a["code"] == "INSUFFICIENT_PERMISSIONS" for a in h.schedule_status(table, NOW)["alerts_today"]))

    def test_08_partial_platform_failure_isolates_healthy_platform(self):
        table, s3, ssm = MemTable(), MemS3(), make_ssm()
        yt = make_schema3_asset(s3, channel="YouTube", content_type="short", publish_at="2026-12-28T19:00:00+05:30", asset_id="part-yt")
        ig = make_schema3_asset(s3, channel="Instagram", content_type="reel", publish_at="2026-12-28T19:00:00+05:30", asset_id="part-ig")
        h.schedule_approved_assets(table, DAY, NOW, [yt, ig], h.digest([yt, ig]), s3=s3)
        record_fresh_budget(table, NOW)

        def fake_http(url, headers=None, data=None, method=None):
            if "oauth2.googleapis.com/token" in url:
                return {"access_token": "yt-acc"}
            if "youtube/v3/channels" in url:
                return {"items": [{"id": h.YT_CHANNEL_ID}]}
            if "youtube/v3/videos" in url:
                return {"items": [{"id": "ytPart12345", "snippet": {"channelId": h.YT_CHANNEL_ID}, "status": {"uploadStatus": "processed", "privacyStatus": "public"}}]}
            if "graph.facebook.com" in url:
                raise http_error(403, {"error": {"code": 200, "message": "Permission denied"}})
            raise AssertionError(url)

        def fake_raw(url, headers=None, data=None, method=None, timeout=30):
            if "uploadType=resumable" in url:
                return 200, {"location": "https://upload.googleapis.com/sess/p"}, b""
            if "upload.googleapis.com/sess/p" in url:
                return 200, {}, json.dumps({"id": "ytPart12345"}).encode()
            if "thumbnails/set" in url:
                return 200, {}, json.dumps({"items": [{"ok": True}]}).encode()
            raise AssertionError(url)

        res = h.run_scheduled_queue(table, ssm, DAY, NOW, http_request=fake_http, raw_http_request=fake_raw, legacy_disabled=True, config=make_config(), s3=s3)
        self.assertEqual(res["published"], 1)
        self.assertEqual(res["channels"]["YouTube"]["items"][0]["status"], "PUBLISHED")
        self.assertEqual(res["channels"]["Instagram"]["items"][0]["status"], "FAILED_TERMINAL")
        alerts = [a["code"] for a in h.schedule_status(table, NOW)["alerts_today"]]
        self.assertIn("PARTIAL_PLATFORM_FAILURE", alerts)

    def test_09_network_timeout_after_submission_never_retries_and_reconciles(self):
        table, s3, ssm = MemTable(), MemS3(), make_ssm()
        yt = make_schema3_asset(s3, channel="YouTube", content_type="short", publish_at="2026-12-28T19:00:00+05:30", title="Timeout Reconciliation Test")
        ig = make_schema3_asset(s3, channel="Instagram", content_type="reel", publish_at="2026-12-28T19:00:00+05:30", copy="IG timeout reconciliation test.")
        h.schedule_approved_assets(table, DAY, NOW, [yt, ig], h.digest([yt, ig]), s3=s3)
        record_fresh_budget(table, NOW)

        yt_uploads = [0]
        ig_publishes = [0]
        phase = ["timeout"]

        def fake_http(url, headers=None, data=None, method=None):
            if "oauth2.googleapis.com/token" in url:
                return {"access_token": "yt-acc"}
            if "youtube/v3/channels?part=id" in url:
                return {"items": [{"id": h.YT_CHANNEL_ID}]}
            if "youtube/v3/channels?part=contentDetails" in url:
                return {"items": [{"contentDetails": {"relatedPlaylists": {"uploads": "UUOafZATka7QRig0GFKX9n6w"}}}]}
            if "youtube/v3/playlistItems" in url:
                if phase[0] == "not_found":
                    return {"items": []}
                return {"items": [{"snippet": {"title": "Timeout Reconciliation Test", "publishedAt": "2026-12-28T13:31:00Z", "resourceId": {"videoId": "ytRecov9999"}}}]}
            if "youtube/v3/videos" in url:
                return {"items": [{"id": "ytRecov9999", "snippet": {"channelId": h.YT_CHANNEL_ID}, "status": {"uploadStatus": "processed", "privacyStatus": "public"}}]}
            if url.endswith(f"{h.IG_ACTOR_ID}?fields=id,username"):
                return {"id": h.IG_ACTOR_ID, "username": "launchlayer.tech"}
            if url.endswith(f"{h.IG_ACTOR_ID}/media"):
                return {"id": "ig_cont_to"}
            if "ig_cont_to?fields=status_code" in url:
                return {"status_code": "FINISHED" if phase[0] != "reconcile_found" else "PUBLISHED"}
            if url.endswith(f"{h.IG_ACTOR_ID}/media_publish"):
                ig_publishes[0] += 1
                raise TimeoutError("timed out after IG media_publish POST")
            if f"{h.IG_ACTOR_ID}/media?fields=id,caption,timestamp,media_type" in url:
                normalized_ig = h.validate_approved_assets([ig])[0]
                expected = h._with_disclosure("IG timeout reconciliation test.", normalized_ig)
                return {"data": [{"id": "ig_recov_777", "caption": expected, "timestamp": "2026-12-28T13:31:00+0000", "media_type": "REELS"}]}
            raise AssertionError(url)

        def fake_raw(url, headers=None, data=None, method=None, timeout=30):
            if "uploadType=resumable" in url:
                return 200, {"location": "https://upload.googleapis.com/sess/to"}, b""
            if "upload.googleapis.com/sess/to" in url:
                yt_uploads[0] += 1
                raise TimeoutError("timed out after final YouTube PUT")
            raise AssertionError(url)

        # First tick: both time out AFTER submission -> UNCERTAIN + durable non-expiring locks!
        r1 = h.run_scheduled_queue(table, ssm, DAY, NOW, http_request=fake_http, raw_http_request=fake_raw, legacy_disabled=True, config=make_config(), sleep=lambda _: None, s3=s3)
        self.assertEqual(r1["published"], 0)
        self.assertEqual(r1["channels"]["YouTube"]["items"][0]["status"], "UNCERTAIN")
        self.assertEqual(r1["channels"]["Instagram"]["items"][0]["status"], "UNCERTAIN")
        self.assertNotIn("expires", table.rows[f"nickfury#autonomy#published-fp-v1#{yt['fingerprint']}"])
        self.assertNotIn("expires", table.rows[f"nickfury#autonomy#published-fp-v1#{ig['fingerprint']}"])

        # Second tick while platform has not confirmed yet -> MUST NOT replay/re-upload!
        phase[0] = "not_found"
        r2 = h.run_scheduled_queue(table, ssm, DAY, NOW + timedelta(minutes=10), http_request=fake_http, raw_http_request=fake_raw, legacy_disabled=True, config=make_config(), sleep=lambda _: None, s3=s3)
        self.assertEqual(r2["published"], 0)
        self.assertEqual(yt_uploads[0], 1)
        self.assertEqual(ig_publishes[0], 1)

        # Third tick: platform readback confirms BOTH actually published -> reconciled to PUBLISHED without re-submitting!
        phase[0] = "reconcile_found"
        r3 = h.run_scheduled_queue(table, ssm, DAY, NOW + timedelta(minutes=20), http_request=fake_http, raw_http_request=fake_raw, legacy_disabled=True, config=make_config(), sleep=lambda _: None, s3=s3)
        self.assertEqual(r3["published"], 2)
        self.assertEqual(yt_uploads[0], 1)
        self.assertEqual(ig_publishes[0], 1)
        self.assertEqual(r3["channels"]["YouTube"]["items"][0]["provider_post_id"], "ytRecov9999")
        self.assertEqual(r3["channels"]["Instagram"]["items"][0]["provider_post_id"], "ig_recov_777")

    def test_10_bounded_exponential_backoff_and_retry_exhaustion(self):
        table, s3, ssm = MemTable(), MemS3(), make_ssm()
        yt = make_schema3_asset(s3, channel="YouTube", content_type="short", publish_at="2026-12-28T19:00:00+05:30")
        h.schedule_approved_assets(table, DAY, NOW, [yt], h.digest([yt]), s3=s3)
        record_fresh_budget(table, NOW)

        attempts = [0]

        def transient_http(url, headers=None, data=None, method=None):
            attempts[0] += 1
            raise http_error(503, {"error": "backend unavailable"})

        # Attempt 1 at 19:00 -> RETRY_SCHEDULED (+300s = 19:05)
        r1 = h.run_scheduled_queue(table, ssm, DAY, NOW, http_request=transient_http, legacy_disabled=True, config=make_config(yt_cap=1), s3=s3)
        self.assertEqual(r1["channels"]["YouTube"]["items"][0]["status"], "RETRY_SCHEDULED")
        self.assertEqual(attempts[0], 1)

        # Too early (19:02) -> RETRY_WAITING (no HTTP call!)
        r_wait = h.run_scheduled_queue(table, ssm, DAY, NOW + timedelta(minutes=2), http_request=transient_http, legacy_disabled=True, config=make_config(yt_cap=1), s3=s3)
        self.assertEqual(r_wait["channels"]["YouTube"]["items"][0]["status"], "RETRY_WAITING")
        self.assertEqual(attempts[0], 1)

        # Attempt 2 at 19:05 -> RETRY_SCHEDULED (+600s = 19:15)
        r2 = h.run_scheduled_queue(table, ssm, DAY, NOW + timedelta(minutes=5), http_request=transient_http, legacy_disabled=True, config=make_config(yt_cap=1), s3=s3)
        self.assertEqual(r2["channels"]["YouTube"]["items"][0]["status"], "RETRY_SCHEDULED")
        self.assertEqual(attempts[0], 2)

        # Attempt 3 at 19:15 -> FAILED_TERMINAL (RETRY_EXHAUSTED + alert)
        r3 = h.run_scheduled_queue(table, ssm, DAY, NOW + timedelta(minutes=15), http_request=transient_http, legacy_disabled=True, config=make_config(yt_cap=1), s3=s3)
        self.assertEqual(r3["channels"]["YouTube"]["items"][0]["status"], "FAILED_TERMINAL")
        self.assertEqual(r3["channels"]["YouTube"]["items"][0]["reason"], "RETRY_EXHAUSTED")
        self.assertEqual(attempts[0], 3)

        # Attempt 4 at 19:45 -> terminal, never tried again!
        h.run_scheduled_queue(table, ssm, DAY, NOW + timedelta(minutes=45), http_request=transient_http, legacy_disabled=True, config=make_config(yt_cap=1), s3=s3)
        self.assertEqual(attempts[0], 3)
        self.assertTrue(any(a["code"] == "RETRY_EXHAUSTED" for a in h.schedule_status(table, NOW)["alerts_today"]))

    def test_11_unapproved_content_rejected_across_all_gates(self):
        table, s3 = MemTable(), MemS3()
        cases = [
            make_schema3_asset(s3, include_owner=False),
            make_schema3_asset(s3, include_pepper=False),
            make_schema3_asset(s3, thor_score=94),
            make_schema3_asset(s3, opening_score=3),  # 15/20 < 18/20
            make_schema3_asset(s3, rights_clear=False),
        ]
        for bad in cases:
            with self.assertRaises(ValueError):
                h.schedule_approved_assets(table, DAY, NOW, [bad], h.digest([bad]), s3=s3)
        self.assertNotIn(h.SCHEDULE_INDEX_KEY, table.rows)

    def test_12_asset_fingerprint_mismatch_blocked_at_intake_and_execution(self):
        table, s3, ssm = MemTable(), MemS3(), make_ssm()
        yt = make_schema3_asset(s3, channel="YouTube", content_type="short", publish_at="2026-12-28T19:00:00+05:30")
        # Tamper before intake -> rejected!
        tampered = json.loads(json.dumps(yt))
        tampered["native_payload"]["title"] = "Tampered Unapproved Title"
        with self.assertRaises(ValueError):
            h.schedule_approved_assets(table, DAY, NOW, [tampered], h.digest([tampered]), s3=s3)

        # Schedule legitimate asset, then simulate ledger tampering before execution -> blocked at execution!
        h.schedule_approved_assets(table, DAY, NOW, [yt], h.digest([yt]), s3=s3)
        record_fresh_budget(table, NOW)
        row = table.rows[h._schedule_item_key(yt["fingerprint"])]
        rec = json.loads(row["data"])
        rec["asset"]["native_payload"]["copy"] = "Injected unauthorized copy"
        row["data"] = json.dumps(rec)

        http_mock = Mock(side_effect=AssertionError("must not call platform API on tampered asset"))
        res = h.run_scheduled_queue(table, ssm, DAY, NOW, http_request=http_mock, legacy_disabled=True, config=make_config(), s3=s3)
        self.assertEqual(res["published"], 0)
        self.assertEqual(res["channels"]["YouTube"]["items"][0]["status"], "FAILED_TERMINAL")
        self.assertEqual(res["channels"]["YouTube"]["items"][0]["reason"], "AUTHORIZATION_REJECTED")
        http_mock.assert_not_called()

    def test_13_safety_gates_default_off_kill_switch_and_legacy_enabled(self):
        table, s3, ssm = MemTable(), MemS3(), make_ssm()
        yt = make_schema3_asset(s3, channel="YouTube", content_type="short", publish_at="2026-12-28T19:00:00+05:30")
        h.schedule_approved_assets(table, DAY, NOW, [yt], h.digest([yt]), s3=s3)
        record_fresh_budget(table, NOW)

        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(h.run_scheduled_queue(table, ssm, DAY, NOW, legacy_disabled=True, config=make_config(), s3=s3)["status"], "DISABLED")
        self.assertEqual(h.run_scheduled_queue(table, ssm, DAY, NOW, legacy_disabled=False, config=make_config(), s3=s3)["status"], "BLOCKED")
        self.assertEqual(h.run_scheduled_queue(table, ssm, DAY, NOW, legacy_disabled=True, config=make_config(kill=True), s3=s3)["status"], "BLOCKED")

    def test_14_reconcile_native_never_publishes_when_allow_publish_false(self):
        table, s3, ssm = MemTable(), MemS3(), make_ssm()
        ig = make_schema3_asset(s3, channel="Instagram", content_type="reel", publish_at="2026-12-28T19:00:00+05:30")
        h.schedule_approved_assets(table, DAY, NOW, [ig], h.digest([ig]), s3=s3)
        record_fresh_budget(table, NOW)

        # Put item into CONTAINER_PENDING first
        def pending_http(url, headers=None, data=None, method=None):
            if url.endswith(f"{h.IG_ACTOR_ID}?fields=id,username"):
                return {"id": h.IG_ACTOR_ID, "username": "launchlayer.tech"}
            if url.endswith(f"{h.IG_ACTOR_ID}/media"):
                return {"id": "ig_c_hold"}
            if "ig_c_hold?fields=status_code" in url:
                return {"status_code": "IN_PROGRESS"}
            raise AssertionError(url)

        h.run_scheduled_queue(table, ssm, DAY, NOW, http_request=pending_http, legacy_disabled=True, config=make_config(), sleep=lambda _: None, s3=s3)

        # Now Meta reports FINISHED, but hawkeye_reconcile_native (allow_publish=False) MUST NOT call media_publish!
        def finished_http(url, headers=None, data=None, method=None):
            if url.endswith(f"{h.IG_ACTOR_ID}?fields=id,username"):
                return {"id": h.IG_ACTOR_ID, "username": "launchlayer.tech"}
            if "ig_c_hold?fields=status_code" in url:
                return {"status_code": "FINISHED"}
            if url.endswith("/media_publish"):
                raise AssertionError("read-only reconcile must NEVER call media_publish")
            raise AssertionError(url)

        rec = h.reconcile_scheduled_queue(table, ssm, DAY, NOW + timedelta(minutes=5), http_fn=finished_http, sleep=lambda _: None)
        self.assertEqual(rec["outcomes"][ig["fingerprint"]]["status"], "CONTAINER_FINISHED_HOLD")
        self.assertFalse(rec["publication_authorized"])

    def test_15_youtube_multichunk_resumable_upload_handles_http_308(self):
        table, s3, ssm = MemTable(), MemS3(), make_ssm()
        raw_vid = b"A" * 5000 + b"B" * 5000 + b"C" * 2000  # 12,000 bytes -> 3 chunks at 4096 chunk size
        yt = make_schema3_asset(s3, channel="YouTube", content_type="long_form", publish_at="2026-12-28T19:00:00+05:30", video_raw=raw_vid)
        h.schedule_approved_assets(table, DAY, NOW, [yt], h.digest([yt]), s3=s3)
        record_fresh_budget(table, NOW)

        received_ranges = []
        received_bytes = bytearray()

        def fake_http(url, headers=None, data=None, method=None):
            if "oauth2.googleapis.com/token" in url:
                return {"access_token": "yt-acc"}
            if "youtube/v3/channels" in url:
                return {"items": [{"id": h.YT_CHANNEL_ID}]}
            if "youtube/v3/videos" in url:
                return {"items": [{"id": "ytChunk1234", "snippet": {"channelId": h.YT_CHANNEL_ID}, "status": {"uploadStatus": "processed", "privacyStatus": "public"}}]}
            raise AssertionError(url)

        def fake_raw(url, headers=None, data=None, method=None, timeout=30):
            if "uploadType=resumable" in url:
                return 200, {"location": "https://upload.googleapis.com/upload/youtube/v3/videos?upload_id=abc"}, b""
            if "upload.googleapis.com/upload/youtube/v3/videos" in url:
                received_ranges.append(headers["Content-Range"])
                received_bytes.extend(data)
                if len(received_bytes) < len(raw_vid):
                    return 308, {"range": f"bytes=0-{len(received_bytes)-1}"}, b""
                return 200, {}, json.dumps({"id": "ytChunk1234"}).encode()
            if "thumbnails/set" in url:
                return 200, {}, json.dumps({"items": [{"ok": True}]}).encode()
            raise AssertionError(url)

        with patch.object(h, "YOUTUBE_CHUNK_SIZE", 4096):
            res = h.run_scheduled_queue(table, ssm, DAY, NOW, http_request=fake_http, raw_http_request=fake_raw, legacy_disabled=True, config=make_config(), s3=s3)
        self.assertEqual(res["published"], 1)
        self.assertEqual(len(received_ranges), 3)
        self.assertEqual(received_ranges[0], "bytes 0-4095/12000")
        self.assertEqual(received_ranges[1], "bytes 4096-8191/12000")
        self.assertEqual(received_ranges[2], "bytes 8192-11999/12000")
        self.assertEqual(bytes(received_bytes), raw_vid)

        # Also verify _official_http_raw converts HTTPError(308) into (308, headers, body)
        err308 = urllib.error.HTTPError("https://upload.googleapis.com/test", 308, "Resume Incomplete", {"Range": "bytes=0-4095"}, io.BytesIO(b""))
        with patch.object(h.urllib.request, "build_opener") as mock_opener:
            mock_opener.return_value.open.side_effect = err308
            st, hdrs, body = h._official_http_raw("https://upload.googleapis.com/test", method="PUT", data=b"x")
        self.assertEqual(st, 308)
        self.assertEqual(hdrs.get("range"), "bytes=0-4095")

    def test_16_channel_uncertain_freezes_subsequent_slots_on_same_channel_only(self):
        table, s3, ssm = MemTable(), MemS3(), make_ssm()
        yt1 = make_schema3_asset(s3, channel="YouTube", content_type="short", publish_at="2026-12-28T18:00:00+05:30", video_raw=b"yt1-bytes", asset_id="yt1")
        yt2 = make_schema3_asset(s3, channel="YouTube", content_type="long_form", publish_at="2026-12-28T18:30:00+05:30", video_raw=b"yt2-bytes", asset_id="yt2")
        ig1 = make_schema3_asset(s3, channel="Instagram", content_type="reel", publish_at="2026-12-28T18:00:00+05:30", video_raw=b"ig1-bytes", asset_id="ig1")
        h.schedule_approved_assets(table, DAY, NOW - timedelta(hours=2), [yt1, yt2, ig1], h.digest([yt1, yt2, ig1]), s3=s3)
        record_fresh_budget(table, NOW)

        yt_put_calls = [0]

        def fake_http(url, headers=None, data=None, method=None):
            if "oauth2.googleapis.com/token" in url:
                return {"access_token": "yt-acc"}
            if "youtube/v3/channels" in url:
                return {"items": [{"id": h.YT_CHANNEL_ID}]}
            if url.endswith(f"{h.IG_ACTOR_ID}?fields=id,username"):
                return {"id": h.IG_ACTOR_ID, "username": "launchlayer.tech"}
            if url.endswith(f"{h.IG_ACTOR_ID}/media"):
                return {"id": "ig_c_ok"}
            if "ig_c_ok?fields=status_code" in url:
                return {"status_code": "FINISHED"}
            if url.endswith(f"{h.IG_ACTOR_ID}/media_publish"):
                return {"id": "ig_p_ok"}
            raise AssertionError(url)

        def fake_raw(url, headers=None, data=None, method=None, timeout=30):
            if "uploadType=resumable" in url:
                return 200, {"location": "https://upload.googleapis.com/sess/u"}, b""
            if "upload.googleapis.com/sess/u" in url:
                yt_put_calls[0] += 1
                raise TimeoutError("post-submit timeout on yt1")
            raise AssertionError(url)

        res = h.run_scheduled_queue(table, ssm, DAY, NOW, http_request=fake_http, raw_http_request=fake_raw, legacy_disabled=True, config=make_config(), sleep=lambda _: None, s3=s3)
        # yt1 hit UNCERTAIN -> yt2 MUST NOT even be attempted; IG publishes cleanly!
        self.assertEqual(yt_put_calls[0], 1)
        self.assertEqual(len(res["channels"]["YouTube"]["items"]), 1)
        self.assertEqual(res["channels"]["YouTube"]["items"][0]["status"], "UNCERTAIN")
        self.assertEqual(table.rows["nickfury#autonomy#delivery-state-v1#YouTube"]["status"], "UNCERTAIN")
        self.assertEqual(res["channels"]["Instagram"]["items"][0]["status"], "PUBLISHED")

    def test_17_disclosure_whitespace_rejected_and_near_cap_copy_preserves_disclosure(self):
        s3 = MemS3()
        ws = make_schema3_asset(s3, channel="YouTube", content_type="short")
        ws["native_payload"]["synthetic_disclosure"] = "            "
        ws["fingerprint"] = h.digest({"channel": ws["channel"], "kind": "video", "native_payload": ws["native_payload"]})
        for k in ("technical_review", "owner_approval", "pepper_review", "thor_final_review"):
            ws[k] = ws["fingerprint"]
        ws["thor_opening_review"]["fingerprint"] = ws["fingerprint"]
        for validator in (h.validate_approved_assets, m.validate_pepper_assets):
            with self.assertRaises(ValueError):
                validator([ws])

        # Near-cap copy must NEVER truncate off synthetic_disclosure or #Shorts
        long_copy = "X" * 4990
        yt = make_schema3_asset(s3, channel="YouTube", content_type="short", copy=long_copy)
        norm = h.validate_approved_assets([yt])[0]
        composed = h._compose_platform_text(norm["native_payload"]["copy"], norm, 5000, suffix="#Shorts")
        self.assertLessEqual(len(composed), 5000)
        self.assertIn(norm["synthetic_disclosure"], composed)
        self.assertIn("#Shorts", composed)

    def test_18_batch_scheduling_is_atomic_no_orphans_on_mid_batch_error(self):
        table, s3 = MemTable(), MemS3()
        good = make_schema3_asset(s3, channel="YouTube", content_type="short", publish_at="2026-12-29T19:00:00+05:30", video_raw=b"good-1", asset_id="good-1")
        bad = make_schema3_asset(s3, channel="Instagram", content_type="reel", publish_at="2026-12-29T19:30:00+05:30", video_raw=b"bad-1", asset_id="bad-1")
        # Corrupt bad's S3 video object so Phase 1 fails on asset #2
        s3.objects[(f"{h.NATIVE_PREFIX}{bad['native_payload']['video']['sha256']}.mp4", "v1")] = b"corrupted"
        with self.assertRaises(ValueError):
            h.schedule_approved_assets(table, DAY, NOW, [good, bad], h.digest([good, bad]), s3=s3)
        # Neither asset 1 nor schedule index should have been persisted!
        self.assertNotIn(h._schedule_item_key(good["fingerprint"]), table.rows)
        self.assertNotIn(h.SCHEDULE_INDEX_KEY, table.rows)

        # Repair S3 object and retry -> succeeds cleanly with zero orphan conflict!
        s3.objects[(f"{h.NATIVE_PREFIX}{bad['native_payload']['video']['sha256']}.mp4", "v1")] = b"bad-1"
        out = h.schedule_approved_assets(table, DAY, NOW, [good, bad], h.digest([good, bad]), s3=s3)
        self.assertEqual(out["status"], "SCHEDULED")
        self.assertEqual(out["scheduled_count"], 2)


if __name__ == "__main__":
    unittest.main()
