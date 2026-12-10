#!/usr/bin/env python3
"""Owner-run helper: connect YouTube, Instagram, Gmail and Calendly to LaunchLayer.

Secrets travel only from hidden prompts, the downloaded Google client file or the
Google sign-in callback into AWS SSM Parameter Store (ap-south-1, SecureString).
They never appear on a command line, in printed output or in error messages.
The AWS CLI receives the secret through a 0600 file passed with
--cli-input-json; the file is overwritten and deleted straight after the call.

Usage (from the repository root, in your own terminal; Windows PowerShell: use `python` or `py -3`):
    python3 scripts/connect_credentials.py check
    python3 scripts/connect_credentials.py health   [--only youtube instagram gmail gmail-read calendly]
    python3 scripts/connect_credentials.py youtube   [--dry-run]
    python3 scripts/connect_credentials.py instagram [--dry-run]
    python3 scripts/connect_credentials.py gmail     [--dry-run]
    python3 scripts/connect_credentials.py calendly  [--dry-run]

Standard library only, plus the AWS CLI v2 for the AWS calls.
"""
import argparse
import base64
import getpass
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import warnings
import csv
import urllib.error
import urllib.request
import webbrowser
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

IS_WINDOWS = os.name == "nt"
REGION = "ap-south-1"
ACCOUNT = "197517025619"

YOUTUBE_PARAM = "/launchlayer/youtube/oauth"
YOUTUBE_LEGACY_PARAM = "/launchlayer/youtube/analytics-oauth"
INSTAGRAM_PARAM = "/launchlayer/instagram/access-token"
INSTAGRAM_META_PARAM = "/launchlayer/instagram/token-meta"
GMAIL_PARAM = "/launchlayer/gmail/send-oauth"
GMAIL_READ_PARAM = "/launchlayer/gmail/oauth"
CALENDLY_PARAM = "/launchlayer/calendly/read-token"
ALL_PARAMS = (YOUTUBE_PARAM, YOUTUBE_LEGACY_PARAM, INSTAGRAM_PARAM, INSTAGRAM_META_PARAM,
              GMAIL_PARAM, GMAIL_READ_PARAM, CALENDLY_PARAM)

GOOGLE_AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"
YOUTUBE_SCOPES = ("https://www.googleapis.com/auth/youtube.readonly",
                  "https://www.googleapis.com/auth/yt-analytics.readonly",
                  "https://www.googleapis.com/auth/youtube.upload",
                  "https://www.googleapis.com/auth/youtube.force-ssl")
GMAIL_SCOPES = ("https://www.googleapis.com/auth/gmail.send",
                "https://www.googleapis.com/auth/gmail.metadata")
YOUTUBE_CHANNEL = "UCOafZATka7QRig0GFKX9n6w"
GMAIL_MAILBOX = "admin@launchlayer.in"

IG_HOST = "https://graph.instagram.com/"
FB_HOST = "https://graph.facebook.com/"
IG_VERSION = "v25.0"
META_APP_ID = "1531294118923221"
META_CONFIG_ID = "2403935217111747"
# Least privilege for what LaunchLayer does: read profile/media, read insights, read/reply comments, publish Reels.
IG_REQUIRED = ("instagram_basic", "instagram_content_publish", "instagram_manage_insights", "instagram_manage_comments")
IG_TOLERATED = {
    "instagram_manage_messages": "Meta requires it in Unified Login configurations; LaunchLayer keeps DM replies OFF",
    "business_management": "only needed to refresh tokens through Meta's token management API",
    "pages_show_list": "needed only by the Page-based Facebook Login setup",
    "pages_read_engagement": "needed only by the Page-based Facebook Login setup",
    "public_profile": "granted to every Meta login",
}
IG_LOGIN_LABELS = {"instagram": "Instagram API with Instagram Login (graph.instagram.com)",
                   "unified": "Instagram API with Unified Login (graph.facebook.com, system-user token)",
                   "facebook": "Instagram API with Facebook Login (graph.facebook.com, Page-linked)"}
IG_ACTOR = "17841476097716229"
IG_USERNAME = "launchlayer.tech"
IG_LIFETIME_DAYS = 60
IG_WARN_DAYS = 14

CALENDLY_ME = "https://api.calendly.com/users/me"
CALENDLY_URL = "https://calendly.com/launchlayer-techh"
# api.calendly.com sits behind Cloudflare, which rejects urllib's default "Python-urllib/x.y"
# agent with 403 error 1010 before Calendly sees the token. Every request names itself instead.
USER_AGENT = "LaunchLayer-FRIDAY/1.0 (+https://shreyo-ghosh.github.io/launchlayer-sales-engine/)"

YT_ANALYTICS = "https://youtubeanalytics.googleapis.com/v2/reports?"
ALLOWED_URLS = (GOOGLE_TOKEN, "https://www.googleapis.com/youtube/v3/", YT_ANALYTICS,
                "https://gmail.googleapis.com/gmail/v1/users/me/profile", IG_HOST, FB_HOST, "https://api.calendly.com/")
SECRET_NAMES = frozenset((YOUTUBE_PARAM, INSTAGRAM_PARAM, GMAIL_PARAM, GMAIL_READ_PARAM, CALENDLY_PARAM))
CALLBACK_TIMEOUT = 420

# Shapes of well-known credential strings, redacted even if never registered.
SECRET_PATTERNS = (
    re.compile(r"ya29\.[0-9A-Za-z._-]+"),
    re.compile(r"1//[0-9A-Za-z._-]+"),
    re.compile(r"GOCSPX-[0-9A-Za-z_-]+"),
    re.compile(r"\b(?:IG|EAA)[0-9A-Za-z_-]{20,}"),
    re.compile(r"\beyJ[0-9A-Za-z._-]{20,}"),
    re.compile(r"(?i)((?:access_token|input_token|fb_exchange_token|refresh_token|client_secret|code|code_verifier)=)[^&\s\"']+"),
)


class Abort(Exception):
    """A plain-language stop. The message must never contain a secret."""


class Redactor:
    def __init__(self):
        self._values = set()

    def add(self, value):
        if isinstance(value, str) and len(value) >= 6:
            self._values.add(value)
        return value

    def __call__(self, text):
        text = str(text)
        for value in sorted(self._values, key=len, reverse=True):
            text = text.replace(value, "[redacted]")
        for pattern in SECRET_PATTERNS:
            text = pattern.sub(lambda m: (m.group(1) if m.groups() else "") + "[redacted]", text)
        return text


REDACT = Redactor()


def say(text=""):
    print(REDACT(text), flush=True)


# ---------------------------------------------------------------- HTTP

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def http_json(url, headers=None, form=None, timeout=15):
    """GET (or form POST) to an allowlisted API. Errors never carry the URL or body."""
    if not url.startswith(ALLOWED_URLS) or any(c.isspace() for c in url):
        raise Abort("Refusing to contact an unexpected address.")
    data = urlencode(form).encode() if form is not None else None
    head = {"Accept": "application/json", "User-Agent": USER_AGENT, **(headers or {})}
    if data is not None:
        head["Content-Type"] = "application/x-www-form-urlencoded"
    req = urllib.request.Request(url, data=data, headers=head)
    try:
        with urllib.request.build_opener(_NoRedirect()).open(req, timeout=timeout) as res:
            raw = res.read(1_000_001)
    except urllib.error.HTTPError as exc:
        raise HttpFailure(exc.code, **_error_info(exc)) from None
    except (urllib.error.URLError, OSError):
        raise Abort("Could not reach " + urlsplit(url).netloc + ". Check your internet connection" + proxy_hint() + " and try again.") from None
    if len(raw) > 1_000_000:
        raise Abort("The response from " + urlsplit(url).netloc + " was unexpectedly large.")
    try:
        return json.loads(raw)
    except ValueError:
        raise Abort("The response from " + urlsplit(url).netloc + " was not valid JSON.") from None


class HttpFailure(Exception):
    """An HTTP error. Carries only the status and short, pattern-checked identifiers, never a body.

    blocked: the Cloudflare 1xxx code (or True) when a network firewall answered instead of the API."""

    def __init__(self, status, error=None, code=None, blocked=None, title=None):
        super().__init__("HTTP " + str(status))
        self.status = status
        self.error = error
        self.code = code
        self.blocked = blocked
        self.title = title


def _error_info(exc):
    """Short identifiers from an error response: Google error word, Meta error code, Calendly title,
    or the Cloudflare block code. Nothing else from the body is kept."""
    info = {}
    try:
        mitigated = str(exc.headers.get("cf-mitigated", "") if exc.headers else "").lower()
        raw = exc.read(4096)
    except Exception:
        mitigated, raw = "", b""
    finally:
        try:
            exc.close()
        except Exception:
            pass
    try:
        body = json.loads(raw)
    except ValueError:
        body = None
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, str) and re.fullmatch(r"[a-z_]{1,40}", err):
            info["error"] = err
        elif isinstance(err, dict) and type(err.get("code")) is int:
            info["code"] = err["code"]
        title = body.get("title")
        if isinstance(title, str):
            edge = re.fullmatch(r"Error (1[0-9]{3}): [A-Za-z ]{1,40}", title)
            if edge or "cloudflare" in str(body.get("type", "")).lower():
                info["blocked"] = int(edge.group(1)) if edge else True
            elif re.fullmatch(r"[A-Za-z ]{1,40}", title):
                info["title"] = title
    elif exc.code == 403:
        edge = re.search(rb"error code: (1[0-9]{3})|Error(?:</span><span>| )(1[0-9]{3})", raw or b"")
        if edge:
            info["blocked"] = int(edge.group(1) or edge.group(2))
    if "blocked" not in info and exc.code == 403 and mitigated == "challenge":
        info["blocked"] = True
    return info


