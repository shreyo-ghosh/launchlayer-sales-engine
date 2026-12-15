"""scripts/connect_credentials.py: every network and AWS call is mocked; no real SSM writes."""
import base64
import contextlib
import hashlib
import io
import json
import os
import re
import stat
import sys
import tempfile
import threading
import unittest
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[1]
for folder in ("scripts", "friday-next", "nick-fury", "launchlayer-operations"):
    if str(ROOT / folder) not in sys.path:
        sys.path.append(str(ROOT / folder))

import connect_credentials as cc

NOW = datetime(2026, 12, 10, 8, 0, tzinfo=timezone.utc)
CLIENT_SECRET = "GOCS" + "PX-fake-client-secret-123"
REFRESH = "1//refresh-token-value-abcdef"
ACCESS = "ya29.access-token-value-abcdef"
IG_SHORT = "IGAAshort-lived-token-value-0123456789"
IG_LONG = "IGAAlong-lived-token-value-9876543210"
IG_APP_SECRET = "ig-app-secret-value-55555"
CAL_TOKEN = "eyJcalendly-personal-access-token-abcdefghijkl"
ALL_SECRETS = (CLIENT_SECRET, REFRESH, ACCESS, IG_SHORT, IG_LONG, IG_APP_SECRET, CAL_TOKEN, "auth-code-xyz-123")


class FakeAws:
    def __init__(self, existing=(), identity=None, fail=None):
        self.existing = {n: {"Name": n, "Type": "SecureString", "Version": 3, "LastModifiedDate": "2026-11-01"} for n in existing}
        self.identity_value = identity or {"Account": cc.ACCOUNT, "Arn": "arn:aws:iam::197517025619:user/owner"}
        self.fail = fail
        self.puts = []
        self.calls = []
        self.plain = {}

    def identity(self):
        self.calls.append("identity")
        if self.fail:
            raise cc.AwsFailure(self.fail)
        return self.identity_value

    def describe(self, names):
        self.calls.append("describe")
        return {n: p for n, p in self.existing.items() if n in names}

    def get_plain(self, name):
        self.calls.append("get_plain")
        return self.plain.get(name)

    def put(self, name, value, ptype, overwrite, description):
        self.calls.append("put")
        self.puts.append({"name": name, "value": value, "type": ptype, "overwrite": overwrite})
        return {"Version": 1}


class FakeIo:
    def __init__(self, answers=(), hidden=()):
        self.answers = list(answers)
        self.hiddens = list(hidden)
        self.asked = []

    def ask(self, prompt):
        self.asked.append(prompt)
        return self.answers.pop(0)

    def secret(self, prompt):
        value = self.hiddens.pop(0)
        cc.REDACT.add(value)
        return value

    def confirm(self, prompt):
        return self.ask(prompt).strip().lower() == "yes"


def client_file(folder, kind="installed"):
    path = Path(folder) / "client.json"
    path.write_text(json.dumps({kind: {"client_id": "123-abc.apps.googleusercontent.com", "client_secret": CLIENT_SECRET,
                                       "token_uri": cc.GOOGLE_TOKEN, "redirect_uris": ["http://localhost"]}}))
    os.chmod(path, 0o600)
    return str(path)


def fake_consent(scope):
    def consent(client, scopes, login_hint=None, open_browser=None, timeout=None):
        for v in (ACCESS, REFRESH):
            cc.REDACT.add(v)
        return {"access_token": ACCESS, "refresh_token": REFRESH, "scope": scope, "expires_in": 3599, "token_type": "Bearer"}
    return consent


def google_http(profile_email="admin@launchlayer.in", channel=cc.YOUTUBE_CHANNEL, refresh_scope=None):
    seen = []

    def http(url, headers=None, form=None, timeout=15):
        seen.append((url, form))
        if url == cc.GOOGLE_TOKEN:
            assert form["grant_type"] == "refresh_token" and form["refresh_token"] == REFRESH
            return {"access_token": ACCESS, "scope": refresh_scope, "expires_in": 3599}
        if url.startswith("https://www.googleapis.com/youtube/v3/channels"):
            assert headers == {"Authorization": "Bearer " + ACCESS}
            return {"items": [{"id": channel, "snippet": {"title": "LaunchLayer"}}]}
        if url.endswith("/users/me/profile"):
            return {"emailAddress": profile_email}
        raise AssertionError("unexpected url")
    http.seen = seen
    return http


