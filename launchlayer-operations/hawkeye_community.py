"""Hawkeye's native YouTube community-comment adapter.

No discovery, approvals, default sends, browser fallback or Instagram writes.
Use one authoritative private SQLite ledger, never independently writable copies.
The orchestrator MUST finish a durable shared reservation checkpoint before calling
the provider when running against a materialized/synchronized ledger.
"""
import argparse
import json
import os
import re
import hashlib
import sys
from urllib.parse import urlencode, urlsplit, parse_qs
from urllib.request import Request, build_opener, HTTPRedirectHandler
from community_engagement import Ledger, canonical_target, normalize, candidate

BRAND = "@launch-layer-tech-updates"
CHANNEL = "UCOafZATka7QRig0GFKX9n6w"  # existing Hawkeye channel constant
SCOPE = "https://www.googleapis.com/auth/youtube.force-ssl"
TOKEN_URL = "https://oauth2.googleapis.com/token"
BASE = "https://www.googleapis.com/youtube/v3/"
SSM_PATH = "/launchlayer/youtube/oauth"

class Blocked(Exception):
    """Expected safe stop. Never embed credential or raw provider content."""

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

def http_json(url, headers, body=None):
    """Bounded official HTTPS requests only, no redirects, no retry, no error body."""
    p = urlsplit(url)
    if p.scheme != "https" or p.hostname not in ("www.googleapis.com", "oauth2.googleapis.com"):
        raise Blocked("UNSUPPORTED_ENDPOINT")
    if p.hostname == "oauth2.googleapis.com" and url != TOKEN_URL:
        raise Blocked("UNSUPPORTED_ENDPOINT")
    if p.hostname == "www.googleapis.com" and p.path not in (
            "/youtube/v3/channels", "/youtube/v3/videos", "/youtube/v3/commentThreads",
            "/youtube/v3/comments"):
        raise Blocked("UNSUPPORTED_ENDPOINT")
    try:
        with build_opener(NoRedirect()).open(Request(url, data=body, headers=headers), timeout=15) as response:
            raw = response.read(500001)
        if len(raw) > 500000:
            raise Blocked("PROVIDER_RESPONSE_TOO_LARGE")
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise Blocked("INVALID_PROVIDER_RESPONSE")
        return data
    except Blocked:
        raise
    except Exception:
        raise Blocked("PROVIDER_REQUEST_FAILED") from None

def existing_config():
    """Read only the existing secure credential; never log or modify it."""
    try:
        import boto3
        p = boto3.client("ssm", region_name="ap-south-1").get_parameter(Name=SSM_PATH, WithDecryption=True)["Parameter"]
        if p["Type"] != "SecureString":
            raise Blocked("SECURESTRING_REQUIRED")
        cfg = json.loads(p["Value"])
        if not isinstance(cfg, dict):
            raise Blocked("INVALID_OAUTH_CONFIGURATION")
        return cfg
    except Blocked:
        raise
    except Exception:
        raise Blocked("EXISTING_SSM_CREDENTIAL_UNAVAILABLE") from None