def proxy_hint():
    """Name the HTTPS proxy Python will use (environment or Windows settings), without credentials."""
    try:
        proxy = urllib.request.getproxies().get("https")
    except Exception:
        proxy = None
    try:
        host = urlsplit(proxy if "//" in proxy else "//" + proxy).hostname if proxy else None
    except ValueError:
        host = None
    return " (Python is using the HTTPS proxy %s)" % host if host else ""


def explain_http(exc, service):
    """One plain sentence for an HTTP failure. Never claims a token problem unless the service said so."""
    if exc.blocked:
        code = " %s" % exc.blocked if exc.blocked is not True else ""
        return ("%s's network firewall (Cloudflare%s) blocked this request before %s checked the token. "
                "This is not a token problem%s." % (service, code, service, proxy_hint()))
    if exc.status == 401 or exc.code == 190:
        return "%s says the token is invalid, expired or revoked (HTTP %d%s)." % (
            service, exc.status, ", code 190" if exc.code == 190 else "")
    if exc.status == 403 or exc.code in (10, 200, 3):
        return "%s accepted the token but refused this request: a permission or scope is missing (HTTP %d%s%s)." % (
            service, exc.status, ", code %d" % exc.code if exc.code else "", ", " + exc.title if exc.title else "")
    if exc.status == 429 or exc.code in (4, 17, 32, 613):
        return "%s is rate-limiting requests (HTTP %d). Wait a few minutes and retry." % (service, exc.status)
    if exc.status >= 500:
        return "%s had a server problem (HTTP %d). Retry later." % (service, exc.status)
    return "%s refused the request (HTTP %d%s)." % (service, exc.status, ", code %d" % exc.code if exc.code else "")


# ---------------------------------------------------------------- AWS CLI

def aws_fix():
    profile = ('  If you use a named profile, PowerShell:  $env:AWS_PROFILE = "<profile name>"' if IS_WINDOWS
               else "  If you use a named profile, run:  export AWS_PROFILE=<profile name>")
    return ("Your AWS command-line login is not working, so nothing can be stored yet.\n"
            "  Likely fix: sign in again, then rerun this check.\n"
            "    - If you use AWS IAM Identity Center (SSO):  aws configure sso   (first time)\n"
            "                                                aws sso login        (afterwards)\n"
            "    - If you use the AWS console sign-in:        aws login\n"
            "    - If you use access keys:                    aws configure   (create a new key in IAM;\n"
            "      'InvalidClientTokenId' means the saved key was deleted or deactivated)\n" + profile)


# ---------------------------------------------------------------- private temporary files

BROAD_PRINCIPALS = ("everyone", "builtin\\users", "authenticated users", "nt authority\\interactive",
                    "nt authority\\network", "domain users")


def _windows_user(run):
    """Return (account name, SID) of the current Windows user from `whoami`."""
    res = run(["whoami", "/user", "/fo", "csv", "/nh"], capture_output=True, encoding="utf-8",
              errors="replace", timeout=30, stdin=subprocess.DEVNULL)
    row = next(csv.reader([(res.stdout or "").strip().splitlines()[0]]), []) if res.returncode == 0 and (res.stdout or "").strip() else []
    if len(row) != 2 or not re.fullmatch(r"S-1-\d+(-\d+)+", row[1]):
        raise Abort("Could not identify your Windows account, so no temporary credential file was created.")
    return row[0], row[1]


def acl_is_private(listing):
    """True when an icacls listing shows exactly one access entry and no broad group."""
    low = (listing or "").lower()
    return low.count(":(") == 1 and not any(name in low for name in BROAD_PRINCIPALS)


def lock_down(path, is_dir, run=subprocess.run):
    """Make `path` readable by the current user only. Fails closed: raises Abort if that cannot be proven."""
    if IS_WINDOWS:
        _, sid = _windows_user(run)
        grant = "*%s:(OI)(CI)F" % sid if is_dir else "*%s:F" % sid
        res = run(["icacls", path, "/inheritance:r", "/grant:r", grant], capture_output=True, encoding="utf-8",
                  errors="replace", timeout=30, stdin=subprocess.DEVNULL)
        if res.returncode != 0:
            raise Abort("Could not restrict the temporary credential folder to your Windows account. Nothing was written.")
        res = run(["icacls", path], capture_output=True, encoding="utf-8", errors="replace", timeout=30,
                  stdin=subprocess.DEVNULL)
        if res.returncode != 0 or not acl_is_private(res.stdout):
            raise Abort("The temporary credential folder is not private to your Windows account. Nothing was written.")
        return
    os.chmod(path, 0o700 if is_dir else 0o600)
    st = os.stat(path)
    if st.st_mode & 0o077 or (hasattr(os, "geteuid") and st.st_uid != os.geteuid()):
        raise Abort("Could not make the temporary credential file private. Nothing was written.")


def shred(path, size):
    try:
        with open(path, "r+b") as f:
            f.write(b"\0" * max(size, 1))
            f.flush()
            os.fsync(f.fileno())
        os.unlink(path)
    except FileNotFoundError:
        pass


class Aws:
    def __init__(self, run=subprocess.run, which=shutil.which):
        self._run = run
        self._which = which

    def call(self, args, input_file=None):
        exe = self._which("aws")
        if not exe:
            raise Abort("The AWS CLI is not installed. Install it from https://aws.amazon.com/cli/ "
                        "(Windows: the MSI installer; Mac: brew install awscli).")
        cmd = [exe, *args, "--region", REGION, "--output", "json"]
        if input_file:
            cmd += ["--cli-input-json", "file://" + input_file]
        env = {**os.environ, "AWS_PAGER": ""}
        try:
            res = self._run(cmd, capture_output=True, encoding="utf-8", errors="replace", env=env,
                            timeout=60, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            raise Abort("The AWS CLI did not answer within 60 seconds. Check your internet connection.") from None
        if res.returncode != 0:
            raise AwsFailure(REDACT(res.stderr or ""))
        return json.loads(res.stdout or "{}")

    def identity(self):
        return self.call(["sts", "get-caller-identity"])

    def describe(self, names):
        out = self.call(["ssm", "describe-parameters", "--parameter-filters",
                         "Key=Name,Option=Equals,Values=" + ",".join(names)])
        return {p["Name"]: p for p in out.get("Parameters", [])}

    def get_plain(self, name):
        """Non-secret String parameters only. Never uses --with-decryption."""
        p = self.call(["ssm", "get-parameter", "--name", name])["Parameter"]
        return p["Value"] if p.get("Type") == "String" else None

    def get_secret(self, name):
        """Decrypt one of the five known credential parameters (health command only). None if absent."""
        if name not in SECRET_NAMES:
            raise Abort("Refusing to decrypt an unexpected parameter.")
        try:
            p = self.call(["ssm", "get-parameter", "--name", name, "--with-decryption"])["Parameter"]
        except AwsFailure as exc:
            if "ParameterNotFound" in str(exc):
                return None
            raise
        register_secret_text(p.get("Value"))
        return p

    def put(self, name, value, ptype, overwrite, description):
        """Write through a private (current-user-only) file so the value never reaches argv or the environment."""
        body = json.dumps({"Name": name, "Value": value, "Type": ptype, "Overwrite": bool(overwrite),
                           "Tier": "Standard", "Description": description}).encode()
        folder = tempfile.mkdtemp(prefix="ll-ssm-")
        path = os.path.join(folder, "input.json")
        try:
            lock_down(folder, True, self._run)
            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600))
            lock_down(path, False, self._run)
            with open(path, "r+b") as f:
                f.write(body)
                f.flush()
                os.fsync(f.fileno())
            return self.call(["ssm", "put-parameter"], input_file=path)
        finally:
            shred(path, len(body))
            shutil.rmtree(folder, ignore_errors=True)


def register_secret_text(value):
    """Teach the redactor a stored secret: the raw token, or the secret fields of a JSON credential."""
    if not isinstance(value, str):
        return
    REDACT.add(value.strip())
    try:
        data = json.loads(value)
    except ValueError:
        return
    if isinstance(data, dict):
        for key in ("client_secret", "refresh_token", "access_token"):
            if isinstance(data.get(key), str):
                REDACT.add(data[key])


class AwsFailure(Exception):
    pass


def explain_aws(text):
    t = text or ""
    if any(k in t for k in ("InvalidClientTokenId", "ExpiredToken", "UnrecognizedClientException",
                            "Unable to locate credentials", "Token has expired", "SSO session",
                            "sso", "SignatureDoesNotMatch", "could not be found")):
        return aws_fix()
    if "AccessDenied" in t or "not authorized" in t:
        return ("Your AWS login works but is not allowed to do this. Sign in with the LaunchLayer "
                "administrator profile (account " + ACCOUNT + ") and try again.")
    return "The AWS CLI reported an error: " + REDACT(t.strip().splitlines()[-1] if t.strip() else "unknown error")


# ---------------------------------------------------------------- prompts

class Io:
    def __init__(self, ask=input, hidden=getpass.getpass):
        self.ask = ask
        self.hidden = hidden

    def secret(self, prompt):
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            try:
                value = self.hidden(prompt).strip()
            except getpass.GetPassWarning:
                raise Abort("This terminal cannot hide what you type, so no secret was requested. "
                            "Run the helper in PowerShell, Windows Terminal, Terminal.app or the VS Code terminal.") from None
        REDACT.add(value)
        return value

    def confirm(self, prompt):
        return self.ask(prompt + " Type yes to continue: ").strip().lower() == "yes"