def run(argv, aws, io_, http=None, consent=None):
    out = io.StringIO()
    patches = [patch.object(cc, "http_json", http)] if http else []
    if consent:
        patches.append(patch.object(cc, "google_consent", consent))
    with contextlib.ExitStack() as stack:
        for p in patches:
            stack.enter_context(p)
        stack.enter_context(contextlib.redirect_stdout(out))
        stack.enter_context(contextlib.redirect_stderr(out))
        code = cc.main(argv, aws=aws, io=io_, clock=lambda: NOW)
    return code, out.getvalue()


class Redaction(unittest.TestCase):
    def test_registered_values_and_known_patterns_are_masked(self):
        r = cc.Redactor()
        r.add("plain-secret-value")
        text = r("a plain-secret-value b ya29.zzz c 1//abc GOCSPX-xyz IGAA" + "x" * 30 + " access_token=foo&x=1 client_secret=bar")
        for leaked in ("plain-secret-value", "ya29.zzz", "1//abc", "GOCSPX-xyz", "IGAA" + "x" * 30, "foo", "bar"):
            self.assertNotIn(leaked, text)
        self.assertIn("access_token=[redacted]", text)

    def test_unexpected_exception_prints_class_only(self):
        def boom(*a, **k):
            raise RuntimeError("token " + IG_SHORT + " leaked?")
        code, out = run(["instagram"], FakeAws(), FakeIo(hidden=[IG_SHORT]), http=boom)
        self.assertEqual(code, 1)
        self.assertIn("unexpected RuntimeError", out)
        self.assertNotIn(IG_SHORT, out)

    def test_aws_cli_error_text_is_redacted(self):
        cc.REDACT.add(CAL_TOKEN)
        msg = cc.explain_aws("An error occurred (ValidationException): bad value " + CAL_TOKEN)
        self.assertNotIn(CAL_TOKEN, msg)

    def test_no_output_ever_contains_a_secret(self):
        with tempfile.TemporaryDirectory() as d:
            aws = FakeAws()
            _, out = run(["youtube"], aws, FakeIo(answers=[client_file(d), "yes"]),
                         http=google_http(refresh_scope=" ".join(cc.YOUTUBE_SCOPES)), consent=fake_consent(" ".join(cc.YOUTUBE_SCOPES)))
        for s in ALL_SECRETS:
            self.assertNotIn(s, out)