class YouTube:
    def __init__(self, cfg, http=http_json):
        self.cfg = cfg
        self.http = http
        self.headers = None

    def authorize(self):
        scopes = set(str(self.cfg.get("scope", "")).split()) | set(self.cfg.get("scopes") or [])
        if SCOPE not in scopes:
            raise Blocked("COMMENT_SCOPE_NOT_CONFIGURED")
        if any(not isinstance(self.cfg.get(k), str) or not self.cfg[k] for k in ("client_id", "client_secret", "refresh_token")):
            raise Blocked("OAUTH_CONFIGURATION_INCOMPLETE")
        token_data = self.http(TOKEN_URL, {"Content-Type": "application/x-www-form-urlencoded"},
            urlencode({k:self.cfg[k] for k in ("client_id", "client_secret", "refresh_token")} |
                      {"grant_type":"refresh_token"}).encode())
        token = token_data.get("access_token")
        # A configured scope is not proof of an actual grant.
        if not isinstance(token, str) or not token or SCOPE not in str(token_data.get("scope", "")).split():
            raise Blocked("COMMENT_SCOPE_NOT_PROVIDER_VERIFIED")
        self.headers = {"Authorization":"Bearer "+token, "Accept":"application/json"}
        data = self.get("channels", part="id", mine="true")
        if [i.get("id") for i in data.get("items", [])] != [CHANNEL]:
            self.headers = None
            raise Blocked("WRONG_BRAND_CHANNEL")
        return {"status":"VERIFIED_BRAND_AND_SCOPE", "channel_id":CHANNEL}

    def get(self, resource, **query):
        if self.headers is None:
            raise Blocked("AUTHORIZATION_REQUIRED")
        return self.http(BASE+resource+"?"+urlencode(query), self.headers)

    def check_target(self, payload):
        if payload["platform"] != "youtube" or payload["account"].casefold() != BRAND:
            raise Blocked("UNSUPPORTED_PLATFORM_OR_ACCOUNT")
        vid = parse_qs(urlsplit(canonical_target("youtube", payload["target_url"])).query)["v"][0]
        items = self.get("videos", part="snippet,status", id=vid).get("items", [])
        if len(items) != 1 or items[0].get("id") != vid:
            raise Blocked("NATIVE_TARGET_UNAVAILABLE")
        snippet, status = items[0].get("snippet", {}), items[0].get("status", {})
        if status.get("privacyStatus") != "public" or not snippet.get("channelId") or snippet.get("channelId") == CHANNEL:
            raise Blocked("TARGET_NOT_ELIGIBLE_PUBLIC_THIRD_PARTY_VIDEO")
        if normalize(snippet.get("title", "")) != normalize(payload["title"]):
            raise Blocked("TARGET_TITLE_CHANGED_OR_UNVERIFIED")
        # Confirm comments can be listed; inspect recent pages for any existing
        # contribution from this brand. Earlier sends are governed by the ledger.
        page = None
        for _ in range(2):
            q = {"part":"snippet","videoId":vid,"maxResults":"100","order":"time","textFormat":"plainText"}
            if page:
                q["pageToken"] = page
            data = self.get("commentThreads", **q)
            if not isinstance(data.get("items"), list):
                raise Blocked("COMMENTS_UNAVAILABLE")
            for thread in data["items"]:
                comment = thread.get("snippet", {}).get("topLevelComment", {}).get("snippet", {})
                if comment.get("authorChannelId", {}).get("value") == CHANNEL:
                    raise Blocked("BRAND_COMMENT_ALREADY_PRESENT")
            page = data.get("nextPageToken")
            if not page:
                return vid
        # Do not proceed when bounded duplicate review was incomplete.
        raise Blocked("DUPLICATE_REVIEW_INCOMPLETE")

    def matches(self, obj, video, text, expected_id=None, *, allow_display=False):
        s = obj.get("snippet", {})
        return (isinstance(obj.get("id"), str) and
                bool(re.fullmatch(r"[A-Za-z0-9_-]{5,200}", obj["id"])) and
                (expected_id is None or expected_id == obj["id"]) and
                s.get("videoId") == video and
                s.get("authorChannelId", {}).get("value") == CHANNEL and
                (s.get("textOriginal") == text or (allow_display and
                    "textOriginal" not in s and s.get("textDisplay") == text)) and
                not s.get("parentId"))

    def submit_once(self, vid, text):
        if self.headers is None:
            raise Blocked("AUTHORIZATION_REQUIRED")
        res = self.http(BASE+"commentThreads?part=snippet",
            self.headers | {"Content-Type":"application/json"},
            json.dumps({"snippet":{"videoId":vid,"topLevelComment":{"snippet":{"textOriginal":text}}}},
                ensure_ascii=False).encode())
        obj = res.get("snippet", {}).get("topLevelComment", {})
        if not self.matches(obj, vid, text):
            raise Blocked("INSERT_RECEIPT_UNVERIFIED")
        cid = obj["id"]
        readback = self.get("comments", part="snippet", id=cid, textFormat="plainText").get("items", [])
        if len(readback) != 1 or not self.matches(readback[0], vid, text, cid, allow_display=True):
            raise Blocked("COMMENT_READBACK_UNVERIFIED")
        moderation = readback[0].get("snippet", {}).get("moderationStatus")
        if moderation in ("heldForReview", "likelySpam", "rejected"):
            raise Blocked("COMMENT_NOT_PUBLICLY_CONFIRMED")
        return cid