def redacted_shape(value):
    if isinstance(value, dict):
        public = {"scopes", "token_uri", "account", "channel_id", "schema", "api_host", "api_version",
                  "username", "user_id", "account_type", "stored_at", "expires_at", "expiry_source",
                  "renew_by", "token_type", "login", "created_at", "created_by", "ig_user_id", "app_id",
                  "config_id", "client_business_id", "never_expires", "data_access_expires_at"}
        return {k: (v if k in public else "<redacted, %d characters>" % len(str(v))) for k, v in value.items()}
    return "<redacted raw token, %d characters>" % len(value)


def store(aws, io, name, value, ptype, description, dry_run):
    shape = redacted_shape(json.loads(value) if value.startswith("{") else value)
    say("")
    say("Parameter: " + name)
    say("Type:      " + ptype + " (Standard tier, region " + REGION + ")")
    say("Value:     " + json.dumps(shape, indent=2))
    if dry_run:
        say("Dry run: nothing was written.")
        return False
    ident = aws_identity(aws)
    existing = aws.describe([name]).get(name)
    if existing:
        say("This replaces the existing version %s (last changed %s)." % (existing.get("Version"), existing.get("LastModifiedDate")))
    if not io.confirm("Store this in AWS account " + ident["Account"] + "?"):
        say("Not stored.")
        return False
    out = aws.put(name, value, ptype, bool(existing), description)
    say("Stored %s (version %s)." % (name, out.get("Version")))
    return True


def aws_identity(aws):
    try:
        ident = aws.identity()
    except AwsFailure as exc:
        raise Abort(explain_aws(str(exc))) from None
    if ident.get("Account") != ACCOUNT:
        raise Abort("You are signed in to AWS account %s, not the LaunchLayer account %s. Nothing stored."
                    % (ident.get("Account"), ACCOUNT))
    if ident.get("Arn", "").endswith(":root"):
        raise Abort("You are signed in as the AWS root user. Sign in with your administrator user instead.")
    return ident


# ---------------------------------------------------------------- check

def cmd_check(args, aws, io, now):
    try:
        ident = aws.identity()
    except AwsFailure as exc:
        say(explain_aws(str(exc)))
        return 2
    except Abort as exc:
        say(str(exc))
        return 2
    say("AWS login OK: account %s, %s" % (ident.get("Account"), ident.get("Arn")))
    if ident.get("Account") != ACCOUNT:
        say("Warning: this is not the LaunchLayer account " + ACCOUNT + ". Switch profile before storing anything.")
    try:
        found = aws.describe(list(ALL_PARAMS))
    except AwsFailure as exc:
        say(explain_aws(str(exc)))
        return 2
    say("")
    say("Stored credentials in %s (names only, values are never read):" % REGION)
    for name in ALL_PARAMS:
        p = found.get(name)
        if p:
            say("  [present] %-40s %-12s version %s, changed %s" % (name, p.get("Type"), p.get("Version"), p.get("LastModifiedDate")))
        else:
            say("  [missing] " + name)
    if found.get(YOUTUBE_LEGACY_PARAM) and not found.get(YOUTUBE_PARAM):
        say("Note: only the old YouTube analytics name exists. Run the youtube step to create " + YOUTUBE_PARAM + ".")
    say("")
    say("To test the stored logins against YouTube, Instagram, Gmail and Calendly (read-only), run the health command.")
    if found.get(INSTAGRAM_META_PARAM):
        try:
            meta = json.loads(aws.get_plain(INSTAGRAM_META_PARAM) or "null")
            say(instagram_expiry_line(meta, now))
        except (AwsFailure, ValueError, TypeError, KeyError):
            say("Instagram token expiry: unknown (could not read " + INSTAGRAM_META_PARAM + ").")
    elif found.get(INSTAGRAM_PARAM):
        say("Instagram token expiry: unknown. Rerun the instagram step to record it.")
    return 0


def instagram_expiry_status(meta, now):
    """Return (PASS|INFO|WARN|FAIL, plain sentence) from the non-secret token-meta record.
    Expiry depends on how the token was issued; nothing here assumes 60 days."""
    if meta.get("never_expires") is True:
        text = "does not expire (%s)." % ("Meta reports no expiry" if meta.get("expiry_source") == "debug_token"
                                          else "the Meta configuration says 'never'")
        data_access = _parse_time(meta.get("data_access_expires_at"))
        if data_access and (data_access - now).total_seconds() < IG_WARN_DAYS * 86400:
            return "WARN", text + " Data access ends %s: reconnect before then." % data_access.date()
        return "PASS", text
    if not meta.get("expires_at"):
        return "WARN", ("unknown: check the token expiration shown in the Meta configuration preview, then rerun "
                        "the instagram step to record it.")
    expires = datetime.fromisoformat(str(meta["expires_at"]).replace("Z", "+00:00"))
    days = (expires - now).total_seconds() / 86400
    estimated = meta.get("expiry_source") == "estimated"
    if days < 0:
        return "FAIL", "token EXPIRED on %s. Generate a new one and rerun the instagram step." % expires.date()
    text = "expires %s (%d days left%s)." % (expires.date(), int(days), ", estimated" if estimated else "")
    if days < IG_WARN_DAYS:
        return "WARN", text + " Renew now: rerun the instagram step."
    return ("INFO" if estimated else "PASS"), text


def instagram_expiry_line(meta, now):
    status, text = instagram_expiry_status(meta, now)
    if status == "FAIL":
        return "WARNING: Instagram " + text
    if status == "WARN":
        return "WARNING: Instagram token expiry " + text if text.startswith("unknown") else "WARNING: Instagram token " + text
    return "Instagram token " + text


# ---------------------------------------------------------------- Google OAuth

def pkce_pair():
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode().rstrip("=")
    return verifier, challenge


def load_client(path_text):
    text = path_text.strip()
    if text.startswith("& "):  # PowerShell prefixes dragged paths with "& "
        text = text[2:].strip()
    path = Path(text.strip("'\"")).expanduser()
    if not path.is_file():
        raise Abort("No file at that path. Drag the downloaded JSON file into the terminal window, then press Enter.")
    mode = path.stat().st_mode
    if not IS_WINDOWS and mode & (stat.S_IRGRP | stat.S_IROTH):
        say("Tip: other users on this Mac can read that file. Run:  chmod 600 " + str(path))
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        raise Abort("That file is not a Google OAuth client JSON file.") from None
    client = data.get("installed") if isinstance(data, dict) else None
    if not isinstance(client, dict):
        raise Abort("That client is not a Desktop app client. In Google Cloud > Credentials, create an "
                    "OAuth client ID of type 'Desktop app' and download its JSON.")
    if not all(isinstance(client.get(k), str) and client[k] for k in ("client_id", "client_secret")):
        raise Abort("The client file is missing its ID or secret. Download it again from Google Cloud.")
    if client.get("token_uri", GOOGLE_TOKEN) != GOOGLE_TOKEN:
        raise Abort("The client file points to an unexpected token address.")
    REDACT.add(client["client_secret"])
    return {"client_id": client["client_id"], "client_secret": client["client_secret"]}


def auth_url(client_id, redirect, scopes, state, challenge, login_hint=None):
    params = {"client_id": client_id, "redirect_uri": redirect, "response_type": "code",
              "scope": " ".join(scopes), "state": state, "code_challenge": challenge,
              "code_challenge_method": "S256", "access_type": "offline", "prompt": "consent",
              "include_granted_scopes": "false"}
    if login_hint:
        params["login_hint"] = login_hint
    return GOOGLE_AUTH + "?" + urlencode(params)


def make_callback_server(state):
    result = {}

    class Callback(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            url = urlsplit(self.path)
            params = parse_qs(url.query)
            got = (params.get("state") or [""])[0]
            if url.path != "/" or not hmac.compare_digest(got.encode(), state.encode()):
                self.send_response(400)
                self.end_headers()
                self.wfile.write(b"Unexpected request. Return to the terminal.")
                return
            if params.get("error"):
                result["error"] = re.sub(r"[^a-z_]", "", params["error"][0])[:40]
            else:
                result["code"] = (params.get("code") or [None])[0]
                REDACT.add(result["code"])
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"Done. You can close this tab and return to the terminal.")

    server = HTTPServer(("127.0.0.1", 0), Callback)
    return server, result


def google_consent(client, scopes, login_hint=None, open_browser=webbrowser.open, timeout=CALLBACK_TIMEOUT):
    state = secrets.token_urlsafe(32)
    verifier, challenge = pkce_pair()
    REDACT.add(verifier)
    server, result = make_callback_server(state)
    with server:
        redirect = "http://127.0.0.1:%d/" % server.server_port
        url = auth_url(client["client_id"], redirect, scopes, state, challenge, login_hint)
        say("Opening Google sign-in in your browser. If it does not open, copy this address into the browser:")
        say(url)
        open_browser(url)
        server.timeout = 1
        deadline = time.monotonic() + timeout
        while not result and time.monotonic() < deadline:
            server.handle_request()
    if result.get("error"):
        raise Abort("Google sign-in was not completed (" + result["error"] + "). Nothing stored.")
    if not result.get("code"):
        raise Abort("Sign-in timed out or was cancelled. Nothing stored.")
    try:
        token = http_json(GOOGLE_TOKEN, form={"client_id": client["client_id"], "client_secret": client["client_secret"],
                                              "code": result["code"], "code_verifier": verifier,
                                              "redirect_uri": redirect, "grant_type": "authorization_code"})
    except HttpFailure as exc:
        raise Abort("Google rejected the sign-in code (HTTP %d). Run the step again." % exc.status) from None
    for k in ("access_token", "refresh_token", "id_token"):
        REDACT.add(token.get(k))
    return token