class Pkce(unittest.TestCase):
    def test_verifier_and_s256_challenge(self):
        v, c = cc.pkce_pair()
        self.assertTrue(43 <= len(v) <= 128 and re.fullmatch(r"[A-Za-z0-9_-]+", v))
        self.assertEqual(c, base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).decode().rstrip("="))
        self.assertNotEqual(cc.pkce_pair()[0], v)

    def test_auth_url_requests_exact_scopes_offline_consent(self):
        url = cc.auth_url("cid", "http://127.0.0.1:5000/", cc.GMAIL_SCOPES, "st", "ch", "admin@launchlayer.in")
        q = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        self.assertTrue(url.startswith(cc.GOOGLE_AUTH + "?"))
        self.assertEqual(q["scope"].split(), list(cc.GMAIL_SCOPES))
        self.assertEqual((q["access_type"], q["prompt"], q["include_granted_scopes"], q["code_challenge_method"]),
                         ("offline", "consent", "false", "S256"))
        self.assertEqual((q["state"], q["code_challenge"], q["login_hint"], q["response_type"]), ("st", "ch", "admin@launchlayer.in", "code"))
        self.assertNotIn("client_secret", q)

    def test_youtube_requests_all_four_scopes(self):
        self.assertEqual({s.rsplit("/", 1)[-1] for s in cc.YOUTUBE_SCOPES},
                         {"youtube.readonly", "yt-analytics.readonly", "youtube.upload", "youtube.force-ssl"})

    def test_loopback_callback_rejects_wrong_state_and_accepts_right_one(self):
        server, result = cc.make_callback_server("good-state")
        self.assertEqual(server.server_address[0], "127.0.0.1")
        port = server.server_port
        worker = threading.Thread(target=lambda: [server.handle_request() for _ in range(3)])
        worker.start()
        try:
            for bad in ("/?state=bad&code=evil", "/other?state=good-state&code=evil"):
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen("http://127.0.0.1:%d%s" % (port, bad), timeout=5)
                self.assertEqual(ctx.exception.code, 400)
                ctx.exception.close()
                self.assertEqual(result, {})
            urllib.request.urlopen("http://127.0.0.1:%d/?state=good-state&code=auth-code-xyz-123" % port, timeout=5).read()
        finally:
            worker.join(5)
            server.server_close()
        self.assertEqual(result, {"code": "auth-code-xyz-123"})

    def test_full_consent_exchanges_code_with_verifier(self):
        posted = {}

        def browser(url):
            q = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
            posted["challenge"] = q["code_challenge"]

            def hit():
                urllib.request.urlopen(q["redirect_uri"] + "?state=" + q["state"] + "&code=auth-code-xyz-123", timeout=5).read()
            threading.Thread(target=hit).start()

        def http(url, headers=None, form=None, timeout=15):
            posted.update(form)
            return {"access_token": ACCESS, "refresh_token": REFRESH, "scope": " ".join(cc.GMAIL_SCOPES)}
        with patch.object(cc, "http_json", http), contextlib.redirect_stdout(io.StringIO()):
            token = cc.google_consent({"client_id": "cid", "client_secret": CLIENT_SECRET}, cc.GMAIL_SCOPES, open_browser=browser, timeout=10)
        self.assertEqual(token["refresh_token"], REFRESH)
        self.assertEqual(posted["grant_type"], "authorization_code")
        self.assertEqual(posted["code"], "auth-code-xyz-123")
        self.assertEqual(base64.urlsafe_b64encode(hashlib.sha256(posted["code_verifier"].encode()).digest()).decode().rstrip("="), posted["challenge"])
        self.assertTrue(posted["redirect_uri"].startswith("http://127.0.0.1:"))


class Scopes(unittest.TestCase):
    def test_exact_match_passes(self):
        cc.verify_scopes(" ".join(reversed(cc.YOUTUBE_SCOPES)), cc.YOUTUBE_SCOPES)

    def test_missing_scope_aborts_with_name(self):
        with self.assertRaises(cc.Abort) as ctx:
            cc.verify_scopes(" ".join(cc.YOUTUBE_SCOPES[:3]), cc.YOUTUBE_SCOPES)
        self.assertIn("youtube.force-ssl", str(ctx.exception))

    def test_extra_scope_aborts(self):
        with self.assertRaises(cc.Abort):
            cc.verify_scopes(" ".join(cc.GMAIL_SCOPES) + " https://www.googleapis.com/auth/gmail.readonly", cc.GMAIL_SCOPES)

    def test_youtube_missing_scope_stores_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            aws = FakeAws()
            code, out = run(["youtube"], aws, FakeIo(answers=[client_file(d)]), http=google_http(),
                            consent=fake_consent(" ".join(cc.YOUTUBE_SCOPES[:2])))
        self.assertEqual((code, aws.puts), (1, []))
        self.assertIn("did not grant", out)


