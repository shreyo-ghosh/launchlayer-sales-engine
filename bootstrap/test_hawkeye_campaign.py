import contextlib
import hashlib
import io
import json
import tempfile
import unittest
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

import hawkeye_campaign as hc

NOW = datetime.fromisoformat("2026-12-28T18:00:00+05:30")
VIDEO_BYTES = b"\x00\x00\x00\x18ftypmp42fake-video-bytes"
VIDEO_BYTES_2 = b"\x00\x00\x00\x18ftypmp42second-video-bytes"
JPEG_COVER = b"\xff\xd8\xff\xe0fake-jpeg-cover-bytes"
PNG_COVER = b"\x89PNG\r\n\x1a\nfake-png-cover-bytes"
DISCLOSURE_S3 = "Visual illustrations generated with AI; narration recorded by LaunchLayer."


def sha256_hex(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def make_review(fp: str, *, thor_score: int = 97, opening_score: int = 4, experiment=None) -> dict:
    rec = {
        "rights_clear": True,
        "technical_review": fp,
        "owner_approval": fp,
        "pepper_review": fp,
        "thor_final_review": fp,
        "thor_score": thor_score,
        "thor_opening_review": {
            "fingerprint": fp,
            "reviewer": "THOR",
            "stage": "FINAL_MEDIA",
            "critical_defects": False,
            "scores": {k: opening_score for k in hc.OPENING_DIMS},
        },
    }
    if experiment is not None:
        rec["thor_experiment_review"] = {
            "fingerprint": fp,
            "experiment_sha256": hc.digest(experiment),
            "reviewer": "THOR",
            "stage": "FINAL_MEDIA",
            "conforms": True,
            "evidence": "Verified opening hook and pacing on final rendered MP4.",
        }
    return rec


def make_media_ref(raw: bytes, *, version_id="ver-1", byte_override=None) -> dict:
    return {
        "sha256": sha256_hex(raw),
        "bytes": byte_override if byte_override is not None else len(raw),
        "version_id": version_id,
    }


def make_valid_package_dir(tmp_dir: Path, *, include_reviews: bool = True) -> tuple[Path, dict]:
    (tmp_dir / "short.mp4").write_bytes(VIDEO_BYTES)
    (tmp_dir / "reel.mp4").write_bytes(VIDEO_BYTES_2)
    (tmp_dir / "thumb.png").write_bytes(PNG_COVER)
    (tmp_dir / "cover.jpg").write_bytes(JPEG_COVER)

    fp_short = sha256_hex(b"preupload-short-fp")
    fp_reel = sha256_hex(b"preupload-reel-fp")

    manifest = {
        "schema": hc.PACKAGE_SCHEMA,
        "package_id": "pkg-ep02-dec2026",
        "native_only": True,
        "publora_fallback": False,
        "timezone": "Asia/Kolkata",
        "accounts": {
            "youtube": {"channel_id": hc.YT_CHANNEL_ID},
            "instagram": {"account_id": hc.IG_ACCOUNT_ID, "handle": hc.IG_HANDLE},
        },
        "assets": [
            {
                "asset_id": "ep02-short-yt",
                "channel": "YouTube",
                "content_type": "short",
                "publish_at_ist": "2026-12-30T19:00:00+05:30",
                "publish_at_utc": "2026-12-30T13:30:00Z",
                "video": {"file": "short.mp4", "sha256": sha256_hex(VIDEO_BYTES), "bytes": len(VIDEO_BYTES)},
                "cover": {"file": "thumb.png", "sha256": sha256_hex(PNG_COVER), "bytes": len(PNG_COVER)},
                "title": "Why DNS Fails Before Everything Else",
                "copy": "Check DNS resolution first during an outage.",
                "tags": ["DNS", "DevOps"],
                "synthetic_disclosure": DISCLOSURE_S3,
                "recovery_window_minutes": 120,
                **({"review": make_review(fp_short)} if include_reviews else {}),
            },
            {
                "asset_id": "ep02-reel-ig",
                "channel": "Instagram",
                "content_type": "reel",
                "publish_at_ist": "2027-01-01T01:30:00+05:30",
                "publish_at_utc": "2026-12-31T20:00:00Z",
                "video": {"file": "reel.mp4", "sha256": sha256_hex(VIDEO_BYTES_2), "bytes": len(VIDEO_BYTES_2)},
                "cover": {"file": "cover.jpg", "sha256": sha256_hex(JPEG_COVER), "bytes": len(JPEG_COVER)},
                "title": "DNS Debugging in 45 Seconds",
                "copy": "Instagram Reel caption on DNS debugging.",
                "tags": [],
                "synthetic_disclosure": DISCLOSURE_S3,
                **({"review": make_review(fp_reel)} if include_reviews else {}),
            },
        ],
    }
    manifest_path = tmp_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest_path, manifest


class TimezoneAndScheduleTests(unittest.TestCase):
    def test_ist_to_utc_conversion_and_date_rollover(self):
        sched = hc.parse_ist_schedule("2027-01-01T01:30:00+05:30", "2026-12-31T20:00:00Z")
        self.assertEqual(sched["timezone"], "Asia/Kolkata")
        self.assertEqual(sched["publish_at_ist"], "2027-01-01T01:30:00+05:30")
        self.assertEqual(sched["publish_at_utc"], "2026-12-31T20:00:00Z")

        sched_computed = hc.parse_ist_schedule("2026-12-30T19:00:00+05:30")
        self.assertEqual(sched_computed["publish_at_utc"], "2026-12-30T13:30:00Z")

    def test_invalid_timezones_and_mismatches_rejected(self):
        with self.assertRaises(ValueError):
            hc.parse_ist_schedule("2026-12-30T19:00:00")  # naive
        with self.assertRaises(ValueError):
            hc.parse_ist_schedule("2026-12-30T13:30:00+00:00")  # UTC instead of +05:30
        with self.assertRaises(ValueError):
            hc.parse_ist_schedule("2026-12-30T19:00:15+05:30")  # non-zero seconds
        with self.assertRaises(ValueError):
            hc.parse_ist_schedule("2026-12-30T19:00:00+05:30", "2026-12-30T14:00:00Z")  # mismatch
        with self.assertRaises(ValueError):
            hc.parse_ist_schedule("2026-12-30T19:00:00+05:30", timezone_name="UTC")


class Schema3CandidateTests(unittest.TestCase):
    def test_independent_ig_and_yt_schedules_different_days(self):
        item = {
            "asset_id": "ep03-clip",
            "package_id": "pkg-ep03",
            "synthetic_disclosure": DISCLOSURE_S3,
            "youtube": {
                "channel_id": hc.YT_CHANNEL_ID,
                "content_type": "short",
                "publish_at_ist": "2026-12-30T19:00:00+05:30",
                "publish_at_utc": "2026-12-30T13:30:00Z",
                "title": "YouTube Short Title",
                "description": "YouTube Short description",
                "tags": ["AWS", "Lambda"],
                "recovery_window_minutes": 90,
            },
            "instagram": {
                "account_id": hc.IG_ACCOUNT_ID,
                "handle": hc.IG_HANDLE,
                "content_type": "reel",
                "publish_at_ist": "2027-01-02T20:30:00+05:30",
                "publish_at_utc": "2027-01-02T15:00:00Z",
                "title": "Instagram Reel Title",
                "caption": "Instagram Reel caption on a different day",
                "tags": [],
            },
        }
        media_refs = {
            "YouTube": {
                "video": make_media_ref(VIDEO_BYTES, version_id="yt-v1"),
                "cover": make_media_ref(PNG_COVER, version_id="yt-c1"),
            },
            "Instagram": {
                "video": make_media_ref(VIDEO_BYTES_2, version_id="ig-v1"),
                "cover": make_media_ref(JPEG_COVER, version_id="ig-c1"),
            },
        }
        assets = hc.build_schema3_candidate(item, media_refs)
        self.assertEqual(len(assets), 2)
        by_ch = {a["channel"]: a for a in assets}
        self.assertEqual(by_ch["YouTube"]["native_payload"]["schema"], 3)
        self.assertEqual(by_ch["YouTube"]["native_payload"]["content_type"], "short")
        self.assertEqual(by_ch["YouTube"]["native_payload"]["timezone"], "Asia/Kolkata")
        self.assertEqual(by_ch["YouTube"]["native_payload"]["publish_at"], "2026-12-30T19:00:00+05:30")
        self.assertEqual(by_ch["YouTube"]["native_payload"]["recovery_window_minutes"], 90)
        self.assertEqual(by_ch["Instagram"]["native_payload"]["content_type"], "reel")
        self.assertEqual(by_ch["Instagram"]["native_payload"]["publish_at"], "2027-01-02T20:30:00+05:30")
        self.assertNotEqual(by_ch["YouTube"]["fingerprint"], by_ch["Instagram"]["fingerprint"])
        for a in assets:
            expected_fp = hc.digest({
                "channel": a["channel"],
                "kind": "video",
                "native_payload": a["native_payload"],
            })
            self.assertEqual(a["fingerprint"], expected_fp)

    def test_long_form_48mb_short_and_reel_size_caps(self):
        long_item = {
            "asset_id": "ep04-long",
            "package_id": "pkg-ep04",
            "channel": "YouTube",
            "content_type": "long_form",
            "publish_at_ist": "2026-12-30T18:00:00+05:30",
            "publish_at_utc": "2026-12-30T12:30:00Z",
            "title": "Deep Dive: Autonomous Cloud Delivery",
            "copy": "Complete long-form architecture walkthrough.",
            "tags": ["Architecture", "AWS", "DevOps"],
            "synthetic_disclosure": DISCLOSURE_S3,
            "youtube": {"channel_id": hc.YT_CHANNEL_ID},
        }
        # 48 MB (> 12 MB legacy cap, well under 512 MB long_form cap)
        long_refs = {
            "video": make_media_ref(VIDEO_BYTES, byte_override=48 * 1024 * 1024, version_id="lf-v1"),
            "cover": make_media_ref(PNG_COVER, byte_override=1_500_000, version_id="lf-c1"),
        }
        built = hc.build_schema3_candidate(long_item, long_refs)
        self.assertEqual(len(built), 1)
        self.assertEqual(built[0]["native_payload"]["video"]["bytes"], 48 * 1024 * 1024)
        self.assertEqual(built[0]["native_payload"]["content_type"], "long_form")

        # Approve schema 3 long_form candidate cleanly
        candidate = {"schema": 3, "assets": built, "status": "PENDING_INDEPENDENT_REVIEWS"}
        reviews = {"schema": 3, "reviews": {built[0]["fingerprint"]: make_review(built[0]["fingerprint"])}}
        approved_assets = hc.approved(candidate, reviews)
        self.assertEqual(len(approved_assets), 1)
        self.assertEqual(approved_assets[0]["native_payload"]["content_type"], "long_form")

        # Short & Reel accept up to 100 MB, reject > 100 MB
        short_item = dict(long_item, asset_id="ep04-short", content_type="short")
        short_ok = hc.build_schema3_candidate(
            short_item,
            {
                "video": make_media_ref(VIDEO_BYTES, byte_override=64 * 1024 * 1024, version_id="sh-v1"),
                "cover": make_media_ref(JPEG_COVER, version_id="sh-c1"),
            },
        )
        self.assertEqual(short_ok[0]["native_payload"]["video"]["bytes"], 64 * 1024 * 1024)

        with self.assertRaises(ValueError):
            hc.build_schema3_candidate(
                short_item,
                {
                    "video": make_media_ref(VIDEO_BYTES, byte_override=100_000_001, version_id="sh-v2"),
                    "cover": make_media_ref(JPEG_COVER, version_id="sh-c1"),
                },
            )

        reel_item = {
            "asset_id": "ep04-reel",
            "channel": "Instagram",
            "content_type": "reel",
            "publish_at_ist": "2026-12-31T19:30:00+05:30",
            "title": "Reel Title",
            "copy": "Reel caption",
            "tags": [],
            "synthetic_disclosure": DISCLOSURE_S3,
            "instagram": {"account_id": hc.IG_ACCOUNT_ID, "handle": hc.IG_HANDLE},
        }
        reel_ok = hc.build_schema3_candidate(
            reel_item,
            {
                "video": make_media_ref(VIDEO_BYTES_2, byte_override=80 * 1024 * 1024, version_id="rl-v1"),
                "cover": make_media_ref(JPEG_COVER, version_id="rl-c1"),
            },
        )
        self.assertEqual(reel_ok[0]["native_payload"]["content_type"], "reel")

        # Reject > 512 MB long_form and > 2 MB cover and invalid channel/content_type pairs
        with self.assertRaises(ValueError):
            hc.build_schema3_candidate(
                long_item,
                {
                    "video": make_media_ref(VIDEO_BYTES, byte_override=512_000_001, version_id="lf-v2"),
                    "cover": make_media_ref(PNG_COVER, version_id="lf-c1"),
                },
            )
        with self.assertRaises(ValueError):
            hc.build_schema3_candidate(
                long_item,
                {
                    "video": make_media_ref(VIDEO_BYTES, version_id="lf-v1"),
                    "cover": make_media_ref(PNG_COVER, byte_override=2_000_001, version_id="lf-c2"),
                },
            )
        with self.assertRaises(ValueError):
            hc.build_schema3_candidate(dict(reel_item, content_type="long_form"), long_refs)
        with self.assertRaises(ValueError):
            hc.build_schema3_candidate(dict(long_item, content_type="reel"), long_refs)

    def test_tampered_fingerprint_and_experiment_review_in_approved(self):
        exp = {
            "brief_sha256": sha256_hex(b"exp-brief"),
            "topic": "Cloud Scheduling",
            "variable": "Opening hook",
            "baseline_video_id": "abc12345678",
        }
        item = {
            "asset_id": "ep05-short",
            "channel": "YouTube",
            "content_type": "short",
            "publish_at_ist": "2026-12-30T19:00:00+05:30",
            "title": "Original Title",
            "copy": "Original Copy",
            "tags": ["DevOps"],
            "synthetic_disclosure": DISCLOSURE_S3,
            "experiment": exp,
        }
        refs = {
            "video": make_media_ref(VIDEO_BYTES, version_id="v1"),
            "cover": make_media_ref(JPEG_COVER, version_id="c1"),
        }
        assets = hc.build_schema3_candidate(item, refs)
        fp = assets[0]["fingerprint"]

        # Valid approval with experiment review succeeds
        out = hc.approved(
            {"schema": 3, "assets": assets},
            {"schema": 3, "reviews": {fp: make_review(fp, experiment=exp)}},
        )
        self.assertEqual(out[0]["thor_experiment_review"]["conforms"], True)

        # Missing experiment review fails
        with self.assertRaises(ValueError):
            hc.approved(
                {"schema": 3, "assets": assets},
                {"schema": 3, "reviews": {fp: make_review(fp)}},
            )

        # Tampered title after preparation fails
        tampered = json.loads(json.dumps(assets))
        tampered[0]["native_payload"]["title"] = "Tampered Title"
        with self.assertRaises(ValueError):
            hc.approved(
                {"schema": 3, "assets": tampered},
                {"schema": 3, "reviews": {fp: make_review(fp, experiment=exp)}},
            )


class PackageManifestReadinessTests(unittest.TestCase):
    def test_valid_package_manifest_passes_readiness_with_s3_long_form_and_local_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest_path, manifest = make_valid_package_dir(root, include_reviews=True)
            loaded = hc.load_package_manifest(manifest_path)
            report = hc.validate_package_readiness(loaded, media_root=root, now=NOW)
            self.assertTrue(report["ready"], report)
            self.assertEqual(report["status"], "READY")
            self.assertFalse(report["publication_authorized"])
            self.assertEqual(report["summary"]["total_assets"], 2)
            self.assertEqual(report["summary"]["ready_assets"], 2)
            self.assertEqual(report["assets"][0]["media"]["cover"]["format"], "png")
            self.assertEqual(report["assets"][1]["media"]["cover"]["format"], "jpeg")
            self.assertEqual(report["assets"][0]["publish_at_utc"], "2026-12-30T13:30:00Z")
            self.assertEqual(report["assets"][1]["publish_at_utc"], "2026-12-31T20:00:00Z")

        # Also validate a 48 MB long_form S3-referenced manifest (no local files needed when media_root=None)
        lf_refs = {
            "video": make_media_ref(VIDEO_BYTES, byte_override=48 * 1024 * 1024, version_id="lf-v1"),
            "cover": make_media_ref(PNG_COVER, version_id="lf-c1"),
        }
        lf_item = {
            "asset_id": "ep06-long",
            "package_id": "pkg-lf-48mb",
            "channel": "YouTube",
            "content_type": "long_form",
            "publish_at_ist": "2026-12-30T19:00:00+05:30",
            "publish_at_utc": "2026-12-30T13:30:00Z",
            "title": "48 MB Long Form Episode",
            "copy": "Full technical deep dive.",
            "tags": ["Cloud", "Engineering"],
            "synthetic_disclosure": DISCLOSURE_S3,
        }
        built = hc.build_schema3_candidate(lf_item, lf_refs)[0]
        s3_manifest = {
            "schema": hc.PACKAGE_SCHEMA,
            "package_id": "pkg-lf-48mb",
            "native_only": True,
            "publora_fallback": False,
            "timezone": "Asia/Kolkata",
            "account_bindings": {
                "youtube_channel_id": hc.YT_CHANNEL_ID,
                "instagram_account_id": hc.IG_ACCOUNT_ID,
                "instagram_handle": hc.IG_HANDLE,
            },
            "assets": [{**built, "review": make_review(built["fingerprint"])}],
        }
        s3_report = hc.validate_package_readiness(s3_manifest, media_root=None, now=NOW)
        self.assertTrue(s3_report["ready"], s3_report)
        self.assertEqual(s3_report["assets"][0]["media"]["video"]["bytes"], 48 * 1024 * 1024)

    def test_missing_thumbnail_missing_approval_and_tampered_fingerprint_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, manifest = make_valid_package_dir(root, include_reviews=False)
            # Remove cover file for first asset and delete cover spec on second
            (root / "thumb.png").unlink()
            del manifest["assets"][1]["cover"]
            report = hc.validate_package_readiness(manifest, media_root=root, now=NOW)
            self.assertFalse(report["ready"])
            self.assertEqual(report["status"], "NOT_READY")
            self.assertFalse(report["publication_authorized"])
            # First asset must report missing cover AND missing approvals (never invented)
            a0 = report["assets"][0]
            self.assertFalse(a0["ready"])
            self.assertIn("cover", a0["missing"])
            self.assertIn("pepper_review", a0["missing"])
            self.assertIn("owner_approval", a0["missing"])
            self.assertIn("thor_final_review", a0["missing"])
            self.assertIn("technical_review", a0["missing"])
            self.assertFalse(a0["reviews_ok"])
            # Second asset missing cover spec entirely
            a1 = report["assets"][1]
            self.assertIn("cover", a1["missing"])

        # Corrupt cover magic bytes rejected
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, manifest = make_valid_package_dir(root, include_reviews=True)
            (root / "thumb.png").write_bytes(b"NOT_A_PNG_IMAGE")
            manifest["assets"][0]["cover"]["bytes"] = len(b"NOT_A_PNG_IMAGE")
            manifest["assets"][0]["cover"]["sha256"] = sha256_hex(b"NOT_A_PNG_IMAGE")
            report = hc.validate_package_readiness(manifest, media_root=root, now=NOW)
            self.assertFalse(report["ready"])
            self.assertTrue(any("JPEG" in e or "PNG" in e for e in report["assets"][0]["errors"]))

        # Tampered fingerprint on S3-backed asset rejected
        lf_refs = {
            "video": make_media_ref(VIDEO_BYTES, version_id="v1"),
            "cover": make_media_ref(JPEG_COVER, version_id="c1"),
        }
        item = {
            "asset_id": "ep07-short",
            "package_id": "pkg-tamper",
            "channel": "YouTube",
            "content_type": "short",
            "publish_at_ist": "2026-12-30T19:00:00+05:30",
            "title": "Original",
            "copy": "Original description",
            "tags": ["AWS"],
            "synthetic_disclosure": DISCLOSURE_S3,
        }
        built = hc.build_schema3_candidate(item, lf_refs)[0]
        tampered = json.loads(json.dumps(built))
        tampered["native_payload"]["copy"] = "Silently edited copy"
        bad_manifest = {
            "schema": hc.PACKAGE_SCHEMA,
            "package_id": "pkg-tamper",
            "native_only": True,
            "publora_fallback": False,
            "timezone": "Asia/Kolkata",
            "accounts": {"youtube": {"channel_id": hc.YT_CHANNEL_ID}},
            "assets": [{**tampered, "review": make_review(built["fingerprint"])}],
        }
        t_report = hc.validate_package_readiness(bad_manifest, media_root=None, now=NOW)
        self.assertFalse(t_report["ready"])
        self.assertTrue(any("fingerprint mismatch" in e for e in t_report["assets"][0]["errors"]))

    def test_wrong_account_publora_fallback_and_elapsed_slot_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, manifest = make_valid_package_dir(root, include_reviews=True)
            manifest["publora_fallback"] = True
            manifest["accounts"]["youtube"]["channel_id"] = "UCWRONGCHANNEL"
            manifest["accounts"]["instagram"]["handle"] = "wrong.handle"
            manifest["assets"][0]["publish_at_ist"] = "2026-12-28T17:00:00+05:30"
            manifest["assets"][0]["publish_at_utc"] = "2026-12-28T11:30:00Z"
            report = hc.validate_package_readiness(manifest, media_root=root, now=NOW)
            self.assertFalse(report["ready"])
            self.assertTrue(any("publora_fallback" in e for e in report["package_errors"]))
            self.assertTrue(any(hc.YT_CHANNEL_ID in e for e in report["package_errors"]))
            self.assertTrue(any(hc.IG_HANDLE in e for e in report["package_errors"]))
            self.assertTrue(any("elapsed" in e for e in report["assets"][0]["errors"]))


class S3PackageUploadTests(unittest.TestCase):
    def test_upload_package_to_s3_enforces_sse_owner_and_versions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, manifest = make_valid_package_dir(root, include_reviews=False)
            media_files = {
                "short.mp4": VIDEO_BYTES,
                "reel.mp4": VIDEO_BYTES_2,
                "thumb.png": PNG_COVER,
                "cover.jpg": JPEG_COVER,
            }
            s3 = Mock()
            calls = []

            def fake_put(**kw):
                calls.append(kw)
                return {"VersionId": f"ver-{len(calls)}"}

            s3.put_object.side_effect = fake_put
            out = hc.upload_package_to_s3(manifest, media_files, s3)

            self.assertEqual(out["manifest_key"], "hawkeye-campaign/packages/pkg-ep02-dec2026/manifest.json")
            self.assertEqual(out["manifest_version_id"], "ver-5")
            self.assertEqual(len(out["manifest_sha256"]), 64)
            self.assertEqual(len(out["assets"]), 2)
            self.assertFalse(out["publication_authorized"])
            # 4 media objects + 1 manifest.json = 5 put_object calls
            self.assertEqual(len(calls), 5)
            for c in calls:
                self.assertEqual(c["Bucket"], hc.BUCKET)
                self.assertEqual(c["ExpectedBucketOwner"], hc.ACCOUNT)
                self.assertEqual(c["ServerSideEncryption"], "AES256")
            content_types = {c["Key"]: c["ContentType"] for c in calls}
            self.assertEqual(content_types[f"hawkeye-campaign/{sha256_hex(VIDEO_BYTES)}.mp4"], "video/mp4")
            self.assertEqual(content_types[f"hawkeye-campaign/{sha256_hex(PNG_COVER)}.png"], "image/png")
            self.assertEqual(content_types[f"hawkeye-campaign/{sha256_hex(JPEG_COVER)}.jpg"], "image/jpeg")
            self.assertEqual(content_types[out["manifest_key"]], "application/json")

            # Verify uploaded manifest JSON bytes match returned sha256, account_bindings, and fingerprints
            manifest_body = calls[-1]["Body"]
            self.assertEqual(sha256_hex(manifest_body), out["manifest_sha256"])
            uploaded_manifest = json.loads(manifest_body.decode("utf-8"))
            self.assertEqual(uploaded_manifest["schema"], hc.PACKAGE_SCHEMA)
            self.assertEqual(
                uploaded_manifest["account_bindings"],
                {
                    "youtube_channel_id": hc.YT_CHANNEL_ID,
                    "instagram_account_id": hc.IG_ACCOUNT_ID,
                    "instagram_handle": hc.IG_HANDLE,
                },
            )
            self.assertFalse(uploaded_manifest["publication_authorized"])
            self.assertEqual(uploaded_manifest["assets"], out["assets"])
            for a in uploaded_manifest["assets"]:
                self.assertEqual(set(a["native_payload"]["video"]), {"sha256", "bytes", "version_id"})
                self.assertEqual(set(a["native_payload"]["cover"]), {"sha256", "bytes", "version_id"})

    def test_upload_fails_closed_on_missing_version_id_or_missing_cover(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, manifest = make_valid_package_dir(root, include_reviews=False)
            s3 = Mock()
            s3.put_object.return_value = {"VersionId": "null"}
            with self.assertRaises(ValueError):
                hc.upload_package_to_s3(manifest, root, s3)

            # Missing cover file aborts BEFORE any S3 put_object call
            s3_clean = Mock()
            (root / "thumb.png").unlink()
            with self.assertRaises(FileNotFoundError):
                hc.upload_package_to_s3(manifest, root, s3_clean)
            s3_clean.put_object.assert_not_called()


class BackwardCompatibilityAndCLITests(unittest.TestCase):
    def test_legacy_load_pack_prepare_approved_and_register(self):
        with tempfile.TemporaryDirectory() as tmp:
            zpath = Path(tmp) / "ep01_pack.zip"
            manifest = {
                "schema": "launchlayer-campaign-handoff-v1",
                "native_only": True,
                "publora_fallback": False,
                "items": [
                    {
                        "publish_at_ist": "2026-12-30T19:30:00+05:30",
                        "publish_at_utc": "2026-12-30T14:00:00+00:00",
                        "video": {"file": "ep01.mp4", "sha256": sha256_hex(VIDEO_BYTES), "bytes": len(VIDEO_BYTES)},
                        "cover": {"file": "ep01.jpg", "sha256": sha256_hex(JPEG_COVER), "bytes": len(JPEG_COVER)},
                        "youtube": {
                            "channel_id": hc.YT_CHANNEL_ID,
                            "title": "Legacy EP01 Title",
                            "description": "Legacy YT description",
                            "tags": ["DevOps"],
                        },
                        "instagram": {
                            "account_id": hc.IG_ACCOUNT_ID,
                            "handle": hc.IG_HANDLE,
                            "caption": "Legacy IG caption",
                        },
                    }
                ],
            }
            with zipfile.ZipFile(zpath, "w") as z:
                z.writestr(hc.MANIFEST, json.dumps(manifest))
                z.writestr("ep01.mp4", VIDEO_BYTES)
                z.writestr("ep01.jpg", JPEG_COVER)

            pack = hc.load_pack(zpath)
            self.assertEqual(len(pack), 1)

            s3 = Mock()
            s3.put_object.return_value = {"VersionId": "legacy-v1"}
            cand = hc.prepare(pack, s3)
            self.assertEqual(cand["schema"], 1)
            self.assertEqual(len(cand["assets"]), 2)

            reviews = {
                "schema": 1,
                "reviews": {a["fingerprint"]: make_review(a["fingerprint"]) for a in cand["assets"]},
            }
            approved_assets = hc.approved(cand, reviews)
            self.assertEqual(len(approved_assets), 2)

            opener = Mock()
            opener.open.return_value = io.BytesIO(
                json.dumps({"status": "REGISTERED", "count": 2, "publication_authorized": False}).encode()
            )
            reg = hc.register_reviewed_native(approved_assets, "owner-session-token", opener=opener)
            self.assertEqual(reg["status"], "REGISTERED")

    def test_cli_validate_manifest_offline_and_ingest_s3_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest_path, _ = make_valid_package_dir(root, include_reviews=True)
            buf = io.StringIO()
            with patch.object(hc, "aws", side_effect=AssertionError("aws must not be called offline")):
                with contextlib.redirect_stdout(buf):
                    hc.main(["--validate-manifest", str(manifest_path)])
            report = json.loads(buf.getvalue())
            self.assertTrue(report["ready"])
            self.assertFalse(report["publication_authorized"])

            # Invalid manifest exits non-zero while still emitting structured JSON
            (root / "thumb.png").unlink()
            buf2 = io.StringIO()
            with patch.object(hc, "aws", side_effect=AssertionError("aws must not be called offline")):
                with contextlib.redirect_stdout(buf2):
                    with self.assertRaises(SystemExit) as cm:
                        hc.main(["--validate-manifest", str(manifest_path)])
            self.assertEqual(cm.exception.code, 1)
            bad_report = json.loads(buf2.getvalue())
            self.assertFalse(bad_report["ready"])

        # Test --ingest-s3-manifest + --manifest-version
        mock_session = Mock()
        mock_lambda = Mock()
        mock_lambda.invoke.return_value = {
            "Payload": io.BytesIO(json.dumps({"status": "SCHEDULED", "scheduled_count": 2, "publication_authorized": False}).encode())
        }
        mock_session.client.return_value = mock_lambda
        buf3 = io.StringIO()
        with patch.object(hc, "aws", return_value=mock_session), patch.object(hc, "preflight") as mock_pf:
            with contextlib.redirect_stdout(buf3):
                hc.main([
                    "--ingest-s3-manifest",
                    "hawkeye-campaign/packages/pkg-ep02-dec2026/manifest.json",
                    "--manifest-version",
                    "ver-5",
                ])
        mock_pf.assert_called_once_with(mock_session, require_autonomy=False)
        sent = json.loads(mock_lambda.invoke.call_args.kwargs["Payload"].decode("utf-8"))
        self.assertEqual(sent["action"], "hawkeye_ingest_s3_package")
        self.assertEqual(sent["manifest_key"], "hawkeye-campaign/packages/pkg-ep02-dec2026/manifest.json")
        self.assertEqual(sent["manifest_version_id"], "ver-5")
        self.assertEqual(json.loads(buf3.getvalue())["status"], "SCHEDULED")


if __name__ == "__main__":
    unittest.main()
