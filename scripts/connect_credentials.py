#!/usr/bin/env python3
"""Owner-run helper: connect YouTube, Instagram, Gmail and Calendly to LaunchLayer.

Secrets travel only from hidden prompts, the downloaded Google client file or the
Google sign-in callback into AWS SSM Parameter Store (ap-south-1, SecureString).
They never appear on a command line, in printed output or in error messages.
The AWS CLI receives the secret through a 0600 file passed with
--cli-input-json; the file is overwritten and deleted straight after the call.

Usage (from the repository root, in your own Mac terminal):
    python3 scripts/connect_credentials.py check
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
import urllib.error
import urllib.request
import webbrowser
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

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
IG_VERSION = "v25.0"
IG_ACTOR = "17841476097716229"
IG_USERNAME = "launchlayer.tech"
IG_LIFETIME_DAYS = 60
IG_WARN_DAYS = 14

CALENDLY_ME = "https://api.calendly.com/users/me"
CALENDLY_URL = "https://calendly.com/launchlayer-techh"

ALLOWED_URLS = (GOOGLE_TOKEN, "https://www.googleapis.com/youtube/v3/",
                "https://gmail.googleapis.com/gmail/v1/users/me/profile", IG_HOST, CALENDLY_ME)
CALLBACK_TIMEOUT = 420

# Shapes of well-known credential strings, redacted even if never registered.
SECRET_PATTERNS = (
    re.compile(r"ya29\.[0-9A-Za-z._-]+"),
    re.compile(r"1//[0-9A-Za-z._-]+"),
    re.compile(r"GOCSPX-[0-9A-Za-z_-]+"),
    re.compile(r"\b(?:IG|EAA)[0-9A-Za-z_-]{20,}"),
    re.compile(r"\beyJ[0-9A-Za-z._-]{20,}"),
    re.compile(r"(?i)((?:access_token|refresh_token|client_secret|code|code_verifier)=)[^&\s\"']+"),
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
    head = {"Accept": "application/json", **(headers or {})}
    if data is not None:
        head["Content-Type"] = "application/x-www-form-urlencoded"
    req = urllib.request.Request(url, data=data, headers=head)
    try:
        with urllib.request.build_opener(_NoRedirect()).open(req, timeout=timeout) as res:
            raw = res.read(1_000_001)
    except urllib.error.HTTPError as exc:
        raise HttpFailure(exc.code) from None
    except (urllib.error.URLError, OSError):
        raise Abort("Could not reach " + urlsplit(url).netloc + ". Check your internet connection and try again.") from None
    if len(raw) > 1_000_000:
        raise Abort("The response from " + urlsplit(url).netloc + " was unexpectedly large.")
    try:
        return json.loads(raw)
    except ValueError:
        raise Abort("The response from " + urlsplit(url).netloc + " was not valid JSON.") from None


class HttpFailure(Exception):
    def __init__(self, status):
        super().__init__("HTTP " + str(status))
        self.status = status


# ---------------------------------------------------------------- AWS CLI

AWS_FIX = ("Your AWS command-line login is not working, so nothing can be stored yet.\n"
           "  Likely fix: sign in again, then rerun this check.\n"
           "    - If you use AWS IAM Identity Center (SSO):  aws configure sso   (first time)\n"
           "                                                aws sso login        (afterwards)\n"
           "    - If you use the AWS console sign-in:        aws login\n"
           "    - If you use access keys:                    aws configure   (create a new key in IAM;\n"
           "      'InvalidClientTokenId' means the saved key was deleted or deactivated)\n"
           "  If you use a named profile, run:  export AWS_PROFILE=<profile name>")


class Aws:
    def __init__(self, run=subprocess.run, which=shutil.which):
        self._run = run
        self._which = which

    def call(self, args, input_file=None):
        if not self._which("aws"):
            raise Abort("The AWS CLI is not installed. Install it with:  brew install awscli")
        cmd = ["aws", *args, "--region", REGION, "--output", "json"]
        if input_file:
            cmd += ["--cli-input-json", "file://" + input_file]
        env = {**os.environ, "AWS_PAGER": ""}
        res = self._run(cmd, capture_output=True, text=True, env=env, timeout=60)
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

    def put(self, name, value, ptype, overwrite, description):
        """Write through a 0600 file so the value never reaches argv or the environment."""
        folder = tempfile.mkdtemp(prefix="ll-ssm-")
        os.chmod(folder, 0o700)
        path = os.path.join(folder, "input.json")
        body = json.dumps({"Name": name, "Value": value, "Type": ptype, "Overwrite": bool(overwrite),
                           "Tier": "Standard", "Description": description}).encode()
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(body)
            return self.call(["ssm", "put-parameter"], input_file=path)
        finally:
            shred(path, len(body))
            shutil.rmtree(folder, ignore_errors=True)


class AwsFailure(Exception):
    pass


def shred(path, size):
    try:
        with open(path, "r+b") as f:
            f.write(b"\0" * max(size, 1))
            f.flush()
            os.fsync(f.fileno())
        os.unlink(path)
    except FileNotFoundError:
        pass


def explain_aws(text):
    t = text or ""
    if any(k in t for k in ("InvalidClientTokenId", "ExpiredToken", "UnrecognizedClientException",
                            "Unable to locate credentials", "Token has expired", "SSO session",
                            "sso", "SignatureDoesNotMatch", "could not be found")):
        return AWS_FIX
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
        value = self.hidden(prompt).strip()
        REDACT.add(value)
        return value

    def confirm(self, prompt):
        return self.ask(prompt + " Type yes to continue: ").strip().lower() == "yes"


def redacted_shape(value):
    if isinstance(value, dict):
        public = {"scopes", "token_uri", "account", "channel_id", "schema", "api_host", "api_version",
                  "username", "user_id", "account_type", "stored_at", "expires_at", "expiry_source",
                  "renew_by", "token_type", "login", "created_at", "created_by"}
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
    if found.get(INSTAGRAM_META_PARAM):
        try:
            meta = json.loads(aws.get_plain(INSTAGRAM_META_PARAM) or "null")
            say(instagram_expiry_line(meta, now))
        except (AwsFailure, ValueError, TypeError, KeyError):
            say("Instagram token expiry: unknown (could not read " + INSTAGRAM_META_PARAM + ").")
    elif found.get(INSTAGRAM_PARAM):
        say("Instagram token expiry: unknown. Rerun the instagram step to record it.")
    return 0


def instagram_expiry_line(meta, now):
    expires = datetime.fromisoformat(str(meta["expires_at"]).replace("Z", "+00:00"))
    days = (expires - now).total_seconds() / 86400
    if days < 0:
        return "WARNING: the Instagram token EXPIRED on %s. Generate a new one and rerun the instagram step." % expires.date()
    line = "Instagram token expires %s (%d days left%s)." % (expires.date(), int(days),
                                                            ", estimated" if meta.get("expiry_source") == "estimated" else "")
    if days < IG_WARN_DAYS:
        line = "WARNING: " + line + " Renew now: rerun the instagram step."
    return line


# ---------------------------------------------------------------- Google OAuth

def pkce_pair():
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode().rstrip("=")
    return verifier, challenge


def load_client(path_text):
    path = Path(path_text.strip().strip("'\"")).expanduser()
    if not path.is_file():
        raise Abort("No file at that path. Drag the downloaded JSON file into the terminal window, then press Enter.")
    mode = path.stat().st_mode
    if mode & (stat.S_IRGRP | stat.S_IROTH):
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


def instagram_me(token):
    try:
        me = http_json(IG_HOST + IG_VERSION + "/me?" + urlencode({"fields": "user_id,username,account_type"}), bearer(token))
    except HttpFailure as exc:
        raise Abort("Instagram rejected this token (HTTP %d). Generate a new one in the Meta dashboard: "
                    "Instagram > API setup with Instagram business login > Generate token. Nothing stored." % exc.status) from None
    if isinstance(me.get("data"), list) and len(me["data"]) == 1 and isinstance(me["data"][0], dict):
        me = me["data"][0]
    return me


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
    if not io.confirm("Did this token come from 'Generate token' in the Meta App Dashboard (valid for 60 days)?"):
        raise Abort("Provide the Instagram app secret so the token can be exchanged for a 60-day token. Nothing stored.")
    return token, None, "estimated"


def cmd_instagram(args, aws, io, now):
    say("Instagram: paste the token from Meta for Developers > your app > Instagram > API setup with")
    say("Instagram business login > Generate token. Typing is hidden; press Enter after pasting.")
    token = io.secret("Instagram access token (hidden): ")
    if not token_ok(token):
        raise Abort("That does not look like an access token (empty, too short, or contains spaces). Nothing stored.")
    if token.startswith("EAA"):
        raise Abort("This is a Facebook Login token. LaunchLayer uses 'Instagram API with Instagram Login' tokens "
                    "(graph.instagram.com). Generate the token on the Instagram business login page. Nothing stored.")
    me = instagram_me(token)
    if str(me.get("user_id")) != IG_ACTOR or str(me.get("username", "")).casefold() != IG_USERNAME:
        raise Abort("This token belongs to a different Instagram account, not @" + IG_USERNAME + ". Nothing stored.")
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
    if store(aws, io, INSTAGRAM_PARAM, long_token, "SecureString",
             "LaunchLayer Instagram Login long-lived user token (graph.instagram.com)", args.dry_run):
        try:
            aws.put(INSTAGRAM_META_PARAM, json.dumps(meta), "String",
                    bool(aws.describe([INSTAGRAM_META_PARAM]).get(INSTAGRAM_META_PARAM)),
                    "Non-secret expiry metadata for /launchlayer/instagram/access-token")
        except AwsFailure as exc:
            say("The token is stored, but its expiry note could not be saved: " + explain_aws(str(exc)))
            say("Renew the token before " + meta["renew_by"][:10] + ".")
            return 1
        say("Recorded expiry metadata at " + INSTAGRAM_META_PARAM + ". Renew before " + meta["renew_by"][:10] + ".")
    elif args.dry_run:
        say("Would also write " + INSTAGRAM_META_PARAM + " (String): " + json.dumps(meta))
    return 0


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
        raise Abort("Calendly rejected this token (HTTP %d). Create a new personal access token. Nothing stored." % exc.status) from None
    email = str(user.get("email", ""))
    name = re.sub(r"[\x00-\x1f]", "", str(user.get("name", "")))[:60]
    say("Calendly account: %s (email at %s)" % (name, email.rsplit("@", 1)[-1] if "@" in email else "unknown domain"))
    if str(user.get("scheduling_url", "")).rstrip("/") != CALENDLY_URL:
        raise Abort("This token is for a different Calendly account, not " + CALENDLY_URL + ". Nothing stored.")
    store(aws, io, CALENDLY_PARAM, token, "SecureString", "LaunchLayer Calendly personal access token (read)", args.dry_run)
    return 0


# ---------------------------------------------------------------- main

COMMANDS = {"check": cmd_check, "youtube": cmd_youtube, "instagram": cmd_instagram,
            "gmail": cmd_gmail, "calendly": cmd_calendly}


def parser():
    p = argparse.ArgumentParser(description="Connect LaunchLayer accounts to AWS SSM without exposing secrets.")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("check", help="Check AWS login and which credentials exist (names only).")
    for name in ("youtube", "instagram", "gmail", "calendly"):
        s = sub.add_parser(name, help="Connect " + name.capitalize() + ".")
        s.add_argument("--dry-run", action="store_true", help="Validate and show what would be stored; write nothing.")
    return p


def main(argv=None, aws=None, io=None, clock=lambda: datetime.now(timezone.utc)):
    sys.tracebacklimit = 0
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