class Google(unittest.TestCase):
    def test_youtube_stores_unified_credential(self):
        with tempfile.TemporaryDirectory() as d:
            aws = FakeAws(existing=[cc.YOUTUBE_PARAM])
            code, out = run(["youtube"], aws, FakeIo(answers=[client_file(d), "yes"]),
                            http=google_http(refresh_scope=" ".join(cc.YOUTUBE_SCOPES)), consent=fake_consent(" ".join(cc.YOUTUBE_SCOPES)))
        self.assertEqual(code, 0, out)
        (put,) = aws.puts
        self.assertEqual((put["name"], put["type"], put["overwrite"]), ("/launchlayer/youtube/oauth", "SecureString", True))
        cfg = json.loads(put["value"])
        self.assertEqual((cfg["client_secret"], cfg["refresh_token"], cfg["token_uri"]), (CLIENT_SECRET, REFRESH, cc.GOOGLE_TOKEN))
        self.assertEqual(set(cfg["scopes"]), set(cc.YOUTUBE_SCOPES))
        self.assertIn("LaunchLayer (" + cc.YOUTUBE_CHANNEL + ")", out)

    def test_youtube_wrong_channel_aborts(self):
        with tempfile.TemporaryDirectory() as d:
            aws = FakeAws()
            code, out = run(["youtube"], aws, FakeIo(answers=[client_file(d)]), http=google_http(channel="UCsomeoneelse"),
                            consent=fake_consent(" ".join(cc.YOUTUBE_SCOPES)))
        self.assertEqual((code, aws.puts), (1, []))

    def test_web_client_file_is_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(cc.Abort):
                cc.load_client(client_file(d, kind="web"))

    def test_gmail_wrong_account_aborts_before_storing(self):
        with tempfile.TemporaryDirectory() as d:
            aws = FakeAws()
            code, out = run(["gmail"], aws, FakeIo(answers=[client_file(d), "yes"]), http=google_http(profile_email="someone@gmail.com"),
                            consent=fake_consent(" ".join(cc.GMAIL_SCOPES)))
        self.assertEqual((code, aws.puts, aws.calls), (1, [], []))
        self.assertIn("gmail.com, not admin@launchlayer.in", out)

    def test_gmail_stores_exact_two_scopes(self):
        with tempfile.TemporaryDirectory() as d:
            aws = FakeAws()
            code, out = run(["gmail"], aws, FakeIo(answers=[client_file(d), "yes"]),
                            http=google_http(refresh_scope=" ".join(cc.GMAIL_SCOPES)), consent=fake_consent(" ".join(cc.GMAIL_SCOPES)))
        self.assertEqual(code, 0, out)
        (put,) = aws.puts
        self.assertEqual((put["name"], put["overwrite"]), ("/launchlayer/gmail/send-oauth", False))
        self.assertEqual(json.loads(put["value"])["scopes"], list(cc.GMAIL_SCOPES))

    def test_declined_confirmation_writes_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            aws = FakeAws()
            code, out = run(["gmail"], aws, FakeIo(answers=[client_file(d), "no"]),
                            http=google_http(refresh_scope=" ".join(cc.GMAIL_SCOPES)), consent=fake_consent(" ".join(cc.GMAIL_SCOPES)))
        self.assertEqual(aws.puts, [])
        self.assertIn("Not stored.", out)

    def test_wrong_aws_account_blocks_write(self):
        with tempfile.TemporaryDirectory() as d:
            aws = FakeAws(identity={"Account": "111111111111", "Arn": "arn:aws:iam::111111111111:user/x"})
            code, out = run(["gmail"], aws, FakeIo(answers=[client_file(d), "yes"]),
                            http=google_http(refresh_scope=" ".join(cc.GMAIL_SCOPES)), consent=fake_consent(" ".join(cc.GMAIL_SCOPES)))
        self.assertEqual((code, aws.puts), (1, []))
        self.assertIn("not the LaunchLayer account", out)


class DryRun(unittest.TestCase):
    def test_every_subcommand_dry_run_touches_no_aws(self):
        with tempfile.TemporaryDirectory() as d:
            cases = [
                (["youtube", "--dry-run"], FakeIo(answers=[client_file(d)]), google_http(refresh_scope=" ".join(cc.YOUTUBE_SCOPES)), fake_consent(" ".join(cc.YOUTUBE_SCOPES))),
                (["gmail", "--dry-run"], FakeIo(answers=[client_file(d)]), google_http(refresh_scope=" ".join(cc.GMAIL_SCOPES)), fake_consent(" ".join(cc.GMAIL_SCOPES))),
                (["instagram", "--dry-run"], FakeIo(hidden=[IG_SHORT, IG_APP_SECRET]), instagram_http(), None),
                (["calendly", "--dry-run"], FakeIo(hidden=[CAL_TOKEN]), calendly_http(), None),
            ]
            for argv, io_, http, consent in cases:
                aws = FakeAws()
                code, out = run(argv, aws, io_, http=http, consent=consent)
                self.assertEqual((code, aws.calls), (0, []), argv)
                self.assertIn("Dry run: nothing was written.", out)
                self.assertIn("<redacted", out)
                for s in ALL_SECRETS:
                    self.assertNotIn(s, out)