def approved_payload(ledger, fp):
    rows = [r for r in ledger.list() if r["fingerprint"] == fp]
    if len(rows) != 1 or rows[0]["state"] != "approved":
        raise Blocked("EXACT_APPROVED_DRAFT_REQUIRED")
    row = rows[0]
    payload = {k: row[k] for k in ("platform","account","target_url","creator","title","evidence_url","evidence_note","evidence_status","text")}
    _, actual, _ = candidate(payload)
    if actual != fp:
        raise Blocked("APPROVAL_FINGERPRINT_MISMATCH")
    if payload["platform"] != "youtube" or payload["account"].casefold() != BRAND:
        raise Blocked("UNSUPPORTED_PLATFORM_OR_ACCOUNT")
    return payload

def preflight(ledger, fp, provider):
    payload = approved_payload(ledger, fp)
    provider.authorize()
    vid = provider.check_target(payload)
    return {"status":"READY_FOR_RESERVATION", "video_id":vid, "fingerprint":fp}

def publish(ledger, fp, provider, checkpoint):
    """Single writer only. checkpoint must commit durable shared reservation;
    no submit if checkpoint fails. No retry after any attempt or unknown result."""
    if not callable(checkpoint):
        raise Blocked("DURABLE_CHECKPOINT_REQUIRED")
    payload = approved_payload(ledger, fp)
    provider.authorize()
    vid = provider.check_target(payload)
    # SQLite's existing transaction enforces daily cap and creator uniqueness.
    try:
        reserved = ledger.reserve(fp)
    except ValueError:
        raise Blocked("RESERVATION_REJECTED") from None
    if reserved != payload:
        raise Blocked("RESERVATION_PAYLOAD_MISMATCH")
    # Fail closed if shared durable reservation cannot be established.
    if checkpoint() is not True:
        raise Blocked("DURABLE_RESERVATION_NOT_CONFIRMED")
    try:
        cid = provider.submit_once(vid, payload["text"])
    except Exception:
        # A timeout/invalid receipt AFTER insertion could already be a real comment.
        ledger.record(fp, "uncertain", "Native attempt outcome not verified; never auto-retry")
        if checkpoint() is not True:
            raise Blocked("OUTCOME_CHECKPOINT_FAILED_NO_RETRY")
        return {"status":"UNCERTAIN_NO_RETRY","fingerprint":fp}
    link = "https://www.youtube.com/watch?" + urlencode({"v":vid,"lc":cid})
    ledger.record(fp, "reported_posted",
        "Provider insert and authenticated exact author/video/text readback; public visibility not separately proven: "+link)
    if checkpoint() is not True:
        raise Blocked("OUTCOME_CHECKPOINT_FAILED_NO_RETRY")
    return {"status":"PROVIDER_CONFIRMED","comment_id":cid,"url":link,"public_visibility":"unverified_separately"}

def local_checkpoint(ledger):
    """SQLite FULL synchronous commits on one authoritative local database."""
    ledger.db.execute("PRAGMA synchronous=FULL")
    return True