def verify_scopes(granted, expected):
    got = set(str(granted or "").split())
    missing = [s.rsplit("/", 1)[-1] for s in expected if s not in got]
    extra = sorted(s.rsplit("/", 1)[-1] for s in got - set(expected))
    if missing:
        raise Abort("Google did not grant: " + ", ".join(missing) + ". On the consent screen, tick every "
                    "checkbox, then run the step again. Nothing stored.")
    if extra:
        raise Abort("Google granted extra permissions (" + ", ".join(extra) + "). Remove this app's access at "
                    "https://myaccount.google.com/permissions and run the step again. Nothing stored.")


def google_credential(client, token, scopes, **extra):
    if not token.get("refresh_token"):
        raise Abort("Google did not return a long-term authorization. Remove this app at "
                    "https://myaccount.google.com/permissions, then run the step again. Nothing stored.")
    verify_scopes(token.get("scope"), scopes)
    # Prove the stored refresh token works exactly as the Lambdas will use it.
    try:
        again = http_json(GOOGLE_TOKEN, form={"client_id": client["client_id"], "client_secret": client["client_secret"],
                                              "refresh_token": token["refresh_token"], "grant_type": "refresh_token"})
    except HttpFailure as exc:
        raise Abort("The new authorization could not be refreshed (HTTP %d). Nothing stored." % exc.status) from None
    REDACT.add(again.get("access_token"))
    verify_scopes(again.get("scope"), scopes)
    return {"client_id": client["client_id"], "client_secret": client["client_secret"],
            "refresh_token": token["refresh_token"], "token_uri": GOOGLE_TOKEN, "scopes": list(scopes), **extra}


def bearer(token):
    return {"Authorization": "Bearer " + token}


def cmd_youtube(args, aws, io, now, open_browser=webbrowser.open):
    say("YouTube: sign in with the Google account that owns the LaunchLayer YouTube channel.")
    say("Approve all four permissions (view, analytics, upload, manage comments).")
    client = load_client(io.ask("Path to the downloaded Desktop-app client JSON (drag the file here): "))
    token = google_consent(client, YOUTUBE_SCOPES, open_browser=open_browser)
    verify_scopes(token.get("scope"), YOUTUBE_SCOPES)
    try:
        items = http_json("https://www.googleapis.com/youtube/v3/channels?part=snippet&mine=true",
                          bearer(token["access_token"])).get("items") or []
    except HttpFailure as exc:
        raise Abort("Could not read the YouTube channel (HTTP %d). Is the YouTube Data API enabled? Nothing stored." % exc.status) from None
    if len(items) != 1:
        raise Abort("That Google account has %d YouTube channels selected; choose the LaunchLayer channel. Nothing stored." % len(items))
    title = re.sub(r"[\x00-\x1f]", "", str((items[0].get("snippet") or {}).get("title", "")))[:80]
    say("Signed in to channel: %s (%s)" % (title, items[0].get("id")))
    if items[0].get("id") != YOUTUBE_CHANNEL:
        raise Abort("That is not the LaunchLayer channel (" + YOUTUBE_CHANNEL + "). Nothing stored.")
    cred = google_credential(client, token, YOUTUBE_SCOPES, channel_id=YOUTUBE_CHANNEL,
                             created_at=now.isoformat(timespec="seconds"), created_by="connect_credentials.py")
    store(aws, io, YOUTUBE_PARAM, json.dumps(cred), "SecureString",
          "LaunchLayer YouTube OAuth (readonly, analytics, upload, force-ssl)", args.dry_run)
    return 0


def cmd_gmail(args, aws, io, now, open_browser=webbrowser.open):
    say("Gmail: sign in as " + GMAIL_MAILBOX + " (not your personal Gmail).")
    say("Approve 'send email on your behalf' and 'view your email message metadata'.")
    client = load_client(io.ask("Path to the downloaded Desktop-app client JSON (drag the file here): "))
    token = google_consent(client, GMAIL_SCOPES, login_hint=GMAIL_MAILBOX, open_browser=open_browser)
    verify_scopes(token.get("scope"), GMAIL_SCOPES)
    try:
        profile = http_json("https://gmail.googleapis.com/gmail/v1/users/me/profile", bearer(token["access_token"]))
    except HttpFailure as exc:
        raise Abort("Could not read the Gmail profile (HTTP %d). Is the Gmail API enabled in the Google Cloud project? Nothing stored." % exc.status) from None
    address = str(profile.get("emailAddress", "")).lower()
    if address != GMAIL_MAILBOX:
        domain = address.rsplit("@", 1)[-1] if "@" in address else "unknown"
        raise Abort("You signed in with an account at " + domain + ", not " + GMAIL_MAILBOX +
                    ". Run the step again and pick " + GMAIL_MAILBOX + ". Nothing stored.")
    say("Signed in as " + GMAIL_MAILBOX + ".")
    cred = google_credential(client, token, GMAIL_SCOPES, account=GMAIL_MAILBOX,
                             created_at=now.isoformat(timespec="seconds"), created_by="connect_credentials.py")
    store(aws, io, GMAIL_PARAM, json.dumps(cred), "SecureString",
          "LaunchLayer Gmail send+metadata OAuth for " + GMAIL_MAILBOX, args.dry_run)
    return 0


# ---------------------------------------------------------------- Instagram

def token_ok(value):
    return 20 <= len(value) <= 4096 and not any(c.isspace() for c in value)


def ig_get(host, token, path, params):
    return http_json(host + IG_VERSION + "/" + path + "?" + urlencode(params), bearer(token))


def instagram_me(token):
    try:
        me = ig_get(IG_HOST, token, "me", {"fields": "user_id,username,account_type"})
    except HttpFailure as exc:
        raise Abort("Instagram rejected this token: " + explain_http(exc, "Instagram") + " Nothing stored.") from None
    if isinstance(me.get("data"), list) and len(me["data"]) == 1 and isinstance(me["data"][0], dict):
        me = me["data"][0]
    return me


def discover_instagram(token):
    """Ask Meta which Instagram API setup accepts this token. The token's text is never used to decide.

    Returns {"login": "instagram"|"unified"|"facebook", ...}. Raises Abort with Meta's own answer."""
    failures = []
    try:
        me = ig_get(IG_HOST, token, "me", {"fields": "user_id,username,account_type"})
        if isinstance(me.get("data"), list) and len(me["data"]) == 1 and isinstance(me["data"][0], dict):
            me = me["data"][0]
        return {"login": "instagram", "me": me}
    except HttpFailure as exc:
        failures.append(exc)
    answered = []
    for login, path, fields, pick in (
            ("unified", "me/assigned_instagram_accounts", "id,username", lambda x: x),
            ("facebook", "me/accounts", "instagram_business_account{id,username}",
             lambda x: x.get("instagram_business_account"))):
        try:
            accounts = graph_list(token, path, fields, pick)
        except HttpFailure as exc:
            failures.append(exc)
            continue
        found = {"login": login, "accounts": accounts}
        if any(str(a.get("id")) == IG_ACTOR for a in accounts):
            return found
        answered.append(found)
    if answered:
        return answered[0]
    blocked = [f for f in failures if f.blocked]
    if blocked:
        raise Abort(explain_http(blocked[0], "Meta") + " Nothing stored.")
    busy = [f for f in failures if f.status >= 500 or f.status == 429 or f.code in (4, 17, 32, 613)]
    if busy:
        raise Abort("Meta could not check this token right now: " + explain_http(busy[0], "Meta") + " Nothing stored.")
    if all(f.code == 190 or f.status == 401 for f in failures):
        raise Abort("Meta did not accept this token on any Instagram API (invalid, expired or revoked: code 190). "
                    "Nothing stored.")
    raise Abort("Meta accepted the token on none of the Instagram APIs: " +
                explain_http(failures[-1], "Meta") + " Nothing stored.")


def graph_list(token, path, fields, pick, pages=4):
    """Instagram accounts from a paged graph.facebook.com list, following `after` cursors up to `pages` pages."""
    accounts, params = [], {"fields": fields, "limit": 100}
    for _ in range(pages):
        got = ig_get(FB_HOST, token, path, params)
        for row in got.get("data") or [] if isinstance(got, dict) else []:
            item = pick(row) if isinstance(row, dict) else None
            if isinstance(item, dict):
                accounts.append(item)
        after = ((got.get("paging") or {}).get("cursors") or {}).get("after") if isinstance(got, dict) else None
        if not isinstance(after, str) or not (got.get("paging") or {}).get("next") or not re.fullmatch(r"[A-Za-z0-9_=-]{1,200}", after):
            break
        params = {"fields": fields, "limit": 100, "after": after}
    return accounts


def meta_token_info(token, app_secret):
    """Meta's debug_token answer for this token, or None when Meta will not show it.

    debug_token needs an app token (app id|app secret) or an app developer's user token."""
    access = META_APP_ID + "|" + app_secret if app_secret else token
    REDACT.add(access)
    try:
        got = http_json(FB_HOST + IG_VERSION + "/debug_token?" + urlencode({"input_token": token}), bearer(access))
    except HttpFailure as exc:
        if app_secret:
            say("Meta did not accept the app secret for token details: " + explain_http(exc, "Meta") +
                " Check App settings > Basic > App secret for app " + META_APP_ID + ".")
        return None
    data = got.get("data") if isinstance(got, dict) else None
    return data if isinstance(data, dict) else None