def instagram_http(me=None, exchange_ok=True, refresh_ok=False):
    def http(url, headers=None, form=None, timeout=15):
        if url.startswith(cc.FB_HOST) or (headers and not headers.get("Authorization", "").startswith("Bearer IGAA")):
            raise cc.HttpFailure(400, None, 190)
        if url.startswith(cc.IG_HOST + "v25.0/me?"):
            assert "access_token" not in url and headers["Authorization"].startswith("Bearer IGAA")
            return me or {"id": "app-scoped", "user_id": cc.IG_ACTOR, "username": "LaunchLayer.Tech", "account_type": "Business"}
        if url.startswith(cc.IG_HOST + "access_token?"):
            q = parse_qs(urlsplit(url).query)
            assert q["grant_type"] == ["ig_exchange_token"] and q["client_secret"] == [IG_APP_SECRET] and q["access_token"] == [IG_SHORT]
            if not exchange_ok:
                raise cc.HttpFailure(400)
            return {"access_token": IG_LONG, "token_type": "bearer", "expires_in": 5184000}
        if url.startswith(cc.IG_HOST + "refresh_access_token?"):
            assert parse_qs(urlsplit(url).query)["grant_type"] == ["ig_refresh_token"]
            if not refresh_ok:
                raise cc.HttpFailure(400)
            return {"access_token": IG_LONG, "token_type": "bearer", "expires_in": 5000000}
        raise AssertionError("unexpected url")
    return http


def calendly_http(url_owner="https://calendly.com/launchlayer-techh"):
    def http(url, headers=None, form=None, timeout=15):
        assert url == cc.CALENDLY_ME and headers == {"Authorization": "Bearer " + CAL_TOKEN}
        return {"resource": {"name": "Shreyo", "email": "launchlayer.techh@gmail.com", "scheduling_url": url_owner,
                             "uri": "https://api.calendly.com/users/ABC"}}
    return http


class Instagram(unittest.TestCase):
    def test_exchange_stores_raw_long_token_and_metadata(self):
        aws = FakeAws()
        code, out = run(["instagram"], aws, FakeIo(answers=["yes"], hidden=[IG_SHORT, IG_APP_SECRET]), http=instagram_http())
        self.assertEqual(code, 0, out)
        token, meta = aws.puts
        self.assertEqual((token["name"], token["type"], token["value"]), (cc.INSTAGRAM_PARAM, "SecureString", IG_LONG))
        self.assertEqual((meta["name"], meta["type"]), ("/launchlayer/instagram/token-meta", "String"))
        m = json.loads(meta["value"])
        self.assertEqual((m["api_host"], m["expiry_source"], m["user_id"]), ("graph.instagram.com", "exchange", cc.IG_ACTOR))
        self.assertEqual(m["expires_at"], (NOW + timedelta(days=60)).isoformat(timespec="seconds"))
        for s in (IG_SHORT, IG_LONG, IG_APP_SECRET):
            self.assertNotIn(s, meta["value"])
            self.assertNotIn(s, out)
        self.assertIn("Token valid for about 60 days", out)

    def test_dashboard_long_lived_token_needs_explicit_confirmation(self):
        aws = FakeAws()
        code, out = run(["instagram"], aws, FakeIo(answers=["no"], hidden=[IG_SHORT, ""]), http=instagram_http(exchange_ok=False))
        self.assertEqual((code, aws.puts), (1, []))
        aws = FakeAws()
        code, out = run(["instagram"], aws, FakeIo(answers=["yes", "yes"], hidden=[IG_SHORT, ""]), http=instagram_http(exchange_ok=False))
        self.assertEqual(code, 0, out)
        self.assertEqual(aws.puts[0]["value"], IG_SHORT)
        self.assertEqual(json.loads(aws.puts[1]["value"])["expiry_source"], "estimated")

    def test_wrong_account_and_facebook_tokens_rejected(self):
        aws = FakeAws()
        code, _ = run(["instagram"], aws, FakeIo(hidden=[IG_SHORT]), http=instagram_http(me={"user_id": "999", "username": "other"}))
        self.assertEqual((code, aws.puts), (1, []))
        code, out = run(["instagram"], aws, FakeIo(hidden=["EAAB" + "x" * 40]), http=instagram_http())
        self.assertEqual((code, aws.puts), (1, []))
        self.assertIn("did not accept this token on any Instagram API", out)

    def test_me_response_wrapped_in_data_is_accepted(self):
        aws = FakeAws()
        wrapped = {"data": [{"user_id": cc.IG_ACTOR, "username": "launchlayer.tech", "account_type": "Business"}]}
        code, out = run(["instagram", "--dry-run"], aws, FakeIo(hidden=[IG_SHORT, IG_APP_SECRET]), http=instagram_http(me=wrapped))
        self.assertEqual(code, 0, out)


