"""Owner-side native campaign staging. Default is offline validation; no publication or IAM writes."""
import argparse
import hashlib
import json
import os
import re
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
import zipfile

ACCOUNT = "197517025619"
REGION = "ap-south-1"
BUCKET = "launchlayer-sales-dev-" + ACCOUNT + "-" + REGION
PREFIX = "hawkeye-campaign/"
MANIFEST = "Hawkeye_EP01_Campaign_Manifest.json"
FUNCTION = "launchlayer-hawkeye"
TIMEZONE_NAME = "Asia/Kolkata"
try:
    from zoneinfo import ZoneInfo

    IST = ZoneInfo(TIMEZONE_NAME)
except Exception:
    IST = timezone(timedelta(hours=5, minutes=30))
IST_OFFSET = timedelta(hours=5, minutes=30)
DISCLOSURE = "Visual illustrations generated with AI; narration recorded by LaunchLayer."

PACKAGE_SCHEMA = "launchlayer-hawkeye-package-v1"
YT_CHANNEL_ID = "UCOafZATka7QRig0GFKX9n6w"
IG_ACCOUNT_ID = "17841476097716229"
IG_HANDLE = "launchlayer.tech"

LONG_FORM_MAX_BYTES = 512_000_000
SHORT_MAX_BYTES = 100_000_000
REEL_MAX_BYTES = 100_000_000
COVER_MAX_BYTES = 2_000_000

CONTENT_TYPE_SPECS = {
    "long_form": {"channel": "YouTube", "max_bytes": LONG_FORM_MAX_BYTES, "copy_max_len": 5000},
    "short": {"channel": "YouTube", "max_bytes": SHORT_MAX_BYTES, "copy_max_len": 5000},
    "reel": {"channel": "Instagram", "max_bytes": REEL_MAX_BYTES, "copy_max_len": 2200},
}
OPENING_DIMS = ("specificity", "curiosity", "visible_proof", "truthfulness", "audience_fit")
REVIEW_FP_FIELDS = ("technical_review", "owner_approval", "pepper_review", "thor_final_review")
SLUG_RE = re.compile(r"[A-Za-z0-9._-]{1,80}")
EXPERIMENT_TOPIC_RE = re.compile(r"[A-Za-z0-9 /_-]{1,60}")
EXPERIMENT_VIDEO_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,100}")
EXPERIMENT_VARIABLES = ("Opening hook", "Pacing", "Format", "CTA")
SCHEMA3_REQUIRED_KEYS = frozenset({
    "schema",
    "content_type",
    "timezone",
    "publish_at",
    "video",
    "cover",
    "title",
    "copy",
    "tags",
    "synthetic_disclosure",
})
SCHEMA3_OPTIONAL_KEYS = frozenset({"asset_id", "package_id", "recovery_window_minutes", "experiment"})