def _epoch(value):
    return datetime.fromtimestamp(value, timezone.utc) if type(value) is int and value > 0 else None


def token_expiry_from_debug(info):
    """(expires_at datetime or None, never_expires bool, data_access_expires_at or None)."""
    expires = info.get("expires_at")
    return _epoch(expires), expires == 0, _epoch(info.get("data_access_expires_at"))


def scope_findings(scopes, granular=None):
    """(missing required permissions, unnecessary extra permissions with reasons)."""
    have = set(scopes)
    missing = [s for s in IG_REQUIRED if s not in have]
    extra = sorted(s for s in have if s not in IG_REQUIRED)
    if granular:
        for item in granular:
            if (isinstance(item, dict) and item.get("scope") in IG_REQUIRED and isinstance(item.get("target_ids"), list)
                    and IG_ACTOR not in [str(t) for t in item["target_ids"]] and item["scope"] not in missing):
                missing.append(item["scope"] + " (not granted for @" + IG_USERNAME + ")")
    return missing, [(s, IG_TOLERATED.get(s, "not used by LaunchLayer; remove it from the configuration")) for s in extra]


def ig_graph_probes(token, now):
    """Read-only permission tests on graph.facebook.com. {permission: True|False|None(untested)}."""
    found = {}

    def get(path, params):
        return ig_get(FB_HOST, token, path, params)

    def test(name, call):
        try:
            call()
            found[name] = True
        except SkipProbe:
            found[name] = None
        except HttpFailure as exc:
            if exc.blocked:
                found[name] = None
            elif exc.status == 401 or exc.code == 190:
                raise
            elif exc.status == 403 or exc.code in (10, 200, 3):
                found[name] = False
            else:
                found[name] = None
    since, until = int((now - timedelta(days=7)).timestamp()), int(now.timestamp())
    test("instagram_basic", lambda: get(IG_ACTOR, {"fields": "id,username"}))
    test("instagram_manage_insights", lambda: get(IG_ACTOR + "/insights", {"metric": "reach", "period": "day",
                                                                          "metric_type": "total_value", "since": since, "until": until}))

    def comments():
        media = get(IG_ACTOR + "/media", {"fields": "id", "limit": 1}).get("data") or []
        if not media or not re.fullmatch(r"[0-9]{1,30}", str(media[0].get("id", ""))):
            raise SkipProbe()
        get(str(media[0]["id"]) + "/comments", {"fields": "id", "limit": 1})
    test("instagram_manage_comments", comments)
    test("instagram_content_publish", lambda: get(IG_ACTOR + "/content_publishing_limit", {"fields": "quota_usage"}))
    return found


def ask_configured_expiry(io, now):
    """Expiry as the owner reads it from the configuration preview. (expires_at or None, never, source)."""
    say("Meta did not show this token's expiry to the helper. In the Meta dashboard open Use cases > Manage messaging")
    say("& content on Instagram > API setup with Unified login > Configure your app, open configuration " + META_CONFIG_ID)
    say("and read 'Token expiration' in its preview.")
    answer = io.ask("Token expiration from the preview: type never, a number of days, or press Enter if unsure: ").strip().lower()
    if answer == "never":
        return None, True, "owner_configuration"
    if re.fullmatch(r"[0-9]{1,3}", answer) and 0 < int(answer) <= 365:
        return now + timedelta(days=int(answer)), False, "owner_configuration"
    return None, False, "unknown"


def connect_graph_instagram(args, aws, io, now, token, found):
    """Unified Login (system-user token) or Page-based Facebook Login: store a JSON credential."""
    login = found["login"]
    accounts = found.get("accounts") or []
    mine = [a for a in accounts if str(a.get("id")) == IG_ACTOR]
    if not mine:
        raise Abort("This token can reach %d Instagram account(s), but not @%s (%s). In the Meta login, select the "
                    "LaunchLayer business portfolio and @%s. Nothing stored." % (len(accounts), IG_USERNAME, IG_ACTOR, IG_USERNAME))
    try:
        ident = ig_get(FB_HOST, token, IG_ACTOR, {"fields": "id,username"})
    except HttpFailure as exc:
        raise Abort("Meta listed @%s but refused to read it: %s Nothing stored." % (IG_USERNAME, explain_http(exc, "Meta"))) from None
    if str(ident.get("id")) != IG_ACTOR or str(ident.get("username", "")).casefold() != IG_USERNAME:
        raise Abort("The Instagram account id %s is not @%s. Nothing stored." % (IG_ACTOR, IG_USERNAME))
    say("Token type: " + IG_LOGIN_LABELS[login] + ".")
    say("Account: @%s (id %s)." % (IG_USERNAME, IG_ACTOR))
    business = None
    if login == "unified":
        try:
            got = str(ig_get(FB_HOST, token, "me", {"fields": "client_business_id"}).get("client_business_id", ""))
            business = got if re.fullmatch(r"[0-9]{1,30}", got) else None
        except HttpFailure:
            business = None
    say("Meta app secret (optional; lets Meta report this token's exact expiry and permissions).")
    say("Find it at Meta for Developers > LaunchLayer FRIDAY > App settings > Basic > App secret > Show.")
    app_secret = io.secret("Meta app secret (hidden; press Enter to skip): ")
    info = meta_token_info(token, app_secret)
    if info is not None:
        if info.get("is_valid") is not True:
            raise Abort("Meta reports this token as not valid. Generate a new one. Nothing stored.")
        if str(info.get("app_id")) != META_APP_ID:
            raise Abort("This token was issued to a different Meta app, not LaunchLayer FRIDAY (%s). Nothing stored." % META_APP_ID)
        expires, never, data_access = token_expiry_from_debug(info)
        source = "debug_token"
        token_type = str(info.get("type", ""))[:40] or None
        scopes = [s for s in info.get("scopes") or [] if isinstance(s, str) and re.fullmatch(r"[a-z_]{1,60}", s)]
        missing, extra = scope_findings(scopes, info.get("granular_scopes"))
        say("Meta token details: type %s; %s." % (token_type or "unknown", "never expires" if never else
                                                   ("expires " + expires.date().isoformat() if expires else "expiry not reported")))
    else:
        say("Meta did not share token details" + ("" if app_secret else " (that needs the app secret)") +
            ". Testing permissions with read-only requests instead.")
        expires, never, data_access, token_type, scopes = None, False, None, None, None
        try:
            probes = ig_graph_probes(token, now)
        except HttpFailure as exc:
            raise Abort("Meta stopped accepting this token while testing permissions: " +
                        explain_http(exc, "Meta") + " Nothing stored.") from None
        missing = [k for k in IG_REQUIRED if probes.get(k) is False]
        extra = []
        untested = [k for k in IG_REQUIRED if probes.get(k) is None]
        if untested:
            say("Could not test: " + ", ".join(untested) + " (no posts yet, or Meta was busy).")
        expires, never, source = ask_configured_expiry(io, now)
    if missing:
        say("Missing permissions LaunchLayer needs: " + ", ".join(missing) + ".")
        say(("Add them in configuration " + META_CONFIG_ID + " (Edit permissions), then generate a new token."
             if login == "unified" else "Grant them in the Facebook Login dialog, then generate a new token."))
        if not io.confirm("Store this token anyway? Features that need the missing permissions stay unavailable."):
            raise Abort("Nothing stored.")
    for scope, why in extra:
        say("Least privilege note: %s is granted but %s." % (scope, why))
    if expires and expires <= now:
        raise Abort("Meta reports this token already expired. Generate a new one. Nothing stored.")
    cred = {"schema": 2, "login": login, "api_host": "graph.facebook.com", "api_version": IG_VERSION,
            "access_token": token, "ig_user_id": IG_ACTOR, "username": IG_USERNAME, "app_id": META_APP_ID,
            "config_id": META_CONFIG_ID if login == "unified" else None, "client_business_id": business,
            "stored_at": now.isoformat(timespec="seconds")}
    meta = {"schema": 2, "login": login, "token_type": token_type or ("business_integration_system_user" if login == "unified" else "facebook_user"),
            "api_host": "graph.facebook.com", "api_version": IG_VERSION, "username": IG_USERNAME, "user_id": IG_ACTOR,
            "app_id": META_APP_ID, "config_id": cred["config_id"], "client_business_id": business,
            "stored_at": cred["stored_at"], "never_expires": bool(never),
            "expires_at": expires.isoformat(timespec="seconds") if expires else None,
            "renew_by": (expires - timedelta(days=IG_WARN_DAYS)).isoformat(timespec="seconds") if expires else None,
            "data_access_expires_at": data_access.isoformat(timespec="seconds") if data_access else None,
            "expiry_source": source, "scopes": sorted(scopes) if scopes is not None else None}
    say("Expiry: " + instagram_expiry_status(meta, now)[1])
    return finish_instagram(args, aws, io, json.dumps(cred), meta,
                            "LaunchLayer Instagram credential (%s, graph.facebook.com)" % login)