class Calendly(unittest.TestCase):
    def test_stores_raw_token_and_prints_domain_only(self):
        aws = FakeAws(existing=[cc.CALENDLY_PARAM])
        code, out = run(["calendly"], aws, FakeIo(answers=["yes"], hidden=[CAL_TOKEN]), http=calendly_http())
        self.assertEqual(code, 0, out)
        self.assertEqual(aws.puts[0]["value"], CAL_TOKEN)
        self.assertIn("email at gmail.com", out)
        self.assertNotIn("launchlayer.techh@gmail.com", out)

    def test_other_calendly_account_rejected(self):
        aws = FakeAws()
        code, _ = run(["calendly"], aws, FakeIo(hidden=[CAL_TOKEN]), http=calendly_http("https://calendly.com/someone"))
        self.assertEqual((code, aws.puts), (1, []))


class Check(unittest.TestCase):
    def test_invalid_aws_login_is_plain_language(self):
        aws = FakeAws(fail="An error occurred (InvalidClientTokenId) when calling the GetCallerIdentity operation: The security token included in the request is invalid.")
        code, out = run(["check"], aws, FakeIo())
        self.assertEqual(code, 2)
        self.assertIn("aws configure sso", out)
        self.assertIn("aws login", out)
        self.assertNotIn("Traceback", out)

    def test_missing_cli_is_plain_language(self):
        aws = cc.Aws(run=Mock(), which=lambda name: None)
        code, out = run(["check"], aws, FakeIo())
        self.assertEqual(code, 2)
        self.assertIn("brew install awscli", out)

    def test_lists_names_versions_and_instagram_expiry_warning(self):
        aws = FakeAws(existing=[cc.YOUTUBE_PARAM, cc.INSTAGRAM_PARAM, cc.INSTAGRAM_META_PARAM])
        aws.plain[cc.INSTAGRAM_META_PARAM] = json.dumps({"expires_at": (NOW + timedelta(days=9)).isoformat(), "expiry_source": "exchange"})
        code, out = run(["check"], aws, FakeIo())
        self.assertEqual(code, 0)
        self.assertIn("[present] /launchlayer/youtube/oauth", out)
        self.assertIn("[missing] /launchlayer/gmail/send-oauth", out)
        self.assertIn("WARNING: Instagram token expires", out)
        self.assertNotIn("put", aws.calls)