def digest(obj):
    return hashlib.sha256(
        json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()


def _valid_sha256(value):
    return isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def _hash_file_chunks(path, chunk_size=1024 * 1024):
    h = hashlib.sha256()
    size = 0
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            h.update(chunk)
            size += len(chunk)
    return h.hexdigest(), size


def _parse_iso(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("missing ISO-8601 timestamp")
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    if dt.utcoffset() is None:
        raise ValueError("timestamp must include timezone offset")
    return dt


def parse_ist_schedule(publish_at_ist, publish_at_utc=None, *, timezone_name=TIMEZONE_NAME):
    """Parse and verify an Asia/Kolkata schedule timestamp and its UTC equivalent."""
    if timezone_name != TIMEZONE_NAME:
        raise ValueError("timezone must be Asia/Kolkata")
    at_ist = _parse_iso(publish_at_ist)
    if at_ist.utcoffset() != IST_OFFSET:
        raise ValueError("publish_at_ist must use +05:30 (Asia/Kolkata) offset")
    if at_ist.second or at_ist.microsecond:
        raise ValueError("publish_at_ist must not contain seconds or microseconds")
    canonical_ist = at_ist.astimezone(IST)
    canonical_utc = at_ist.astimezone(timezone.utc)
    if publish_at_utc is not None:
        at_utc = _parse_iso(publish_at_utc)
        if at_utc.utcoffset() != timedelta(0):
            raise ValueError("publish_at_utc must use UTC (+00:00 or Z) offset")
        if at_utc.second or at_utc.microsecond:
            raise ValueError("publish_at_utc must not contain seconds or microseconds")
        if at_utc != canonical_ist:
            raise ValueError("publish_at_ist and publish_at_utc do not represent the same instant")
    return {
        "timezone": TIMEZONE_NAME,
        "publish_at_ist": canonical_ist.isoformat(),
        "publish_at_utc": canonical_utc.isoformat().replace("+00:00", "Z"),
        "dt_ist": canonical_ist,
        "dt_utc": canonical_utc,
    }


def _detect_cover_format(raw, filename=None):
    ext = Path(filename).suffix.lower() if filename else ""
    if raw.startswith(b"\xff\xd8"):
        if ext and ext not in (".jpg", ".jpeg"):
            raise ValueError("JPEG cover bytes do not match file extension")
        return "jpeg", ".jpg", "image/jpeg"
    if raw.startswith(b"\x89PNG"):
        if ext and ext != ".png":
            raise ValueError("PNG cover bytes do not match file extension")
        return "png", ".png", "image/png"
    raise ValueError("cover must be valid JPEG (\\xff\\xd8) or PNG (\\x89PNG)")


def _validate_experiment(experiment):
    if (
        not isinstance(experiment, dict)
        or set(experiment) != {"brief_sha256", "topic", "variable", "baseline_video_id"}
        or not _valid_sha256(experiment["brief_sha256"])
        or not isinstance(experiment["topic"], str)
        or not EXPERIMENT_TOPIC_RE.fullmatch(experiment["topic"])
        or experiment["variable"] not in EXPERIMENT_VARIABLES
        or (
            experiment["baseline_video_id"] is not None
            and (
                not isinstance(experiment["baseline_video_id"], str)
                or not EXPERIMENT_VIDEO_ID_RE.fullmatch(experiment["baseline_video_id"])
            )
        )
    ):
        raise ValueError("invalid experiment contract")


def _validate_media_ref(ref, *, max_bytes, kind):
    if not isinstance(ref, dict):
        raise ValueError(f"invalid {kind} media reference")
    if set(ref) != {"sha256", "bytes", "version_id"}:
        raise ValueError(f"invalid {kind} media reference keys")
    if not _valid_sha256(ref["sha256"]):
        raise ValueError(f"invalid {kind} sha256")
    if type(ref["bytes"]) is not int or not 1 <= ref["bytes"] <= max_bytes:
        raise ValueError(f"{kind} size exceeds cap ({max_bytes} bytes)")
    ver = ref["version_id"]
    if not isinstance(ver, str) or not 1 <= len(ver) <= 1024 or ver == "null":
        raise ValueError(f"versioned private {kind} object required")
    return {"sha256": ref["sha256"], "bytes": ref["bytes"], "version_id": ver}


def _validate_schema3_native_payload(channel, payload):
    if channel not in ("YouTube", "Instagram"):
        raise ValueError("schema 3 channel must be YouTube or Instagram")
    if not isinstance(payload, dict) or payload.get("schema") != 3:
        raise ValueError("invalid schema 3 native_payload")
    keys = set(payload)
    if not SCHEMA3_REQUIRED_KEYS.issubset(keys) or not keys.issubset(SCHEMA3_REQUIRED_KEYS | SCHEMA3_OPTIONAL_KEYS):
        raise ValueError("invalid schema 3 native_payload keys")
    content_type = payload["content_type"]
    spec = CONTENT_TYPE_SPECS.get(content_type)
    if not spec or spec["channel"] != channel:
        raise ValueError(f"content_type {content_type!r} is not valid for channel {channel!r}")
    if payload["timezone"] != TIMEZONE_NAME:
        raise ValueError("schema 3 timezone must be Asia/Kolkata")
    parse_ist_schedule(payload["publish_at"], timezone_name=payload["timezone"])
    _validate_media_ref(payload["video"], max_bytes=spec["max_bytes"], kind="video")
    _validate_media_ref(payload["cover"], max_bytes=COVER_MAX_BYTES, kind="cover")
    title = payload["title"]
    if not isinstance(title, str) or not 1 <= len(title.strip()) <= 100 or len(title) > 100:
        raise ValueError("invalid schema 3 title")
    copy_text = payload["copy"]
    if not isinstance(copy_text, str) or not 1 <= len(copy_text.strip()) <= spec["copy_max_len"] or len(copy_text) > spec["copy_max_len"]:
        raise ValueError("invalid schema 3 copy")
    tags = payload["tags"]
    if (
        not isinstance(tags, list)
        or len(tags) > 30
        or any(not isinstance(t, str) or not 1 <= len(t.strip()) <= 50 for t in tags)
        or len(",".join(tags)) > 500
    ):
        raise ValueError("invalid schema 3 tags")
    disclosure = payload["synthetic_disclosure"]
    if not isinstance(disclosure, str) or not 10 <= len(disclosure.strip()) <= 200 or len(disclosure) > 200:
        raise ValueError("synthetic_disclosure must be 10..200 characters")
    if "asset_id" in payload:
        if not isinstance(payload["asset_id"], str) or not SLUG_RE.fullmatch(payload["asset_id"]):
            raise ValueError("invalid asset_id")
    if "package_id" in payload:
        if not isinstance(payload["package_id"], str) or not SLUG_RE.fullmatch(payload["package_id"]):
            raise ValueError("invalid package_id")
    if "recovery_window_minutes" in payload:
        rw = payload["recovery_window_minutes"]
        if type(rw) is not int or not 30 <= rw <= 1440:
            raise ValueError("recovery_window_minutes must be int in 30..1440")
    if "experiment" in payload:
        _validate_experiment(payload["experiment"])


def _check_account_binding(channel, binding):
    if not isinstance(binding, dict):
        return False, f"missing {channel} account binding"
    if channel == "YouTube":
        if binding.get("channel_id") != YT_CHANNEL_ID:
            return False, f"YouTube channel_id must be {YT_CHANNEL_ID}"
        return True, None
    if channel == "Instagram":
        if binding.get("account_id") != IG_ACCOUNT_ID or binding.get("handle") != IG_HANDLE:
            return False, f"Instagram account must be {IG_ACCOUNT_ID} ({IG_HANDLE})"
        return True, None
    return False, f"unsupported channel {channel!r}"


def _extract_item_targets(item, default_accounts=None, default_package_id=None):
    """Expand a package item into one or more per-platform target dicts."""
    if not isinstance(item, dict):
        return [{"_error": "asset entry must be a JSON object"}]
    default_accounts = default_accounts if isinstance(default_accounts, dict) else {}
    pkg_id = item.get("package_id", default_package_id)

    def _merge_account(ch_name, platform_cfg):
        key = "youtube" if ch_name == "YouTube" else "instagram"
        if isinstance(platform_cfg, dict):
            if ch_name == "YouTube" and "channel_id" in platform_cfg:
                return {"channel_id": platform_cfg.get("channel_id")}
            if ch_name == "Instagram" and ("account_id" in platform_cfg or "handle" in platform_cfg):
                return {"account_id": platform_cfg.get("account_id"), "handle": platform_cfg.get("handle")}
        if isinstance(item.get(key), dict):
            sub = item[key]
            if ch_name == "YouTube" and "channel_id" in sub:
                return {"channel_id": sub.get("channel_id")}
            if ch_name == "Instagram" and ("account_id" in sub or "handle" in sub):
                return {"account_id": sub.get("account_id"), "handle": sub.get("handle")}
        return default_accounts.get(key)

    if "channel" in item:
        ch = item["channel"]
        np = item.get("native_payload") if isinstance(item.get("native_payload"), dict) else None
        target = dict(np) if np is not None else {}
        target.update(item)
        copy_val = target.get("copy")
        if copy_val is None:
            copy_val = target.get("description") if ch == "YouTube" else target.get("caption")
        target["channel"] = ch
        target["copy"] = copy_val
        if pkg_id is not None and "package_id" not in target:
            target["package_id"] = pkg_id
        target["_account"] = _merge_account(ch, item)
        return [target]

    platforms_map = item.get("platforms") if isinstance(item.get("platforms"), dict) else None
    targets = []
    for ch_name, lower_key in (("YouTube", "youtube"), ("Instagram", "instagram")):
        cfg = None
        if platforms_map is not None:
            cfg = platforms_map.get(ch_name) if ch_name in platforms_map else platforms_map.get(lower_key)
        elif lower_key in item:
            cfg = item[lower_key]
        if cfg is None:
            continue
        if not isinstance(cfg, dict):
            targets.append({"asset_id": item.get("asset_id"), "channel": ch_name, "_error": f"{ch_name} config must be an object"})
            continue
        copy_val = cfg.get("copy")
        if copy_val is None:
            copy_val = cfg.get("description") if ch_name == "YouTube" else cfg.get("caption")
        if copy_val is None:
            copy_val = item.get("copy")
        tags_val = cfg.get("tags")
        if tags_val is None:
            tags_val = item.get("tags", [] if ch_name == "Instagram" else None)
        merged = {
            "asset_id": cfg.get("asset_id") or (f"{item['asset_id']}-{lower_key}" if item.get("asset_id") else None),
            "package_id": cfg.get("package_id", pkg_id),
            "channel": ch_name,
            "content_type": cfg.get("content_type", item.get("content_type")),
            "timezone": cfg.get("timezone", item.get("timezone", TIMEZONE_NAME)),
            "publish_at_ist": cfg.get("publish_at_ist", cfg.get("publish_at")),
            "publish_at_utc": cfg.get("publish_at_utc"),
            "video": cfg.get("video", item.get("video")),
            "cover": cfg.get("cover", item.get("cover")),
            "title": cfg.get("title", item.get("title")),
            "copy": copy_val,
            "tags": tags_val,
            "synthetic_disclosure": cfg.get("synthetic_disclosure", item.get("synthetic_disclosure")),
            "_account": _merge_account(ch_name, cfg),
        }
        if "recovery_window_minutes" in cfg or "recovery_window_minutes" in item:
            merged["recovery_window_minutes"] = cfg.get("recovery_window_minutes", item.get("recovery_window_minutes"))
        exp = cfg.get("experiment")
        if exp is None and isinstance(item.get("experiments"), dict):
            exp = item["experiments"].get(ch_name)
        if exp is None:
            exp = item.get("experiment")
        if exp is not None:
            merged["experiment"] = exp
        if "fingerprint" in cfg:
            merged["fingerprint"] = cfg["fingerprint"]
        if "review" in cfg:
            merged["review"] = cfg["review"]
        elif isinstance(item.get("reviews"), dict) and ch_name in item["reviews"]:
            merged["review"] = item["reviews"][ch_name]
        elif "review" in item:
            merged["review"] = item["review"]
        targets.append(merged)
    if not targets:
        return [{"asset_id": item.get("asset_id"), "_error": "asset must specify channel or youtube/instagram platform config"}]
    return targets


def _resolve_media_path(file_ref, media_root):
    if not isinstance(file_ref, str) or not file_ref.strip():
        raise ValueError("media file path missing")
    p = Path(file_ref)
    if ".." in p.parts:
        raise ValueError(f"unsafe relative media path: {file_ref}")
    if media_root is not None:
        root = Path(media_root).resolve()
        if p.is_absolute():
            resolved = p.resolve()
        else:
            resolved = (root / p).resolve()
        try:
            resolved.relative_to(root)
        except ValueError:
            raise ValueError(f"media path escapes media_root: {file_ref}") from None
        return resolved
    return p.resolve() if p.is_absolute() else (Path.cwd() / p).resolve()


def _extract_review_record(target):
    if isinstance(target.get("review"), dict):
        return target["review"]
    inline_keys = set(REVIEW_FP_FIELDS) | {"rights_clear", "thor_score", "thor_opening_review", "thor_experiment_review"}
    if any(k in target for k in inline_keys):
        return {k: target[k] for k in inline_keys if k in target}
    return None


def _validate_review_evidence(review, *, expected_fp=None, experiment=None):
    missing = []
    errors = []
    if not isinstance(review, dict):
        missing.extend(["review", *REVIEW_FP_FIELDS, "rights_clear", "thor_score", "thor_opening_review"])
        errors.append("missing review/approval evidence")
        return missing, errors

    if review.get("rights_clear") is not True:
        missing.append("rights_clear")
        errors.append("rights_clear must be true")

    bound_values = set()
    for field in REVIEW_FP_FIELDS:
        val = review.get(field)
        if not isinstance(val, str) or not val.strip():
            missing.append(field)
            errors.append(f"missing {field}")
        else:
            if expected_fp is not None and val != expected_fp:
                errors.append(f"{field} does not match expected fingerprint")
            bound_values.add(val)

    if expected_fp is None and len(bound_values) > 1:
        errors.append("review approval bindings disagree across reviewers")

    ts = review.get("thor_score")
    if ts is None:
        missing.append("thor_score")
        errors.append("missing thor_score")
    elif type(ts) is not int or not 95 <= ts <= 100:
        errors.append("thor_score must be an integer between 95 and 100")

    opening = review.get("thor_opening_review")
    if not isinstance(opening, dict):
        missing.append("thor_opening_review")
        errors.append("missing thor_opening_review")
    else:
        ofp = opening.get("fingerprint")
        if not isinstance(ofp, str) or not ofp.strip():
            errors.append("thor_opening_review missing fingerprint")
        elif expected_fp is not None and ofp != expected_fp:
            errors.append("thor_opening_review fingerprint mismatch")
        elif expected_fp is None and bound_values and ofp not in bound_values:
            errors.append("thor_opening_review fingerprint does not match reviewer bindings")
        if opening.get("reviewer") != "THOR":
            errors.append("thor_opening_review reviewer must be THOR")
        if opening.get("stage") != "FINAL_MEDIA":
            errors.append("thor_opening_review stage must be FINAL_MEDIA")
        if opening.get("critical_defects") is not False:
            errors.append("thor_opening_review critical_defects must be false")
        scores = opening.get("scores")
        if (
            not isinstance(scores, dict)
            or set(scores) != set(OPENING_DIMS)
            or any(type(scores[k]) is not int or not 0 <= scores[k] <= 4 for k in OPENING_DIMS)
        ):
            errors.append("thor_opening_review requires all 5 rubric scores in 0..4")
        elif sum(scores.values()) < 18:
            errors.append(f"thor_opening_review total score {sum(scores.values())}/20 is below 18/20")

    if experiment is not None:
        er = review.get("thor_experiment_review")
        if not isinstance(er, dict):
            missing.append("thor_experiment_review")
            errors.append("missing thor_experiment_review")
        else:
            efp = er.get("fingerprint")
            exp_sha = digest(experiment)
            if (
                not isinstance(efp, str)
                or not efp.strip()
                or (expected_fp is not None and efp != expected_fp)
                or (expected_fp is None and bound_values and efp not in bound_values)
                or er.get("experiment_sha256") != exp_sha
                or er.get("reviewer") != "THOR"
                or er.get("stage") != "FINAL_MEDIA"
                or er.get("conforms") is not True
                or not isinstance(er.get("evidence"), str)
                or not 12 <= len(er["evidence"].strip()) <= 500
            ):
                errors.append("invalid thor_experiment_review")

    return missing, errors


def load_package_manifest(manifest_path):
    """Load a launchlayer-hawkeye-package-v1 JSON manifest from disk (offline, read-only)."""
    path = Path(manifest_path)
    if not path.is_file():
        raise FileNotFoundError(f"package manifest not found: {path}")
    if path.stat().st_size > 1_000_000:
        raise ValueError("package manifest exceeds 1 MB limit")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("package manifest must be a JSON object")
    return data


def validate_package_readiness(manifest_data, *, media_root=None, now=None):
    """Validate a launchlayer-hawkeye-package-v1 manifest and return a structured report.

    Never invents missing files, covers, or approvals; never calls AWS or publishes.
    """
    check_now = now if now is not None else datetime.now(IST)
    if check_now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    checked_ist = check_now.astimezone(IST)
    checked_utc = check_now.astimezone(timezone.utc)

    package_errors = []
    if not isinstance(manifest_data, dict):
        return {
            "schema": PACKAGE_SCHEMA,
            "package_id": None,
            "ready": False,
            "status": "NOT_READY",
            "native_only": False,
            "publora_fallback": True,
            "timezone": None,
            "checked_at_ist": checked_ist.isoformat(),
            "checked_at_utc": checked_utc.isoformat().replace("+00:00", "Z"),
            "publication_authorized": False,
            "package_errors": ["manifest_data must be a JSON object"],
            "summary": {
                "total_assets": 0,
                "ready_assets": 0,
                "failing_assets": 0,
                "by_channel": {"YouTube": 0, "Instagram": 0},
                "by_content_type": {"long_form": 0, "short": 0, "reel": 0},
            },
            "assets": [],
        }

    if manifest_data.get("schema") != PACKAGE_SCHEMA:
        package_errors.append(f"schema must be {PACKAGE_SCHEMA!r}")
    if manifest_data.get("native_only") is not True:
        package_errors.append("native_only must be true")
    if manifest_data.get("publora_fallback") is not False:
        package_errors.append("publora_fallback must be false")
    if manifest_data.get("timezone") != TIMEZONE_NAME:
        package_errors.append(f"timezone must be {TIMEZONE_NAME!r}")

    package_id = manifest_data.get("package_id")
    if not isinstance(package_id, str) or not SLUG_RE.fullmatch(package_id):
        package_errors.append("package_id must match [A-Za-z0-9._-]{1,80}")

    accounts = {}
    raw_accounts = manifest_data.get("accounts")
    if raw_accounts is not None:
        if not isinstance(raw_accounts, dict):
            package_errors.append("accounts must be a JSON object")
        else:
            if "youtube" in raw_accounts:
                ok, err = _check_account_binding("YouTube", raw_accounts["youtube"])
                if not ok:
                    package_errors.append(err)
                accounts["youtube"] = raw_accounts["youtube"]
            if "instagram" in raw_accounts:
                ok, err = _check_account_binding("Instagram", raw_accounts["instagram"])
                if not ok:
                    package_errors.append(err)
                accounts["instagram"] = raw_accounts["instagram"]
    raw_bindings = manifest_data.get("account_bindings")
    if raw_bindings is not None:
        if not isinstance(raw_bindings, dict):
            package_errors.append("account_bindings must be a JSON object")
        else:
            if "youtube_channel_id" in raw_bindings:
                yt_b = {"channel_id": raw_bindings.get("youtube_channel_id")}
                ok, err = _check_account_binding("YouTube", yt_b)
                if not ok:
                    package_errors.append(err)
                accounts.setdefault("youtube", yt_b)
            if "instagram_account_id" in raw_bindings or "instagram_handle" in raw_bindings:
                ig_b = {
                    "account_id": str(raw_bindings.get("instagram_account_id", "")),
                    "handle": raw_bindings.get("instagram_handle"),
                }
                ok, err = _check_account_binding("Instagram", ig_b)
                if not ok:
                    package_errors.append(err)
                accounts.setdefault("instagram", ig_b)

    raw_assets = manifest_data.get("assets")
    if raw_assets is None:
        raw_assets = manifest_data.get("items")
    if not isinstance(raw_assets, list) or not 1 <= len(raw_assets) <= 100:
        package_errors.append("package must contain between 1 and 100 assets")
        raw_assets = []

    expanded = []
    for idx, item in enumerate(raw_assets):
        for target in _extract_item_targets(item, default_accounts=accounts, default_package_id=package_id):
            target.setdefault("_index", idx)
            expanded.append(target)

    asset_reports = []
    by_channel = {"YouTube": 0, "Instagram": 0}
    by_content_type = {"long_form": 0, "short": 0, "reel": 0}
    seen_channel_slots = set()
    seen_asset_ids = set()

    for pos, target in enumerate(expanded):
        asset_id = target.get("asset_id") or f"asset-{pos + 1}"
        channel = target.get("channel")
        content_type = target.get("content_type")
        missing = []
        errors = []
        media_report = {
            "video": {"ok": False, "file": None, "bytes": None, "sha256": None, "max_bytes": None},
            "cover": {"ok": False, "file": None, "bytes": None, "sha256": None, "format": None, "max_bytes": COVER_MAX_BYTES},
        }
        publish_at_ist_norm = None
        publish_at_utc_norm = None
        reviews_ok = False

        if target.get("_error"):
            errors.append(target["_error"])
            asset_reports.append({
                "asset_id": asset_id,
                "channel": channel,
                "content_type": content_type,
                "ready": False,
                "publish_at_ist": None,
                "publish_at_utc": None,
                "media": media_report,
                "reviews_ok": False,
                "missing": missing,
                "errors": errors,
            })
            continue

        if channel not in ("YouTube", "Instagram"):
            errors.append(f"invalid channel {channel!r}")
        else:
            by_channel[channel] += 1
            acc_ok, acc_err = _check_account_binding(channel, target.get("_account"))
            if not acc_ok:
                missing.append(f"{channel.lower()}_account")
                errors.append(acc_err)

        if target.get("asset_id") is not None:
            if not isinstance(target["asset_id"], str) or not SLUG_RE.fullmatch(target["asset_id"]):
                errors.append("invalid asset_id")
            else:
                key_id = (channel, target["asset_id"])
                if key_id in seen_asset_ids:
                    errors.append(f"duplicate asset_id {target['asset_id']!r} for channel {channel}")
                seen_asset_ids.add(key_id)

        spec = CONTENT_TYPE_SPECS.get(content_type)
        if not spec:
            missing.append("content_type")
            errors.append(f"invalid or missing content_type {content_type!r}")
            video_max_bytes = SHORT_MAX_BYTES
            copy_max_len = 2200
        else:
            by_content_type[content_type] += 1
            video_max_bytes = spec["max_bytes"]
            copy_max_len = spec["copy_max_len"]
            if channel in ("YouTube", "Instagram") and spec["channel"] != channel:
                errors.append(f"content_type {content_type!r} is incompatible with channel {channel!r}")
        media_report["video"]["max_bytes"] = video_max_bytes

        # Schedule validation (Asia/Kolkata -> UTC)
        raw_ist = target.get("publish_at_ist")
        if raw_ist is None:
            raw_ist = target.get("publish_at")
        raw_utc = target.get("publish_at_utc")
        tz_name = target.get("timezone", manifest_data.get("timezone", TIMEZONE_NAME))
        if raw_ist is None:
            missing.append("publish_at_ist")
            errors.append("missing publish_at_ist")
        else:
            try:
                sched = parse_ist_schedule(raw_ist, raw_utc, timezone_name=tz_name)
                publish_at_ist_norm = sched["publish_at_ist"]
                publish_at_utc_norm = sched["publish_at_utc"]
                if now is not None and sched["dt_ist"] <= check_now:
                    errors.append("publish_at_ist is elapsed")
                if channel in ("YouTube", "Instagram"):
                    slot_key = (channel, publish_at_ist_norm)
                    if slot_key in seen_channel_slots:
                        errors.append(f"duplicate schedule slot {publish_at_ist_norm} for channel {channel}")
                    seen_channel_slots.add(slot_key)
            except ValueError as exc:
                errors.append(str(exc))

        if "recovery_window_minutes" in target and target["recovery_window_minutes"] is not None:
            rw = target["recovery_window_minutes"]
            if type(rw) is not int or not 30 <= rw <= 1440:
                errors.append("recovery_window_minutes must be int in 30..1440")

        # Video validation
        video_spec = target.get("video")
        video_ref_for_fp = None
        if not isinstance(video_spec, dict):
            missing.append("video")
            errors.append("missing video media specification")
        else:
            vfile = video_spec.get("file") or video_spec.get("path")
            media_report["video"]["file"] = vfile
            if vfile is not None:
                try:
                    vpath = _resolve_media_path(vfile, media_root)
                    if vpath.suffix.lower() != ".mp4":
                        errors.append(f"video file must be .mp4: {vfile}")
                    elif not vpath.is_file():
                        missing.append("video")
                        errors.append(f"video file not found: {vfile}")
                    else:
                        vsha, vsize = _hash_file_chunks(vpath)
                        media_report["video"]["bytes"] = vsize
                        media_report["video"]["sha256"] = vsha
                        v_ok = True
                        if not 1 <= vsize <= video_max_bytes:
                            v_ok = False
                            errors.append(f"video size {vsize} exceeds {video_max_bytes} byte cap for {content_type}")
                        if "bytes" in video_spec and video_spec["bytes"] != vsize:
                            v_ok = False
                            errors.append(f"video bytes mismatch: declared {video_spec['bytes']} != actual {vsize}")
                        if "sha256" in video_spec:
                            if not _valid_sha256(video_spec["sha256"]) or video_spec["sha256"] != vsha:
                                v_ok = False
                                errors.append("video sha256 mismatch")
                        media_report["video"]["ok"] = v_ok
                        if v_ok and isinstance(video_spec.get("version_id"), str) and video_spec["version_id"] not in ("", "null"):
                            video_ref_for_fp = {"sha256": vsha, "bytes": vsize, "version_id": video_spec["version_id"]}
                except ValueError as exc:
                    errors.append(str(exc))
            elif media_root is None and "version_id" in video_spec:
                try:
                    vref = _validate_media_ref(video_spec, max_bytes=video_max_bytes, kind="video")
                    media_report["video"]["bytes"] = vref["bytes"]
                    media_report["video"]["sha256"] = vref["sha256"]
                    media_report["video"]["ok"] = True
                    video_ref_for_fp = vref
                except ValueError as exc:
                    errors.append(str(exc))
            else:
                missing.append("video")
                errors.append("video specification missing file path")

        # Cover / Thumbnail validation (required JPEG or PNG <= 2 MB)
        cover_spec = target.get("cover")
        cover_ref_for_fp = None
        if not isinstance(cover_spec, dict):
            missing.append("cover")
            errors.append("missing required cover/thumbnail")
        else:
            cfile = cover_spec.get("file") or cover_spec.get("path")
            media_report["cover"]["file"] = cfile
            if cfile is not None:
                try:
                    cpath = _resolve_media_path(cfile, media_root)
                    if not cpath.is_file():
                        missing.append("cover")
                        errors.append(f"cover file not found: {cfile}")
                    else:
                        csize = cpath.stat().st_size
                        media_report["cover"]["bytes"] = csize
                        if not 1 <= csize <= COVER_MAX_BYTES:
                            errors.append(f"cover size {csize} exceeds {COVER_MAX_BYTES} byte cap")
                        else:
                            craw = cpath.read_bytes()
                            csha = hashlib.sha256(craw).hexdigest()
                            media_report["cover"]["sha256"] = csha
                            c_ok = True
                            try:
                                fmt, _, ctype = _detect_cover_format(craw, filename=cfile)
                                media_report["cover"]["format"] = fmt
                            except ValueError as exc:
                                c_ok = False
                                errors.append(str(exc))
                                ctype = None
                            if "bytes" in cover_spec and cover_spec["bytes"] != csize:
                                c_ok = False
                                errors.append(f"cover bytes mismatch: declared {cover_spec['bytes']} != actual {csize}")
                            if "sha256" in cover_spec:
                                if not _valid_sha256(cover_spec["sha256"]) or cover_spec["sha256"] != csha:
                                    c_ok = False
                                    errors.append("cover sha256 mismatch")
                            media_report["cover"]["ok"] = c_ok
                            if c_ok and isinstance(cover_spec.get("version_id"), str) and cover_spec["version_id"] not in ("", "null"):
                                cover_ref_for_fp = {"sha256": csha, "bytes": csize, "version_id": cover_spec["version_id"]}
                except ValueError as exc:
                    errors.append(str(exc))
            elif media_root is None and "version_id" in cover_spec:
                try:
                    cref = _validate_media_ref(cover_spec, max_bytes=COVER_MAX_BYTES, kind="cover")
                    media_report["cover"]["bytes"] = cref["bytes"]
                    media_report["cover"]["sha256"] = cref["sha256"]
                    if cref.get("content_type") == "image/png":
                        media_report["cover"]["format"] = "png"
                    elif cref.get("content_type") == "image/jpeg":
                        media_report["cover"]["format"] = "jpeg"
                    media_report["cover"]["ok"] = True
                    cover_ref_for_fp = cref
                except ValueError as exc:
                    errors.append(str(exc))
            else:
                missing.append("cover")
                errors.append("cover specification missing file path")

        # Metadata validation
        title = target.get("title")
        if not isinstance(title, str) or not title.strip():
            missing.append("title")
            errors.append("missing title")
        elif len(title) > 100:
            errors.append("title exceeds 100 characters")

        copy_text = target.get("copy")
        if not isinstance(copy_text, str) or not copy_text.strip():
            missing.append("copy")
            errors.append("missing copy/description/caption")
        elif len(copy_text) > copy_max_len:
            errors.append(f"copy exceeds {copy_max_len} characters")

        tags = target.get("tags")
        if tags is None:
            missing.append("tags")
            errors.append("missing tags list")
        elif (
            not isinstance(tags, list)
            or len(tags) > 30
            or any(not isinstance(t, str) or not 1 <= len(t.strip()) <= 50 for t in tags)
            or len(",".join(tags)) > 500
        ):
            errors.append("invalid tags")

        disclosure = target.get("synthetic_disclosure")
        if not isinstance(disclosure, str) or not disclosure.strip():
            missing.append("synthetic_disclosure")
            errors.append("missing synthetic_disclosure")
        elif not 10 <= len(disclosure.strip()) <= 200 or len(disclosure) > 200:
            errors.append("synthetic_disclosure must be 10..200 characters")

        experiment = target.get("experiment")
        if experiment is not None:
            try:
                _validate_experiment(experiment)
            except ValueError as exc:
                errors.append(str(exc))
                experiment = None

        # Fingerprint consistency check when fingerprint or versioned refs are present
        expected_fp = target.get("fingerprint")
        if expected_fp is not None and not _valid_sha256(expected_fp):
            errors.append("declared fingerprint is not a valid 64-hex SHA-256 digest")
        if (
            video_ref_for_fp is not None
            and cover_ref_for_fp is not None
            and publish_at_ist_norm is not None
            and channel in ("YouTube", "Instagram")
            and content_type in CONTENT_TYPE_SPECS
            and isinstance(title, str)
            and isinstance(copy_text, str)
            and isinstance(tags, list)
            and isinstance(disclosure, str)
        ):
            np = {
                "schema": 3,
                "content_type": content_type,
                "timezone": TIMEZONE_NAME,
                "publish_at": publish_at_ist_norm,
                "video": video_ref_for_fp,
                "cover": cover_ref_for_fp,
                "title": title,
                "copy": copy_text,
                "tags": tags,
                "synthetic_disclosure": disclosure,
            }
            if target.get("asset_id") is not None:
                np["asset_id"] = target["asset_id"]
            if target.get("package_id") is not None:
                np["package_id"] = target["package_id"]
            if target.get("recovery_window_minutes") is not None:
                np["recovery_window_minutes"] = target["recovery_window_minutes"]
            if experiment is not None:
                np["experiment"] = experiment
            computed_fp = digest({"channel": channel, "kind": "video", "native_payload": np})
            if expected_fp is not None and expected_fp != computed_fp:
                errors.append("fingerprint mismatch: asset metadata or media tampered")
            expected_fp = computed_fp

        # Review / approval validation
        review = _extract_review_record(target)
        rev_missing, rev_errors = _validate_review_evidence(review, expected_fp=expected_fp, experiment=experiment)
        missing.extend(rev_missing)
        errors.extend(rev_errors)
        reviews_ok = not rev_missing and not rev_errors

        asset_ready = not missing and not errors and media_report["video"]["ok"] and media_report["cover"]["ok"] and reviews_ok
        asset_reports.append({
            "asset_id": asset_id,
            "channel": channel,
            "content_type": content_type,
            "ready": asset_ready,
            "publish_at_ist": publish_at_ist_norm,
            "publish_at_utc": publish_at_utc_norm,
            "media": media_report,
            "reviews_ok": reviews_ok,
            "missing": sorted(set(missing)),
            "errors": errors,
        })

    ready_count = sum(1 for a in asset_reports if a["ready"])
    failing_count = len(asset_reports) - ready_count
    overall_ready = not package_errors and len(asset_reports) > 0 and failing_count == 0
    return {
        "schema": PACKAGE_SCHEMA,
        "package_id": package_id,
        "ready": overall_ready,
        "status": "READY" if overall_ready else "NOT_READY",
        "native_only": manifest_data.get("native_only") is True,
        "publora_fallback": manifest_data.get("publora_fallback") is not False,
        "timezone": manifest_data.get("timezone"),
        "checked_at_ist": checked_ist.isoformat(),
        "checked_at_utc": checked_utc.isoformat().replace("+00:00", "Z"),
        "publication_authorized": False,
        "package_errors": package_errors,
        "summary": {
            "total_assets": len(asset_reports),
            "ready_assets": ready_count,
            "failing_assets": failing_count,
            "by_channel": by_channel,
            "by_content_type": by_content_type,
        },
        "assets": asset_reports,
    }


def _select_media_refs(media_refs, channel, asset_id=None):
    if not isinstance(media_refs, dict):
        raise ValueError("media_refs must be a dict")
    if asset_id and isinstance(media_refs.get(asset_id), dict):
        return media_refs[asset_id]
    for key in (channel, channel.lower()):
        if isinstance(media_refs.get(key), dict) and ("video" in media_refs[key] or "cover" in media_refs[key]):
            return media_refs[key]
    return media_refs


def build_schema3_candidate(item, media_refs):
    """Build exact fingerprint-bound Schema 3 native_payload asset(s) for one package item.

    Supports single-platform items (YouTube or Instagram) and multi-platform items with
    independent YouTube and Instagram schedules, returning a list of candidate assets.
    """
    targets = _extract_item_targets(item)
    assets = []
    for target in targets:
        if target.get("_error"):
            raise ValueError(target["_error"])
        channel = target.get("channel")
        if channel not in ("YouTube", "Instagram"):
            raise ValueError(f"unsupported channel: {channel!r}")
        if target.get("_account") is not None:
            ok, err = _check_account_binding(channel, target["_account"])
            if not ok:
                raise ValueError(err)
        content_type = target.get("content_type")
        spec = CONTENT_TYPE_SPECS.get(content_type)
        if not spec or spec["channel"] != channel:
            raise ValueError(f"invalid content_type {content_type!r} for channel {channel!r}")
        tz_name = target.get("timezone", TIMEZONE_NAME)
        raw_ist = target.get("publish_at_ist")
        if raw_ist is None:
            raw_ist = target.get("publish_at")
        sched = parse_ist_schedule(raw_ist, target.get("publish_at_utc"), timezone_name=tz_name)

        refs = _select_media_refs(media_refs, channel, asset_id=target.get("asset_id"))
        if "video" not in refs or "cover" not in refs:
            raise ValueError("media_refs must include both video and cover")
        video_ref = _validate_media_ref(refs["video"], max_bytes=spec["max_bytes"], kind="video")
        cover_ref = _validate_media_ref(refs["cover"], max_bytes=COVER_MAX_BYTES, kind="cover")

        tags = target.get("tags")
        if tags is None:
            tags = []
        disclosure = target.get("synthetic_disclosure")
        if disclosure is None:
            raise ValueError("synthetic_disclosure is required")

        native_payload = {
            "schema": 3,
            "content_type": content_type,
            "timezone": TIMEZONE_NAME,
            "publish_at": sched["publish_at_ist"],
            "video": video_ref,
            "cover": cover_ref,
            "title": target.get("title"),
            "copy": target.get("copy"),
            "tags": tags,
            "synthetic_disclosure": disclosure,
        }
        if target.get("asset_id") is not None:
            native_payload["asset_id"] = target["asset_id"]
        if target.get("package_id") is not None:
            native_payload["package_id"] = target["package_id"]
        if target.get("recovery_window_minutes") is not None:
            native_payload["recovery_window_minutes"] = target["recovery_window_minutes"]
        if target.get("experiment") is not None:
            native_payload["experiment"] = target["experiment"]

        _validate_schema3_native_payload(channel, native_payload)
        binding = {"channel": channel, "kind": "video", "native_payload": native_payload}
        assets.append({**binding, "fingerprint": digest(binding)})
    return assets


def _read_media_source(file_ref, media_files):
    if isinstance(media_files, (str, Path)):
        path = _resolve_media_path(file_ref, Path(media_files))
        if not path.is_file():
            raise FileNotFoundError(f"media file not found: {file_ref}")
        return path.read_bytes()
    if isinstance(media_files, dict):
        if file_ref not in media_files:
            raise FileNotFoundError(f"media file missing from media_files: {file_ref}")
        src = media_files[file_ref]
        if isinstance(src, (bytes, bytearray)):
            return bytes(src)
        if isinstance(src, (str, Path)):
            p = Path(src)
            if not p.is_file():
                raise FileNotFoundError(f"media file not found: {src}")
            return p.read_bytes()
        if isinstance(src, dict) and isinstance(src.get("raw"), (bytes, bytearray)):
            return bytes(src["raw"])
        if hasattr(src, "read"):
            data = src.read()
            if isinstance(data, (bytes, bytearray)):
                return bytes(data)
        raise ValueError(f"unsupported media source for {file_ref}")
    raise ValueError("media_files must be a dict or directory path")


def upload_package_to_s3(package_data, media_files, s3, *, prefix=PREFIX):
    """Upload private versioned package media and build the S3 package manifest. Never publishes."""
    if not isinstance(package_data, dict):
        raise ValueError("package_data must be a dict")
    if (
        package_data.get("schema") != PACKAGE_SCHEMA
        or package_data.get("native_only") is not True
        or package_data.get("publora_fallback") is not False
        or package_data.get("timezone") != TIMEZONE_NAME
    ):
        raise ValueError("valid launchlayer-hawkeye-package-v1 native manifest required")
    package_id = package_data.get("package_id")
    if not isinstance(package_id, str) or not SLUG_RE.fullmatch(package_id):
        raise ValueError("valid package_id required")
    if not isinstance(prefix, str) or not prefix.strip() or ".." in Path(prefix).parts:
        raise ValueError("invalid S3 prefix")
    norm_prefix = prefix if prefix.endswith("/") else prefix + "/"

    accounts = {}
    raw_accounts = package_data.get("accounts")
    if raw_accounts is not None:
        if not isinstance(raw_accounts, dict):
            raise ValueError("accounts must be a dict")
        if "youtube" in raw_accounts:
            ok, err = _check_account_binding("YouTube", raw_accounts["youtube"])
            if not ok:
                raise ValueError(err)
            accounts["youtube"] = raw_accounts["youtube"]
        if "instagram" in raw_accounts:
            ok, err = _check_account_binding("Instagram", raw_accounts["instagram"])
            if not ok:
                raise ValueError(err)
            accounts["instagram"] = raw_accounts["instagram"]
    raw_bindings = package_data.get("account_bindings")
    if raw_bindings is not None:
        if not isinstance(raw_bindings, dict):
            raise ValueError("account_bindings must be a dict")
        if "youtube_channel_id" in raw_bindings:
            yt_b = {"channel_id": raw_bindings.get("youtube_channel_id")}
            ok, err = _check_account_binding("YouTube", yt_b)
            if not ok:
                raise ValueError(err)
            accounts.setdefault("youtube", yt_b)
        if "instagram_account_id" in raw_bindings or "instagram_handle" in raw_bindings:
            ig_b = {
                "account_id": str(raw_bindings.get("instagram_account_id", "")),
                "handle": raw_bindings.get("instagram_handle"),
            }
            ok, err = _check_account_binding("Instagram", ig_b)
            if not ok:
                raise ValueError(err)
            accounts.setdefault("instagram", ig_b)

    raw_assets = package_data.get("assets")
    if raw_assets is None:
        raw_assets = package_data.get("items")
    if not isinstance(raw_assets, list) or not 1 <= len(raw_assets) <= 100:
        raise ValueError("package must contain 1..100 assets")

    # Pre-validate all targets and media bytes before writing anything to S3 (fail-closed).
    prepared_targets = []
    for item in raw_assets:
        for target in _extract_item_targets(item, default_accounts=accounts, default_package_id=package_id):
            if target.get("_error"):
                raise ValueError(target["_error"])
            channel = target.get("channel")
            if channel not in ("YouTube", "Instagram"):
                raise ValueError(f"unsupported channel: {channel!r}")
            ok, err = _check_account_binding(channel, target.get("_account"))
            if not ok:
                raise ValueError(err)
            content_type = target.get("content_type")
            spec = CONTENT_TYPE_SPECS.get(content_type)
            if not spec or spec["channel"] != channel:
                raise ValueError(f"invalid content_type {content_type!r} for channel {channel!r}")

            vspec = target.get("video")
            cspec = target.get("cover")
            if not isinstance(vspec, dict) or not (vspec.get("file") or vspec.get("path")):
                raise ValueError("video file reference required")
            if not isinstance(cspec, dict) or not (cspec.get("file") or cspec.get("path")):
                raise ValueError("cover file reference required")
            vfile = vspec.get("file") or vspec.get("path")
            cfile = cspec.get("file") or cspec.get("path")
            if Path(vfile).suffix.lower() != ".mp4":
                raise ValueError(f"video file must be .mp4: {vfile}")

            vraw = _read_media_source(vfile, media_files)
            if not 1 <= len(vraw) <= spec["max_bytes"]:
                raise ValueError(f"video size {len(vraw)} exceeds cap for {content_type}")
            vsha = hashlib.sha256(vraw).hexdigest()
            if "bytes" in vspec and vspec["bytes"] != len(vraw):
                raise ValueError("video bytes mismatch")
            if "sha256" in vspec and vspec["sha256"] != vsha:
                raise ValueError("video sha256 mismatch")

            craw = _read_media_source(cfile, media_files)
            if not 1 <= len(craw) <= COVER_MAX_BYTES:
                raise ValueError(f"cover size {len(craw)} exceeds 2 MB cap")
            _, cext, ctype = _detect_cover_format(craw, filename=cfile)
            csha = hashlib.sha256(craw).hexdigest()
            if "bytes" in cspec and cspec["bytes"] != len(craw):
                raise ValueError("cover bytes mismatch")
            if "sha256" in cspec and cspec["sha256"] != csha:
                raise ValueError("cover sha256 mismatch")

            prepared_targets.append((
                target,
                {"sha256": vsha, "bytes": len(vraw), "raw": vraw, "ext": ".mp4", "content_type": "video/mp4"},
                {"sha256": csha, "bytes": len(craw), "raw": craw, "ext": cext, "content_type": ctype},
            ))

    # Upload private versioned media objects with SSE-S3 and ExpectedBucketOwner.
    uploaded_versions = {}
    assets = []
    for target, vinfo, cinfo in prepared_targets:
        refs = {}
        for kind, info in (("video", vinfo), ("cover", cinfo)):
            key = norm_prefix + info["sha256"] + info["ext"]
            if key not in uploaded_versions:
                res = s3.put_object(
                    Bucket=BUCKET,
                    Key=key,
                    Body=info["raw"],
                    ContentType=info["content_type"],
                    ServerSideEncryption="AES256",
                    ExpectedBucketOwner=ACCOUNT,
                )
                ver = res.get("VersionId")
                if not isinstance(ver, str) or not ver or ver == "null":
                    raise ValueError("missing S3 version")
                uploaded_versions[key] = ver
            refs[kind] = {
                "sha256": info["sha256"],
                "bytes": info["bytes"],
                "version_id": uploaded_versions[key],
            }
        built = build_schema3_candidate(target, refs)
        assets.extend(built)

    manifest_key = f"{norm_prefix}packages/{package_id}/manifest.json"
    manifest_obj = {
        "schema": PACKAGE_SCHEMA,
        "package_id": package_id,
        "native_only": True,
        "publora_fallback": False,
        "timezone": TIMEZONE_NAME,
        "account_bindings": {
            "youtube_channel_id": YT_CHANNEL_ID,
            "instagram_account_id": IG_ACCOUNT_ID,
            "instagram_handle": IG_HANDLE,
        },
        "assets": assets,
        "assets_sha256": digest(assets),
        "publication_authorized": False,
    }
    manifest_bytes = json.dumps(manifest_obj, sort_keys=True, indent=2, ensure_ascii=False).encode("utf-8")
    manifest_sha256 = hashlib.sha256(manifest_bytes).hexdigest()
    mres = s3.put_object(
        Bucket=BUCKET,
        Key=manifest_key,
        Body=manifest_bytes,
        ContentType="application/json",
        ServerSideEncryption="AES256",
        ExpectedBucketOwner=ACCOUNT,
    )
    manifest_version_id = mres.get("VersionId")
    if not isinstance(manifest_version_id, str) or not manifest_version_id or manifest_version_id == "null":
        raise ValueError("missing S3 version for package manifest")

    return {
        "manifest_key": manifest_key,
        "manifest_version_id": manifest_version_id,
        "manifest_sha256": manifest_sha256,
        "assets": assets,
        "publication_authorized": False,
    }


def load_pack(path):
    out = []
    with zipfile.ZipFile(path) as z:
        if len(z.namelist()) != len(set(z.namelist())) or len(z.namelist()) > 100:
            raise ValueError("duplicate or excessive archive members")
        if z.getinfo(MANIFEST).file_size > 150000:
            raise ValueError("manifest exceeds limit")
        m = json.loads(z.read(MANIFEST))
        if m.get("schema") != "launchlayer-campaign-handoff-v1" or m.get("native_only") is not True or m.get("publora_fallback") is not False:
            raise ValueError("native campaign manifest required")
        if not 1 <= len(m["items"]) <= 20:
            raise ValueError("campaign size")
        seen = set()
        for item in m["items"]:
            at = datetime.fromisoformat(item["publish_at_ist"])
            if at.utcoffset() is None or at != datetime.fromisoformat(item["publish_at_utc"]) or at.second or at.microsecond:
                raise ValueError("invalid campaign timestamp")
            day = at.astimezone(IST).date()
            if day in seen:
                raise ValueError("duplicate campaign day")
            seen.add(day)
            media = {}
            for kind, ext, cap in (("video", ".mp4", 12000000), ("cover", ".jpg", 2000000)):
                ref = item[kind]
                name = ref["file"]
                if Path(name).name != name or not name.endswith(ext):
                    raise ValueError("unsafe media filename")
                info = z.getinfo(name)
                if not 1 <= info.file_size <= cap:
                    raise ValueError("media size")
                raw = z.read(info)
                sha = hashlib.sha256(raw).hexdigest()
                if sha != ref["sha256"] or ("bytes" in ref and len(raw) != ref["bytes"]):
                    raise ValueError("media checksum mismatch")
                media[kind] = {"sha256": sha, "bytes": len(raw), "raw": raw}
            if (
                item["youtube"]["channel_id"] != YT_CHANNEL_ID
                or item["instagram"]["account_id"] != IG_ACCOUNT_ID
                or item["instagram"]["handle"] != IG_HANDLE
            ):
                raise ValueError("wrong publishing account")
            out.append((item, media))
    return out


def aws():
    import boto3

    session = boto3.Session(region_name=REGION)
    if session.client("sts").get_caller_identity()["Account"] != ACCOUNT:
        raise PermissionError("wrong AWS account")
    return session


def preflight(session, *, require_autonomy=True):
    s3 = session.client("s3")
    if s3.get_bucket_versioning(Bucket=BUCKET, ExpectedBucketOwner=ACCOUNT).get("Status") != "Enabled":
        raise ValueError("private versioned bucket required")
    block = s3.get_public_access_block(Bucket=BUCKET, ExpectedBucketOwner=ACCOUNT)["PublicAccessBlockConfiguration"]
    if not all(block.get(k) is True for k in ("BlockPublicAcls", "IgnorePublicAcls", "BlockPublicPolicy", "RestrictPublicBuckets")):
        raise ValueError("private bucket required")
    if session.client("events").describe_rule(Name="launchlayer-friday").get("State") != "DISABLED":
        raise ValueError("legacy publisher is not disabled")
    if require_autonomy:
        for fn in (FUNCTION, "launchlayer-nick-fury"):
            env = session.client("lambda").get_function_configuration(FunctionName=fn).get("Environment", {}).get("Variables", {})
            if env.get("AUTO_PUBLISH_ENABLED") != "true" or env.get("AUTONOMY_ENABLED") != "true":
                raise ValueError(fn + " autonomy is not enabled")
    # Do not read or display credential values in this script.
    return s3


def prepare(pack, s3):
    assets = []
    versions = {}
    for item, media in pack:
        refs = {}
        for kind, ext, ctype in (("video", ".mp4", "video/mp4"), ("cover", ".jpg", "image/jpeg")):
            ref = media[kind]
            sha = ref["sha256"]
            key = PREFIX + sha + ext
            if key not in versions:
                res = s3.put_object(
                    Bucket=BUCKET,
                    Key=key,
                    Body=ref["raw"],
                    ContentType=ctype,
                    ServerSideEncryption="AES256",
                    ExpectedBucketOwner=ACCOUNT,
                )
                ver = res.get("VersionId")
                if not ver or ver == "null":
                    raise ValueError("missing S3 version")
                versions[key] = ver
            refs[kind] = {"sha256": sha, "bytes": ref["bytes"], "version_id": versions[key]}
        for channel in ("Instagram", "YouTube"):
            p = {
                "schema": 1,
                "publish_at": item["publish_at_ist"],
                **refs,
                "title": item["youtube"]["title"],
                "copy": item["youtube"]["description"] if channel == "YouTube" else item["instagram"]["caption"],
                "tags": item["youtube"]["tags"] if channel == "YouTube" else [],
                "synthetic_disclosure": DISCLOSURE,
            }
            experiment = item.get("experiments", {}).get(channel)
            if experiment is not None:
                if not isinstance(experiment, dict) or set(experiment) != {"brief_sha256", "topic", "variable", "baseline_video_id"}:
                    raise ValueError("invalid experiment contract")
                p.update(schema=2, experiment=experiment)
            binding = {"channel": channel, "kind": "video", "native_payload": p}
            assets.append({**binding, "fingerprint": digest(binding)})
    return {"schema": 1, "assets": assets, "status": "PENDING_INDEPENDENT_REVIEWS"}


def approved(candidate, reviews):
    if (
        not isinstance(candidate, dict)
        or not isinstance(reviews, dict)
        or candidate.get("schema") not in (1, 3)
        or reviews.get("schema") not in (1, 3)
    ):
        raise ValueError("invalid review document")
    cand_assets = candidate.get("assets")
    if not isinstance(cand_assets, list) or not cand_assets:
        raise ValueError("candidate assets required")
    approvals = reviews.get("reviews")
    assets = []
    if not isinstance(approvals, dict) or set(approvals) != {a["fingerprint"] for a in cand_assets}:
        raise ValueError("exact review fingerprint set required")
    seen_fps = set()
    for a in cand_assets:
        fp = a["fingerprint"]
        if fp in seen_fps:
            raise ValueError("duplicate candidate fingerprint")
        seen_fps.add(fp)
        if digest({k: a[k] for k in ("channel", "kind", "native_payload")}) != fp:
            raise ValueError("candidate modified after preparation")
        n = a["native_payload"]
        n_schema = n.get("schema") if isinstance(n, dict) else None
        if n_schema not in (1, 2, 3):
            raise ValueError("unsupported native_payload schema")
        if n_schema == 3:
            _validate_schema3_native_payload(a["channel"], n)
        r = approvals[fp]
        if not isinstance(r, dict):
            raise ValueError("invalid review record")
        for field in REVIEW_FP_FIELDS:
            if r.get(field) != fp:
                raise ValueError("missing fingerprint-bound " + field)
        if r.get("rights_clear") is not True or type(r.get("thor_score")) is not int or not 95 <= r["thor_score"] <= 100:
            raise ValueError("rights and THOR final score required")
        opening = r.get("thor_opening_review", {})
        scores = opening.get("scores", {}) if isinstance(opening, dict) else {}
        if (
            not isinstance(opening, dict)
            or opening.get("fingerprint") != fp
            or opening.get("reviewer") != "THOR"
            or opening.get("stage") != "FINAL_MEDIA"
            or opening.get("critical_defects") is not False
            or set(scores) != set(OPENING_DIMS)
            or any(type(x) is not int or not 0 <= x <= 4 for x in scores.values())
            or sum(scores.values()) < 18
        ):
            raise ValueError("THOR opening review required")
        validated = {
            **a,
            **{
                k: r[k]
                for k in (
                    "technical_review",
                    "owner_approval",
                    "pepper_review",
                    "thor_final_review",
                    "rights_clear",
                    "thor_score",
                    "thor_opening_review",
                )
            },
        }
        needs_experiment_review = n_schema == 2 or (n_schema == 3 and "experiment" in n)
        if needs_experiment_review:
            er = r.get("thor_experiment_review", {})
            if (
                not isinstance(er, dict)
                or er.get("fingerprint") != fp
                or er.get("experiment_sha256") != digest(n["experiment"])
                or er.get("reviewer") != "THOR"
                or er.get("stage") != "FINAL_MEDIA"
                or er.get("conforms") is not True
                or not isinstance(er.get("evidence"), str)
                or not 12 <= len(er["evidence"].strip()) <= 500
            ):
                raise ValueError("independent final-media experiment review required")
            validated["thor_experiment_review"] = er
        assets.append(validated)
    return assets


NATIVE_INTAKE_ENDPOINT = "https://p42hd7ku10.execute-api.ap-south-1.amazonaws.com/nick-fury"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError("redirect forbidden")


def register_reviewed_native(assets, token, *, opener=None):
    """Authenticated handoff from a private worker; no AWS CLI or provider write."""
    if not isinstance(token, str) or not 1 <= len(token) <= 16000:
        raise ValueError("current owner session required")
    if not isinstance(assets, list) or not 1 <= len(assets) <= 2:
        raise ValueError("register a single reviewed platform pair per call")
    body = {"action": "nick_fury_ingest_reviewed_native", "assets": assets, "confirm": True}
    req = urllib.request.Request(
        NATIVE_INTAKE_ENDPOINT,
        data=json.dumps(body, ensure_ascii=False).encode(),
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
        method="POST",
    )
    opener = opener or urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    with opener.open(req, timeout=35) as response:
        raw = response.read(65537)
    if len(raw) > 65536:
        raise ValueError("oversized intake response")
    out = json.loads(raw)
    if not isinstance(out, dict) or out.get("status") not in ("REGISTERED", "ALREADY_REGISTERED") or out.get("publication_authorized") is not False:
        raise ValueError("native intake not confirmed")
    return out


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--pack", type=Path)
    p.add_argument("--prepare", action="store_true", help="Upload private media only; never stage or publish")
    p.add_argument("--candidate", type=Path, default=Path("hawkeye-native-candidates.json"))
    p.add_argument("--reviews", type=Path, help="Genuine independently supplied, fingerprint-bound review records")
    p.add_argument("--stage", action="store_true", help="Stage previously reviewed candidates; no immediate publication")
    p.add_argument("--register", action="store_true", help="Privately register a fully reviewed future pair for autonomous scheduling")
    p.add_argument("--validate-manifest", type=Path, help="Offline validation report for a launchlayer-hawkeye-package-v1 manifest; never calls AWS or publishes")
    p.add_argument("--media-root", type=Path, help="Optional root directory for local media files during --validate-manifest")
    p.add_argument("--ingest-s3-manifest", type=str, help="S3 key of an uploaded package manifest to ingest via hawkeye_ingest_s3_package")
    p.add_argument("--manifest-version", type=str, help="Exact S3 VersionId required with --ingest-s3-manifest")
    args = p.parse_args(argv)

    modes = (args.prepare, args.stage, args.register, bool(args.validate_manifest), bool(args.ingest_s3_manifest))
    if sum(modes) > 1:
        p.error("choose one of prepare, register, stage, validate-manifest, or ingest-s3-manifest")

    if args.validate_manifest:
        data = load_package_manifest(args.validate_manifest)
        media_root = args.media_root if args.media_root is not None else args.validate_manifest.parent
        report = validate_package_readiness(data, media_root=media_root, now=datetime.now(IST))
        print(json.dumps(report, indent=2, ensure_ascii=False))
        if not report["ready"]:
            raise SystemExit(1)
        return

    if args.ingest_s3_manifest:
        if not args.manifest_version or args.manifest_version == "null":
            p.error("--manifest-version is required with --ingest-s3-manifest")
        if not args.ingest_s3_manifest.startswith(PREFIX) or ".." in Path(args.ingest_s3_manifest).parts:
            raise ValueError("manifest key must reside under " + PREFIX)
        session = aws()
        preflight(session, require_autonomy=False)
        event = {
            "action": "hawkeye_ingest_s3_package",
            "day": datetime.now(IST).date().isoformat(),
            "manifest_key": args.ingest_s3_manifest,
            "manifest_version_id": args.manifest_version,
        }
        result = session.client("lambda").invoke(
            FunctionName=FUNCTION,
            InvocationType="RequestResponse",
            Payload=json.dumps(event).encode(),
        )
        out = json.loads(result["Payload"].read())
        if result.get("FunctionError") or out.get("status") not in (
            "SCHEDULED",
            "ALREADY_SCHEDULED",
            "INGESTED",
            "REGISTERED",
            "ALREADY_REGISTERED",
            "STAGED",
        ):
            raise RuntimeError("S3 package not ingested: " + str(out.get("reason", out.get("status"))))
        print(json.dumps(out))
        return

    if args.register:
        if not args.reviews:
            p.error("--reviews is required")
        assets = approved(json.loads(args.candidate.read_text(encoding="utf-8")), json.loads(args.reviews.read_text(encoding="utf-8")))
        if any(datetime.fromisoformat(a["native_payload"]["publish_at"]) <= datetime.now(IST) for a in assets):
            raise ValueError("campaign contains elapsed slots; no catch-up")
        out = register_reviewed_native(assets, os.environ.get("FRIDAY_OWNER_ID_TOKEN", ""))
        print(json.dumps({"status": out["status"], "count": out.get("count"), "verified_objects": out.get("verified_objects"), "publication_authorized": False}))
        return

    if args.stage:
        if not args.reviews:
            p.error("--reviews is required")
        assets = approved(json.loads(args.candidate.read_text(encoding="utf-8")), json.loads(args.reviews.read_text(encoding="utf-8")))
        if any(datetime.fromisoformat(a["native_payload"]["publish_at"]) <= datetime.now(IST) for a in assets):
            raise ValueError("campaign contains elapsed slots; no catch-up")
        session = aws()
        preflight(session, require_autonomy=False)
        event = {"action": "hawkeye_stage_native_campaign", "day": datetime.now(IST).date().isoformat(), "assets": assets, "assets_sha256": digest(assets)}
        result = session.client("lambda").invoke(FunctionName=FUNCTION, InvocationType="RequestResponse", Payload=json.dumps(event).encode())
        out = json.loads(result["Payload"].read())
        if result.get("FunctionError") or out.get("status") != "STAGED":
            raise RuntimeError("native campaign not staged: " + str(out.get("reason", out.get("status"))))
        print(json.dumps(out))
        return

    if not args.pack:
        p.error("--pack required for validation or preparation")
    pack = load_pack(args.pack)
    print(json.dumps({"validated_items": len(pack), "platform_slots": len(pack) * 2, "native_only": True, "publication_authorized": False}))
    if args.prepare:
        if args.candidate.exists():
            raise ValueError("candidate exists; do not replace previously reviewed fingerprints")
        session = aws()
        s3 = preflight(session)
        if any(datetime.fromisoformat(item["publish_at_ist"]) <= datetime.now(IST) for item, _ in pack):
            raise ValueError("elapsed slot")
        out = prepare(pack, s3)
        with args.candidate.open("x", encoding="utf-8") as f:
            json.dump(out, f, indent=2, ensure_ascii=False)
        print("Private media prepared; review file required before staging.")


if __name__ == "__main__":
    main()