def finish_instagram(args, aws, io, value, meta, description):
    if store(aws, io, INSTAGRAM_PARAM, value, "SecureString", description, args.dry_run):
        try:
            aws.put(INSTAGRAM_META_PARAM, json.dumps(meta), "String",
                    bool(aws.describe([INSTAGRAM_META_PARAM]).get(INSTAGRAM_META_PARAM)),
                    "Non-secret expiry metadata for /launchlayer/instagram/access-token")
        except AwsFailure as exc:
            say("The token is stored, but its expiry note could not be saved: " + explain_aws(str(exc)))
            if meta.get("renew_by"):
                say("Renew the token before " + meta["renew_by"][:10] + ".")
            return 1
        say("Recorded token details at " + INSTAGRAM_META_PARAM + "." +
            (" Renew before " + meta["renew_by"][:10] + "." if meta.get("renew_by") else ""))
    elif args.dry_run:
        say("Would also write " + INSTAGRAM_META_PARAM + " (String): " + json.dumps(meta))
    return 0


def instagram_long_lived(token, app_secret, io):
    """Return (token, expires_in seconds or None, source)."""
    if app_secret:
        try:
            got = http_json(IG_HOST + "access_token?" + urlencode({"grant_type": "ig_exchange_token",
                                                                  "client_secret": app_secret, "access_token": token}))
            if token_ok(str(got.get("access_token", ""))):
                REDACT.add(got["access_token"])
                return got["access_token"], got.get("expires_in"), "exchange"
        except HttpFailure:
            say("The short-to-long exchange was refused (the token may already be long-lived). Trying a refresh instead.")
    try:
        got = http_json(IG_HOST + "refresh_access_token?" + urlencode({"grant_type": "ig_refresh_token", "access_token": token}))
        if token_ok(str(got.get("access_token", ""))):
            REDACT.add(got["access_token"])
            return got["access_token"], got.get("expires_in"), "refresh"
    except HttpFailure:
        pass
    say("Instagram could not confirm this token's expiry (a refresh only works once a token is 24 hours old).")
    if not io.confirm("Did this token come from 'Generate token' on the Instagram business login page (valid for 60 days)?"):
        raise Abort("Provide the Instagram app secret so the token can be exchanged for a 60-day token. Nothing stored.")
    return token, None, "estimated"