class AwsCli(unittest.TestCase):
    @unittest.skipUnless(os.name == "posix", "POSIX mode bits. Windows ACLs covered by WindowsAcl")
    def test_put_passes_secret_only_through_a_0600_file(self):
        seen = {}

        def fake_run(cmd, **kw):
            path = cmd[cmd.index("--cli-input-json") + 1][len("file://"):]
            seen["cmd"], seen["mode"] = cmd, stat.S_IMODE(os.stat(path).st_mode)
            seen["body"], seen["path"], seen["env"] = json.loads(Path(path).read_text()), path, kw["env"]
            return SimpleNamespace(returncode=0, stdout='{"Version": 4, "Tier": "Standard"}', stderr="")
        aws = cc.Aws(run=fake_run, which=lambda name: "/usr/bin/aws")
        out = aws.put(cc.CALENDLY_PARAM, CAL_TOKEN, "SecureString", True, "desc")
        self.assertEqual(out["Version"], 4)
        self.assertEqual(seen["mode"], 0o600)
        self.assertFalse(any(CAL_TOKEN in part for part in seen["cmd"]))
        self.assertFalse(any(CAL_TOKEN in v for v in seen["env"].values()))
        self.assertEqual(seen["cmd"][1:3], ["ssm", "put-parameter"])
        self.assertEqual(seen["cmd"][0], "/usr/bin/aws")
        self.assertIn("ap-south-1", seen["cmd"])
        self.assertEqual(seen["body"], {"Name": cc.CALENDLY_PARAM, "Value": CAL_TOKEN, "Type": "SecureString", "Overwrite": True,
                                        "Tier": "Standard", "Description": "desc"})
        self.assertFalse(os.path.exists(seen["path"]))
        self.assertFalse(os.path.exists(os.path.dirname(seen["path"])))

    def test_failed_put_still_removes_file_and_redacts(self):
        seen = {}

        def fake_run(cmd, **kw):
            if "--cli-input-json" not in cmd:
                # Windows ACL checks run before the mock SSM request.
                from test_connect_health import FakeWindows
                return FakeWindows()(cmd, **kw)
            seen["path"] = cmd[cmd.index("--cli-input-json") + 1][len("file://"):]
            return SimpleNamespace(returncode=255, stdout="", stderr="ValidationException " + CAL_TOKEN)
        cc.REDACT.add(CAL_TOKEN)
        with self.assertRaises(cc.AwsFailure) as ctx:
            cc.Aws(run=fake_run, which=lambda n: "/usr/bin/aws").put(cc.CALENDLY_PARAM, CAL_TOKEN, "SecureString", False, "d")
        self.assertNotIn(CAL_TOKEN, str(ctx.exception))
        self.assertFalse(os.path.exists(seen["path"]))

    def test_check_never_decrypts(self):
        cmds = []

        def fake_run(cmd, **kw):
            cmds.append(cmd)
            if "get-caller-identity" in cmd:
                return SimpleNamespace(returncode=0, stdout=json.dumps({"Account": cc.ACCOUNT, "Arn": "arn:aws:iam::197517025619:user/o"}), stderr="")
            if "describe-parameters" in cmd:
                return SimpleNamespace(returncode=0, stdout=json.dumps({"Parameters": [{"Name": cc.INSTAGRAM_META_PARAM, "Type": "String", "Version": 1}]}), stderr="")
            return SimpleNamespace(returncode=0, stdout=json.dumps({"Parameter": {"Type": "String", "Value": json.dumps({"expires_at": "2027-01-30T00:00:00+00:00"})}}), stderr="")
        code, out = run(["check"], cc.Aws(run=fake_run, which=lambda n: "/usr/bin/aws"), FakeIo())
        self.assertEqual(code, 0)
        self.assertFalse(any("--with-decryption" in c for c in cmds))
        self.assertIn("Instagram token expires 2027-01-30", out)