class SharedCheckpoint:
    """Handshake with a trusted Library orchestrator; never auto-resume.
    The host must perform the actual CAS write and apply returned xattrs
    before acknowledging. Refuse mismatched identity/version/hash/phase.
    """
    def __init__(self, ledger, path, fp, *, inp=None, out=None):
        self.ledger, self.path, self.fp = ledger, path, fp
        self.inp = inp if inp is not None else sys.stdin
        self.out = out if out is not None else sys.stdout
        self.id, self.version = self.identity()
        if ledger.db.execute("PRAGMA journal_mode").fetchone()[0].lower() != "delete":
            raise Blocked("SHARED_LEDGER_REQUIRES_DELETE_JOURNAL")
        self.phase = 0
        if not self.id.startswith("libfile_") or self.version < 0:
            raise Blocked("INVALID_LIBRARY_IDENTITY")

    def identity(self):
        try:
            return (os.getxattr(self.path, "user.library-file-id").decode(),
                    int(os.getxattr(self.path, "user.library-file-version").decode()))
        except Exception:
            raise Blocked("LIBRARY_IDENTITY_UNAVAILABLE") from None

    def __call__(self):
        if self.phase >= 2 or self.identity() != (self.id, self.version):
            raise Blocked("LIBRARY_CHECKPOINT_STATE_CHANGED")
        self.ledger.db.execute("PRAGMA synchronous=FULL")
        with open(self.path,"rb") as f:
            sha = hashlib.file_digest(f,"sha256").hexdigest()
        phase = ("reservation","outcome")[self.phase]
        request = {"type":"LIBRARY_CAS_REQUIRED","phase":phase,"library_file_id":self.id,
                   "expected_current_version":self.version,"sha256":sha,"fingerprint":self.fp}
        print(json.dumps(request),file=self.out,flush=True)
        raw = self.inp.readline(8193)
        try:
            if not raw or len(raw)>8192:
                return False
            reply=json.loads(raw)
            expected={"type":"LIBRARY_CAS_COMMITTED","phase":phase,"library_file_id":self.id,
                      "current_version_number":self.version+1,"sha256":sha,"fingerprint":self.fp}
            if reply!=expected or self.identity()!=(self.id,self.version+1):
                return False
            with open(self.path,"rb") as f:
                if hashlib.file_digest(f,"sha256").hexdigest()!=sha:
                    return False
        except (OSError,ValueError,Blocked):
            return False
        self.version+=1
        self.phase+=1
        return True

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db", required=True)
    sub = p.add_subparsers(dest="action", required=True)
    sub.add_parser("check-auth")
    sub.add_parser("preflight").add_argument("fingerprint")
    execute = sub.add_parser("publish")
    execute.add_argument("fingerprint")
    shared = sub.add_parser("publish-shared")
    shared.add_argument("fingerprint")
    execute.add_argument("--authoritative-local-ledger", action="store_true",
        help="Only if this is the sole writable authoritative, non-synchronized SQLite database")
    a = p.parse_args()
    ledger = None
    try:
        if a.action == "publish":
            if not a.authoritative_local_ledger:
                raise Blocked("SOLE_AUTHORITATIVE_LOCAL_LEDGER_REQUIRED")
            # The deployed CLI cannot safely perform Library CAS itself. Never
            # use direct CLI publish against a materialized Library copy.
            if not hasattr(os, "getxattr"):
                raise Blocked("LOCAL_LEDGER_IDENTITY_CANNOT_BE_VERIFIED")
            if not os.path.isfile(a.db):
                raise Blocked("EXISTING_AUTHORITATIVE_LEDGER_REQUIRED")
            try:
                attrs = os.listxattr(a.db)
            except OSError:
                raise Blocked("LOCAL_LEDGER_IDENTITY_CANNOT_BE_VERIFIED") from None
            if "user.library-file-id" in attrs:
                raise Blocked("LIBRARY_CAS_CHECKPOINT_REQUIRED")
        if a.action == "publish-shared" and not os.path.isfile(a.db):
            raise Blocked("EXISTING_MATERIALIZED_LEDGER_REQUIRED")
        provider = YouTube(existing_config())
        if a.action == "check-auth":
            result = provider.authorize()
        else:
            if not os.path.isfile(a.db):
                raise Blocked("EXISTING_LEDGER_REQUIRED")
            ledger = Ledger(a.db)
            ledger.db.execute("PRAGMA synchronous=FULL")
            if a.action == "preflight":
                result=preflight(ledger,a.fingerprint,provider)
            elif a.action == "publish-shared":
                result=publish(ledger,a.fingerprint,provider,SharedCheckpoint(ledger,a.db,a.fingerprint))
            else:
                result=publish(ledger,a.fingerprint,provider,lambda:local_checkpoint(ledger))
        print(json.dumps(result))
    except Blocked as exc:
        print(json.dumps({"status":"BLOCKED", "reason":str(exc)}))
        return 2
    except Exception:
        print(json.dumps({"status":"BLOCKED", "reason":"SAFE_STOP_NO_RETRY"}))
        return 2
    finally:
        if ledger:
            ledger.close()
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