def cmd_instagram(args, aws, io, now):
    say("Instagram: paste the access token from the Meta App Dashboard (Generate token). Unified Login,")
    say("Instagram Login and Facebook Login tokens are all accepted; Meta itself tells the helper which one it is.")
    say("Typing is hidden; press Enter after pasting.")
    token = io.secret("Instagram access token (hidden): ")
    if not token_ok(token):
        raise Abort("That does not look like an access token (empty, too short, or contains spaces). Nothing stored.")
    found = discover_instagram(token)
    if found["login"] != "instagram":
        return connect_graph_instagram(args, aws, io, now, token, found)
    me = found["me"]
    if str(me.get("user_id")) != IG_ACTOR or str(me.get("username", "")).casefold() != IG_USERNAME:
        raise Abort("This token belongs to a different Instagram account, not @" + IG_USERNAME + ". Nothing stored.")
    say("Token type: " + IG_LOGIN_LABELS["instagram"] + ".")
    say("Instagram app secret (Meta dashboard > Instagram > API setup with Instagram business login >")
    app_secret = io.secret("Business login settings > Instagram app secret). Hidden; press Enter to skip: ")
    long_token, expires_in, source = instagram_long_lived(token, app_secret, io)
    if long_token != token:
        me = instagram_me(long_token)
        if str(me.get("user_id")) != IG_ACTOR:
            raise Abort("The renewed token belongs to a different account. Nothing stored.")
    seconds = int(expires_in) if type(expires_in) in (int, float) and 0 < expires_in <= 90 * 86400 else IG_LIFETIME_DAYS * 86400
    if source != "estimated" and expires_in is None:
        source = "estimated"
    expires = now + timedelta(seconds=seconds)
    say("Account: @%s (%s). Token valid for about %d days." % (IG_USERNAME, str(me.get("account_type", "unknown"))[:20], seconds // 86400))
    meta = {"schema": 1, "login": "instagram", "token_type": "instagram_user_long_lived",
            "api_host": "graph.instagram.com", "api_version": IG_VERSION, "username": IG_USERNAME,
            "user_id": IG_ACTOR, "account_type": str(me.get("account_type", ""))[:20],
            "stored_at": now.isoformat(timespec="seconds"), "expires_at": expires.isoformat(timespec="seconds"),
            "renew_by": (expires - timedelta(days=IG_WARN_DAYS)).isoformat(timespec="seconds"), "expiry_source": source}
    return finish_instagram(args, aws, io, long_token, meta, "LaunchLayer Instagram Login long-lived user token (graph.instagram.com)")


def parse_instagram_secret(value):
    """Stored Instagram value -> {"login", "token", "host"} or None. Raw string = Instagram Login (legacy);
    JSON schema 2 = Unified/Facebook Login on graph.facebook.com for account IG_ACTOR."""
    value = str(value or "").strip()
    if not value.startswith("{"):
        return {"login": "instagram", "token": value, "host": IG_HOST} if token_ok(value) else None
    try:
        cfg = json.loads(value)
    except ValueError:
        return None
    if (not isinstance(cfg, dict) or cfg.get("schema") != 2 or cfg.get("login") not in ("unified", "facebook")
            or cfg.get("api_host") != "graph.facebook.com" or str(cfg.get("ig_user_id")) != IG_ACTOR
            or not token_ok(str(cfg.get("access_token", "")))):
        return None
    REDACT.add(cfg["access_token"])
    return {"login": cfg["login"], "token": cfg["access_token"], "host": FB_HOST, "cfg": cfg}


# ---------------------------------------------------------------- Calendly

def cmd_calendly(args, aws, io, now):
    say("Calendly: create a personal access token at https://calendly.com/integrations/api_webhooks")
    say("(Integrations > API and webhooks > Personal access tokens). Typing is hidden.")
    token = io.secret("Calendly personal access token (hidden): ")
    if not token_ok(token):
        raise Abort("That does not look like a Calendly token. Nothing stored.")
    try:
        user = http_json(CALENDLY_ME, bearer(token)).get("resource") or {}
    except HttpFailure as exc:
        raise Abort(explain_http(exc, "Calendly") + " Nothing stored.") from None
    email = str(user.get("email", ""))
    name = re.sub(r"[\x00-\x1f]", "", str(user.get("name", "")))[:60]
    say("Calendly account: %s (email at %s)" % (name, email.rsplit("@", 1)[-1] if "@" in email else "unknown domain"))
    if str(user.get("scheduling_url", "")).rstrip("/") != CALENDLY_URL:
        raise Abort("This token is for a different Calendly account, not " + CALENDLY_URL + ". Nothing stored.")
    store(aws, io, CALENDLY_PARAM, token, "SecureString", "LaunchLayer Calendly personal access token (read)", args.dry_run)
    return 0


# ---------------------------------------------------------------- health (read-only)

class Report:
    """Collects PASS/WARN/FAIL/INFO/SKIP rows and prints them as they are added."""

    def __init__(self):
        self.rows = []

    def head(self, title):
        say("")
        say(title)

    def add(self, status, text):
        self.rows.append((status, text))
        say("  [%s] %s" % (status, text))

    def count(self, status):
        return sum(1 for st, _ in self.rows if st == status)


def short_scope(url):
    return url.rsplit("/", 1)[-1]


def json_secret(rep, aws, name):
    """Fetch and parse a JSON credential. Returns the dict, or None after adding a FAIL row."""
    item = aws.get_secret(name)
    if item is None:
        rep.add("FAIL", name + " is not stored. Run the matching connect step.")
        return None
    if item.get("Type") != "SecureString":
        rep.add("FAIL", name + " is not a SecureString.")
        return None
    try:
        cfg = json.loads(item.get("Value", ""))
    except ValueError:
        cfg = None
    if not isinstance(cfg, dict) or not all(isinstance(cfg.get(k), str) and cfg[k] for k in ("client_id", "client_secret", "refresh_token")):
        rep.add("FAIL", name + " is not the expected JSON (client_id, client_secret, refresh_token). Rerun the connect step.")
        return None
    register_secret_text(item.get("Value"))
    rep.add("PASS", "stored as SecureString, version %s, changed %s; JSON shape is valid" % (item.get("Version"), item.get("LastModifiedDate")))
    return cfg


def refresh_google(rep, cfg):
    """Standard refresh-token exchange (creates a 1-hour access token; changes nothing stored). Returns response or None."""
    try:
        resp = http_json(GOOGLE_TOKEN, form={"client_id": cfg["client_id"], "client_secret": cfg["client_secret"],
                                             "refresh_token": cfg["refresh_token"], "grant_type": "refresh_token"})
    except HttpFailure as exc:
        if exc.error == "invalid_grant":
            rep.add("FAIL", "Google refused the stored refresh token (invalid_grant): it was revoked, expired, or the "
                            "app was still in 'Testing' for 7 days. Rerun the connect step.")
        elif exc.error in ("invalid_client", "unauthorized_client"):
            rep.add("FAIL", "Google does not accept this client ID/secret (%s). The OAuth client may have been deleted or its secret reset." % exc.error)
        else:
            rep.add("FAIL", "Google token check failed (HTTP %d)." % exc.status)
        return None
    REDACT.add(resp.get("access_token"))
    rep.add("PASS", "refresh token is valid: Google issued a new access token (lasts about %s minutes)" %
            (int(resp["expires_in"]) // 60 if type(resp.get("expires_in")) in (int, float) else "?"))
    return resp


def compare_scopes(rep, granted, expected, exact):
    got = set(str(granted or "").split())
    missing = sorted(short_scope(x) for x in expected if x not in got)
    extra = sorted(short_scope(x) for x in got - set(expected))
    if missing:
        rep.add("FAIL", "permissions missing: " + ", ".join(missing))
    if extra:
        rep.add("FAIL" if exact else "WARN", "extra permissions granted: " + ", ".join(extra))
    if not missing and not extra:
        rep.add("PASS", "granted permissions: " + ", ".join(short_scope(x) for x in expected))
    elif not missing:
        rep.add("PASS", "all required permissions granted: " + ", ".join(short_scope(x) for x in expected))


def health_youtube(aws, now, rep):
    rep.head("YouTube  (" + YOUTUBE_PARAM + ")")
    cfg = json_secret(rep, aws, YOUTUBE_PARAM)
    if not cfg:
        return
    stored = set(cfg.get("scopes") or []) | set(str(cfg.get("scope", "")).split())
    missing = [short_scope(x) for x in YOUTUBE_SCOPES if x not in stored]
    rep.add("FAIL" if missing else "PASS", ("stored scope list is missing: " + ", ".join(missing) + " (Hawkeye checks this list)")
            if missing else "stored scope list has all four permissions")
    resp = refresh_google(rep, cfg)
    if not resp:
        return
    compare_scopes(rep, resp.get("scope"), YOUTUBE_SCOPES, exact=False)
    auth = bearer(resp["access_token"])
    try:
        items = http_json("https://www.googleapis.com/youtube/v3/channels?part=snippet&mine=true", auth).get("items") or []
        if len(items) == 1 and items[0].get("id") == YOUTUBE_CHANNEL:
            title = re.sub(r"[\x00-\x1f]", "", str((items[0].get("snippet") or {}).get("title", "")))[:80]
            rep.add("PASS", "channel identity: %s (%s)" % (title, YOUTUBE_CHANNEL))
        else:
            rep.add("FAIL", "this credential belongs to a different YouTube channel than " + YOUTUBE_CHANNEL)
    except HttpFailure as exc:
        rep.add("FAIL", "could not read the channel (HTTP %d). Is the YouTube Data API enabled?" % exc.status)
    day = (now - timedelta(days=2)).date()
    try:
        http_json(YT_ANALYTICS + urlencode({"ids": "channel==MINE", "startDate": (day - timedelta(days=6)).isoformat(),
                                            "endDate": day.isoformat(), "metrics": "views"}), auth)
        rep.add("PASS", "YouTube Analytics API answered a read-only report request")
    except HttpFailure as exc:
        rep.add("WARN", "YouTube Analytics report failed (HTTP %d): enable the YouTube Analytics API or reconnect with yt-analytics.readonly." % exc.status)
    rep.add("INFO", "youtube.upload and youtube.force-ssl are confirmed as granted by Google but NOT exercised (they would upload or post).")
    created = _parse_time(cfg.get("created_at"))
    if created:
        days = (now - created).days
        rep.add("WARN" if days < 7 else "INFO", "credential stored %d days ago%s" % (
            days, "; if the Google app is still in 'Testing' it stops working 7 days after sign-in. Confirm it is 'In production'." if days < 7 else ""))
    rep.add("INFO", "a refresh token has no fixed expiry; it stops only if revoked, unused for 6 months, or the app is in Testing.")


def _parse_time(value):
    try:
        at = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return at if at.utcoffset() is not None else None
    except (TypeError, ValueError):
        return None


def health_gmail(aws, now, rep, name, scopes, label):
    rep.head("%s  (%s)" % (label, name))
    cfg = json_secret(rep, aws, name)
    if not cfg:
        return
    resp = refresh_google(rep, cfg)
    if not resp:
        return
    compare_scopes(rep, resp.get("scope"), scopes, exact=True)
    try:
        address = str(http_json("https://gmail.googleapis.com/gmail/v1/users/me/profile", bearer(resp["access_token"])).get("emailAddress", "")).lower()
        if address == GMAIL_MAILBOX:
            rep.add("PASS", "mailbox identity: " + GMAIL_MAILBOX)
        else:
            rep.add("FAIL", "this credential is for an account at %s, not %s" % (address.rsplit("@", 1)[-1] or "unknown", GMAIL_MAILBOX))
    except HttpFailure as exc:
        rep.add("FAIL", "could not read the Gmail profile (HTTP %d). Is the Gmail API enabled?" % exc.status)
    rep.add("INFO", "no email was sent or read; sending stays disabled (NATIVE_SEND_ENABLED is not changed here).")


def health_instagram(aws, now, rep):
    rep.head("Instagram  (" + INSTAGRAM_PARAM + ")")
    item = aws.get_secret(INSTAGRAM_PARAM)
    if item is None:
        rep.add("FAIL", INSTAGRAM_PARAM + " is not stored. Run the instagram step.")
        return
    cred = parse_instagram_secret(item.get("Value")) if item.get("Type") == "SecureString" else None
    if cred is None:
        rep.add("FAIL", "stored value is neither a raw Instagram Login token nor a schema-2 Unified/Facebook Login JSON "
                        "credential for @%s. Rerun the instagram step." % IG_USERNAME)
        return
    rep.add("PASS", "stored as SecureString (%s), version %s, changed %s" % (
        "raw token" if cred["login"] == "instagram" else "JSON credential", item.get("Version"), item.get("LastModifiedDate")))
    rep.add("INFO", "token type: " + IG_LOGIN_LABELS[cred["login"]])
    token, host = cred["token"], cred["host"]

    def get(path, params):
        return ig_get(host, token, path, params)
    unified = cred["login"] != "instagram"
    try:
        if unified:
            me = get(IG_ACTOR, {"fields": "id,username"})
            me["user_id"] = me.get("id")
        else:
            me = get("me", {"fields": "user_id,username,account_type"})
    except HttpFailure as exc:
        rep.add("FAIL", explain_http(exc, "Instagram") + (" Generate a new token and rerun the instagram step."
                                                         if exc.status == 401 or exc.code == 190 else ""))
        return
    if isinstance(me.get("data"), list) and len(me["data"]) == 1 and isinstance(me["data"][0], dict):
        me = me["data"][0]
    if str(me.get("user_id")) != IG_ACTOR or str(me.get("username", "")).casefold() != IG_USERNAME:
        rep.add("FAIL", "this token belongs to a different Instagram account than @" + IG_USERNAME)
        return
    rep.add("PASS", "token is valid (%s %s); account @%s, id %s%s" % (
        urlsplit(host).netloc, IG_VERSION, IG_USERNAME, IG_ACTOR,
        ", " + str(me.get("account_type"))[:20] if me.get("account_type") else ""))
    if cred["login"] == "unified":
        try:
            assigned = [str(x.get("id")) for x in graph_list(token, "me/assigned_instagram_accounts", "id", lambda x: x)]
            rep.add("PASS" if IG_ACTOR in assigned else "FAIL", "@%s is %sassigned to this system-user token" % (
                IG_USERNAME, "" if IG_ACTOR in assigned else "NOT "))
        except HttpFailure as exc:
            rep.add("WARN", "could not list assigned Instagram accounts: " + explain_http(exc, "Meta"))

    meta = None
    try:
        meta = json.loads(aws.get_plain(INSTAGRAM_META_PARAM) or "null")
    except (AwsFailure, ValueError):
        meta = None
    info = meta_token_info(token, None) if unified else None
    if info is not None and info.get("is_valid") is not True:
        rep.add("FAIL", "Meta's token details report this token as not valid. Generate a new one and rerun the instagram step.")
        return
    if info is not None and str(info.get("app_id")) != META_APP_ID:
        rep.add("FAIL", "Meta's token details show this token belongs to a different Meta app, not LaunchLayer FRIDAY (%s). "
                        "Rerun the instagram step with a token from that app." % META_APP_ID)
        return
    if info is not None:
        expires, never, data_access = token_expiry_from_debug(info)
        live = {"never_expires": never, "expires_at": expires.isoformat() if expires else None,
                "data_access_expires_at": data_access.isoformat() if data_access else None, "expiry_source": "debug_token"}
        status, text = instagram_expiry_status(live, now)
        rep.add(status, "expiry (from Meta): " + text)
    elif isinstance(meta, dict):
        try:
            status, text = instagram_expiry_status(meta, now)
            rep.add(status, "expiry: " + text)
        except (ValueError, TypeError, KeyError):
            rep.add("WARN", "expiry unknown: %s is unreadable. Rerun the instagram step." % INSTAGRAM_META_PARAM)
    else:
        rep.add("WARN", "expiry unknown: %s is missing. %s" % (INSTAGRAM_META_PARAM,
                "Meta only reports expiry to an app token; rerun the instagram step and give the Meta app secret to record it."
                if unified else "Instagram has no read-only way to ask a token's expiry; rerun the instagram step to record it."))

    if not unified:
        health_instagram_login_permissions(get, now, rep)
        return
    scopes = info.get("scopes") if isinstance(info, dict) else (meta.get("scopes") if isinstance(meta, dict) else None)
    if isinstance(scopes, list):
        missing, extra = scope_findings([s for s in scopes if isinstance(s, str)], (info or {}).get("granular_scopes"))
        for perm in IG_REQUIRED:
            rep.add("PASS" if perm not in missing else "FAIL", "%s: %s (%s)" % (
                perm, "granted" if perm not in missing else "NOT granted", "Meta token details" if info else "recorded when stored"))
        for scope, why in extra:
            rep.add("INFO" if scope in IG_TOLERATED else "WARN", "least privilege: %s is granted but %s" % (scope, why))
    try:
        probes = ig_graph_probes(token, now)
    except HttpFailure as exc:
        rep.add("FAIL", "token was rejected during the permission tests: " + explain_http(exc, "Meta"))
        return
    fix = ("Add it to configuration %s and reconnect." % META_CONFIG_ID if cred["login"] == "unified"
           else "Grant it in the Facebook Login dialog and reconnect.")
    labels = {"instagram_basic": "an account read", "instagram_manage_insights": "an insights read",
              "instagram_manage_comments": "a comments read", "instagram_content_publish": "the publishing-quota read (nothing was published)"}
    for perm in IG_REQUIRED:
        state = probes.get(perm)
        if state is True:
            rep.add("PASS", "%s works (%s)" % (perm, labels[perm]))
        elif state is False:
            rep.add("FAIL", "%s: Meta refused %s. %s" % (perm, labels[perm], fix))
        else:
            rep.add("SKIP", "%s: could not be tested now" % perm)
    rep.add("INFO", "DM replies stay OFF regardless of instagram_manage_messages.")


def health_instagram_login_permissions(get, now, rep):
    def probe(permission, call, missing_status, what):
        try:
            call()
            rep.add("PASS", "%s: granted (%s worked)" % (permission, what))
        except HttpFailure as exc:
            if exc.blocked or exc.status >= 500 or exc.status == 429:
                rep.add("WARN", "%s: could not be tested: %s" % (permission, explain_http(exc, "Instagram")))
            elif exc.code == 190 or exc.status == 401:
                rep.add("FAIL", "%s: token was rejected during the test" % permission)
            else:
                rep.add(missing_status, "%s: NOT granted or not available (HTTP %d%s)" % (permission, exc.status, ", code %d" % exc.code if exc.code else ""))
    rep.add("PASS", "instagram_business_basic: granted (the account lookup succeeded)")
    since, until = int((now - timedelta(days=7)).timestamp()), int(now.timestamp())
    probe("instagram_business_manage_insights", lambda: get(IG_ACTOR + "/insights", {"metric": "reach", "period": "day", "metric_type": "total_value",
                                                                                      "since": since, "until": until}), "WARN", "an insights read")

    def comments():
        media = get(IG_ACTOR + "/media", {"fields": "id", "limit": 1}).get("data") or []
        if not media or not re.fullmatch(r"[0-9]{1,30}", str(media[0].get("id", ""))):
            raise SkipProbe()
        get(str(media[0]["id"]) + "/comments", {"fields": "id", "limit": 1})
    try:
        probe("instagram_business_manage_comments", comments, "WARN", "a comments read")
    except SkipProbe:
        rep.add("SKIP", "instagram_business_manage_comments: no posts to test against")
    probe("instagram_business_content_publish", lambda: get(IG_ACTOR + "/content_publishing_limit", {"fields": "quota_usage"}), "WARN",
          "the publishing-quota read (nothing was published)")
    probe("instagram_business_manage_messages", lambda: get("me/conversations", {"platform": "instagram", "limit": 1}), "INFO",
          "a conversation-list read (nothing was read or sent)")
    if any("manage_messages: NOT granted" in text for _, text in rep.rows):
        rep.add("INFO", "DM replies stay OFF until that permission is added to the Meta app and a new token is generated.")


class SkipProbe(Exception):
    pass


def health_calendly(aws, now, rep):
    rep.head("Calendly  (" + CALENDLY_PARAM + ")")
    item = aws.get_secret(CALENDLY_PARAM)
    if item is None:
        rep.add("FAIL", CALENDLY_PARAM + " is not stored. Run the calendly step.")
        return
    token = str(item.get("Value", "")).strip()
    if item.get("Type") != "SecureString" or not token:
        rep.add("FAIL", "stored value is not a SecureString token.")
        return
    if token.startswith("{"):
        try:
            token = str(json.loads(token).get("access_token", "")).strip()
        except ValueError:
            token = ""
        rep.add("WARN", "stored as legacy JSON {\"access_token\"}: Vision and analytics send the value as-is, so rerun the calendly step to store the raw token.")
    if not token_ok(token):
        rep.add("FAIL", "no usable token found in the stored value.")
        return
    rep.add("PASS", "stored as SecureString, version %s, changed %s" % (item.get("Version"), item.get("LastModifiedDate")))
    try:
        user = http_json(CALENDLY_ME, bearer(token)).get("resource") or {}
    except HttpFailure as exc:
        text = explain_http(exc, "Calendly")
        if exc.status == 401:
            text += (" Tokens are revoked manually or when the account's login email, password or login method changes."
                     " Create a new token and rerun the calendly step.")
        rep.add("FAIL", text)
        return
    email = str(user.get("email", ""))
    name = re.sub(r"[\x00-\x1f]", "", str(user.get("name", "")))[:60]
    if str(user.get("scheduling_url", "")).rstrip("/") != CALENDLY_URL:
        rep.add("FAIL", "this token is for a different Calendly account than " + CALENDLY_URL)
        return
    rep.add("PASS", "token is valid (users:read); account %s, email at %s, %s" % (name, email.rsplit("@", 1)[-1] if "@" in email else "unknown domain", CALENDLY_URL))
    uri = user.get("uri")
    if isinstance(uri, str) and re.fullmatch(r"https://api\.calendly\.com/users/[A-Za-z0-9-]+", uri):
        try:
            http_json("https://api.calendly.com/scheduled_events?" + urlencode({"user": uri, "count": 1, "status": "active"}), bearer(token))
            rep.add("PASS", "scheduled_events:read: granted (a bookings read worked)")
        except HttpFailure as exc:
            rep.add("WARN", "scheduled_events:read: " + explain_http(exc, "Calendly") +
                    (" Create a token with that scope." if exc.status == 403 and not exc.blocked else ""))
    rep.add("INFO", "expiry: Calendly personal access tokens do not expire; they are revoked by you or when the account's login email, password or login method changes.")


HEALTH = {
    "youtube": health_youtube,
    "instagram": health_instagram,
    "gmail": lambda aws, now, rep: health_gmail(aws, now, rep, GMAIL_PARAM, GMAIL_SCOPES, "Gmail send"),
    "gmail-read": lambda aws, now, rep: health_gmail(aws, now, rep, GMAIL_READ_PARAM, ("https://www.googleapis.com/auth/gmail.readonly",), "Gmail read"),
    "calendly": health_calendly,
}


def cmd_health(args, aws, io, now):
    say("Credential health check. Read-only: no post, upload, email or setting is changed.")
    say("It decrypts the five stored logins in memory on this computer to test them. Nothing secret is printed.")
    try:
        ident = aws.identity()
    except AwsFailure as exc:
        say(explain_aws(str(exc)))
        return 2
    if ident.get("Account") != ACCOUNT:
        raise Abort("You are signed in to AWS account %s, not the LaunchLayer account %s." % (ident.get("Account"), ACCOUNT))
    say("AWS login OK: account %s" % ident.get("Account"))
    rep = Report()
    for name in (args.only or list(HEALTH)):
        try:
            HEALTH[name](aws, now, rep)
        except HttpFailure as exc:
            rep.add("FAIL", "%s check stopped: %s" % (name, explain_http(exc, "The service")))
        except Abort as exc:
            rep.add("FAIL", "%s check stopped: %s" % (name, exc))
        except AwsFailure as exc:
            rep.add("FAIL", "%s check stopped: %s" % (name, explain_aws(str(exc)).splitlines()[0]))
        except Exception as exc:
            rep.add("FAIL", "%s check stopped: unexpected %s." % (name, type(exc).__name__))
    say("")
    say("Summary: %d passed, %d warnings, %d failed, %d for information." % (rep.count("PASS"), rep.count("WARN"), rep.count("FAIL"), rep.count("INFO")))
    return 3 if rep.count("FAIL") else 0


# ---------------------------------------------------------------- main

COMMANDS = {"check": cmd_check, "health": cmd_health, "youtube": cmd_youtube, "instagram": cmd_instagram,
            "gmail": cmd_gmail, "calendly": cmd_calendly}


def parser():
    p = argparse.ArgumentParser(description="Connect LaunchLayer accounts to AWS SSM without exposing secrets.")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("check", help="Check AWS login and which credentials exist (names only).")
    h = sub.add_parser("health", help="Read-only test of the stored credentials against YouTube, Instagram, Gmail and Calendly.")
    h.add_argument("--only", nargs="+", choices=sorted(HEALTH), help="Test only these credentials.")
    for name in ("youtube", "instagram", "gmail", "calendly"):
        s = sub.add_parser(name, help="Connect " + name.capitalize() + ".")
        s.add_argument("--dry-run", action="store_true", help="Validate and show what would be stored; write nothing.")
    return p


def harden_streams():
    """Never crash on a character the console cannot show (older Windows code pages)."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except Exception:
            pass


def main(argv=None, aws=None, io=None, clock=lambda: datetime.now(timezone.utc)):
    sys.tracebacklimit = 0
    harden_streams()
    args = parser().parse_args(argv)
    aws = aws or Aws()
    io = io or Io()
    try:
        return COMMANDS[args.command](args, aws, io, clock())
    except Abort as exc:
        say("Stopped: " + str(exc))
    except AwsFailure as exc:
        say("Stopped: " + explain_aws(str(exc)))
    except HttpFailure as exc:
        say("Stopped: an online service returned HTTP %d. Nothing stored." % exc.status)
    except (KeyboardInterrupt, EOFError):
        say("\nCancelled. Nothing stored.")
    except Exception as exc:
        say("Stopped: unexpected " + type(exc).__name__ + ". Nothing stored.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