class ConsumersParseWrittenShapes(unittest.TestCase):
    """Feed exactly what the helper writes into the real Lambda parsers."""

    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as d:
            aws = FakeAws()
            run(["youtube"], aws, FakeIo(answers=[client_file(d), "yes"]),
                http=google_http(refresh_scope=" ".join(cc.YOUTUBE_SCOPES)), consent=fake_consent(" ".join(cc.YOUTUBE_SCOPES)))
            run(["gmail"], aws, FakeIo(answers=[client_file(d), "yes"]),
                http=google_http(refresh_scope=" ".join(cc.GMAIL_SCOPES)), consent=fake_consent(" ".join(cc.GMAIL_SCOPES)))
        run(["instagram"], aws, FakeIo(answers=["yes"], hidden=[IG_SHORT, IG_APP_SECRET]), http=instagram_http())
        run(["calendly"], aws, FakeIo(answers=["yes"], hidden=[CAL_TOKEN]), http=calendly_http())
        cls.written = {p["name"]: p for p in aws.puts}

    def ssm(self):
        def get_parameter(Name, WithDecryption=False):
            p = self.written[Name]
            return {"Parameter": {"Type": p["type"], "Value": p["value"]}}
        return SimpleNamespace(get_parameter=get_parameter)

    def test_all_five_parameters_written(self):
        self.assertEqual(set(self.written), {cc.YOUTUBE_PARAM, cc.GMAIL_PARAM, cc.INSTAGRAM_PARAM, cc.INSTAGRAM_META_PARAM, cc.CALENDLY_PARAM})

    def test_youtube_analytics_collector_reads_unified_name(self):
        import chat
        forms = []

        def read(url, headers=None, form=None):
            if form is not None:
                forms.append(form)
                return {"access_token": "at"}
            if "/channels?" in url:
                return {"items": [{"id": chat.YT_CHANNEL, "statistics": {}, "contentDetails": {"relatedPlaylists": {"uploads": "UU1"}}}]}
            if "/playlistItems?" in url:
                return {"items": []}
            return {"columnHeaders": [], "rows": []}
        result = chat.analytics_youtube(chat.analytics_secret_loader(self.ssm()), read, NOW)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(forms[0], {"client_id": "123-abc.apps.googleusercontent.com", "client_secret": CLIENT_SECRET,
                                    "refresh_token": REFRESH, "grant_type": "refresh_token"})

    def test_hawkeye_upload_scope_check_accepts_stored_scopes(self):
        import hawkeye
        out = hawkeye._publish_youtube_official(self.ssm(), {"fingerprint": "f" * 64}, NOW, http_fn=Mock())
        self.assertEqual(out["status"], "MISSING_MEDIA")

    def test_captain_america_youtube_and_instagram_readers(self):
        import captain_america as ca
        seen = []

        def read(url, token=None, form=None):
            seen.append((url, token, form))
            if form is not None:
                return {"access_token": "at"}
            if "/channels?" in url:
                return {"items": [{"id": ca.CHANNEL}]}
            if url.startswith(ca.IG_BASE + "me?"):
                return {"user_id": ca.IG_ACTOR, "username": "launchlayer.tech"}
            return {"items": [], "data": []}
        ca.youtube(self.ssm(), NOW, read=read)
        self.assertEqual(seen[0][2]["refresh_token"], REFRESH)
        ca._collect_raw_instagram(self.ssm(), NOW, read=read)
        self.assertTrue(any(t == IG_LONG and u.startswith("https://graph.instagram.com/v25.0/me?") for u, t, _ in seen))

    def test_instagram_analytics_reads_raw_token_and_warns_near_expiry(self):
        import chat
        loader = chat.analytics_secret_loader(self.ssm())
        self.assertEqual(loader(chat.ANALYTICS_PARAMS["instagram"]), IG_LONG)
        self.assertIsNone(chat.analytics_ig_token_note(loader, NOW))
        note = chat.analytics_ig_token_note(loader, NOW + timedelta(days=50))
        self.assertIn("expires in 10 days", note)
        self.assertIn("expired", chat.analytics_ig_token_note(loader, NOW + timedelta(days=61)))

    def test_gmail_transport_accepts_stored_credential(self):
        import gmail_outbound as o
        cfg = json.loads(self.written[cc.GMAIL_PARAM]["value"])

        def request(url, headers=None, data=None):
            if url == o.TOKEN:
                return {"access_token": "at", "scope": " ".join(cc.GMAIL_SCOPES)}
            return {"emailAddress": "admin@launchlayer.in"}
        transport = o.load_transport(self.ssm(), request=request)
        self.assertEqual(transport.identity(), "admin@launchlayer.in")
        self.assertEqual(set(cfg["scopes"]), o.SCOPES)

    def test_calendly_raw_token_works_for_every_reader(self):
        import daredevil
        import vision
        self.assertEqual(daredevil.calendly_token(self.ssm()), CAL_TOKEN)
        self.assertEqual(vision.credential(self.ssm(), "/launchlayer/calendly/read-token"), CAL_TOKEN)
        legacy = SimpleNamespace(get_parameter=lambda Name, WithDecryption=False: {"Parameter": {"Type": "SecureString", "Value": json.dumps({"access_token": CAL_TOKEN})}})
        self.assertEqual(daredevil.calendly_token(legacy), CAL_TOKEN)


if __name__ == "__main__":
    unittest.main()
