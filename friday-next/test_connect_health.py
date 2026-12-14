"""connect_credentials.py: Windows ACL protection, secret hygiene, read-only `health` command and legacy-name scan.

Every network and AWS call is mocked. Nothing here reads real SSM or contacts a provider."""
import contextlib
import getpass
import io
import json
import os
import re
import stat
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
for folder in ("scripts", "friday-next", "bootstrap"):
    if str(ROOT / folder) not in sys.path:
        sys.path.append(str(ROOT / folder))

import connect_credentials as cc
from test_connect_credentials import (ACCESS, CAL_TOKEN, CLIENT_SECRET, IG_APP_SECRET, IG_LONG, IG_SHORT, NOW, REFRESH,
                                      FakeAws, FakeIo, client_file, fake_consent, google_http, run)

SECRETS = (CLIENT_SECRET, REFRESH, ACCESS, IG_LONG, IG_SHORT, IG_APP_SECRET, CAL_TOKEN)
SID = "S-1-5-21-1111111111-2222222222-3333333333-1001"


class FakeWindows:
    """Emulates whoami, icacls and aws on a Windows machine and records every command."""

    def __init__(self, acl_after="C:\\t\\input.json DESKTOP\\me:(F)\n\nSuccessfully processed 1 files", icacls_rc=0, whoami_out=None):
        self.cmds = []
        self.events = []
        self.acl_after = acl_after
        self.icacls_rc = icacls_rc
        self.whoami_out = whoami_out if whoami_out is not None else '"desktop\\me","%s"\n' % SID
        self.written = None

    def __call__(self, cmd, **kw):
        self.cmds.append(list(cmd))
        exe = os.path.basename(cmd[0]).lower()
        if exe == "whoami":
            return SimpleNamespace(returncode=0, stdout=self.whoami_out, stderr="")
        if exe == "icacls":
            self.events.append("icacls-grant" if "/grant:r" in cmd else "icacls-list")
            return SimpleNamespace(returncode=self.icacls_rc, stdout=self.acl_after if "/grant:r" not in cmd else "", stderr="")
        if "--cli-input-json" not in cmd:
            return SimpleNamespace(returncode=0, stdout="{}", stderr="")
        path = cmd[cmd.index("--cli-input-json") + 1][len("file://"):]
        self.events.append("aws")
        self.written = Path(path).read_bytes()
        return SimpleNamespace(returncode=0, stdout='{"Version": 1}', stderr="")


class WindowsAcl(unittest.TestCase):
    def put(self, fake):
        with patch.object(cc, "IS_WINDOWS", True):
            return cc.Aws(run=fake, which=lambda n: "C:\\Program Files\\Amazon\\AWSCLIV2\\aws.exe").put(
                cc.CALENDLY_PARAM, CAL_TOKEN, "SecureString", False, "d")

    def test_folder_and_file_are_locked_to_current_user_sid_before_secret_is_written(self):
        fake = FakeWindows()
        self.put(fake)
        grants = [c for c in fake.cmds if os.path.basename(c[0]).lower() == "icacls" and "/grant:r" in c]
        self.assertEqual(len(grants), 2)
        self.assertIn("*%s:(OI)(CI)F" % SID, grants[0])
        self.assertIn("*%s:F" % SID, grants[1])
        for c in grants:
            self.assertIn("/inheritance:r", c)
        self.assertEqual(fake.events, ["icacls-grant", "icacls-list", "icacls-grant", "icacls-list", "aws"])
        self.assertIn(CAL_TOKEN.encode(), fake.written)

    def test_no_secret_in_any_command_line(self):
        fake = FakeWindows()
        self.put(fake)
        for cmd in fake.cmds:
            self.assertFalse(any(CAL_TOKEN in part for part in cmd), cmd)
        self.assertTrue(fake.cmds[-1][0].endswith("aws.exe"))

    def test_temp_files_are_removed_after_a_windows_put(self):
        made = []
        real = cc.tempfile.mkdtemp

        def spy(*a, **k):
            made.append(real(*a, **k))
            return made[-1]
        with patch.object(cc.tempfile, "mkdtemp", spy):
            self.put(FakeWindows())
        self.assertEqual(len(made), 1)
        self.assertFalse(os.path.exists(made[0]))

    def test_fails_closed_when_icacls_fails(self):
        fake = FakeWindows(icacls_rc=5)
        with self.assertRaises(cc.Abort):
            self.put(fake)
        self.assertNotIn("aws", fake.events)
        self.assertIsNone(fake.written)

    def test_fails_closed_when_acl_still_grants_everyone_or_users(self):
        for listing in ("C:\\t DESKTOP\\me:(F)\n Everyone:(R)\n",
                        "C:\\t DESKTOP\\me:(F)\n BUILTIN\\Users:(RX)\n",
                        "C:\\t DESKTOP\\me:(F)\n NT AUTHORITY\\SYSTEM:(F)\n",
                        "C:\\t\n"):
            fake = FakeWindows(acl_after=listing)
            with self.assertRaises(cc.Abort, msg=listing):
                self.put(fake)
            self.assertNotIn("aws", fake.events)

    def test_fails_closed_when_user_cannot_be_identified(self):
        for out in ("", "garbage\n", '"desktop\\me","not-a-sid"\n'):
            fake = FakeWindows(whoami_out=out)
            with self.assertRaises(cc.Abort):
                self.put(fake)
            self.assertNotIn("aws", fake.events)

    def test_acl_parser_accepts_only_a_single_private_entry(self):
        self.assertTrue(cc.acl_is_private("C:\\Users\\A B\\x.json DESKTOP\\me:(F)\n\nSuccessfully processed 1 files"))
        self.assertTrue(cc.acl_is_private("C:\\x desktop\\me:(OI)(CI)(F)"))
        self.assertFalse(cc.acl_is_private("C:\\x a:(F)\n b:(R)"))
        self.assertFalse(cc.acl_is_private("C:\\x Everyone:(F)"))
        self.assertFalse(cc.acl_is_private(""))

    def test_windows_aws_cli_path_with_spaces_is_one_argument(self):
        fake = FakeWindows()
        with patch.object(cc, "IS_WINDOWS", True):
            cc.Aws(run=fake, which=lambda n: "C:\\Program Files\\Amazon\\AWSCLIV2\\aws.exe").identity()
        self.assertEqual(fake.cmds[0][0], "C:\\Program Files\\Amazon\\AWSCLIV2\\aws.exe")
        self.assertEqual(fake.cmds[0][1:3], ["sts", "get-caller-identity"])


@unittest.skipUnless(os.name == "posix", "POSIX file modes. Windows ACLs covered by WindowsAcl")
class PosixPrivateFiles(unittest.TestCase):
    def test_lock_down_sets_and_verifies_modes(self):
        with tempfile.TemporaryDirectory() as d:
            sub = Path(d) / "s"
            sub.mkdir(mode=0o755)
            f = sub / "f"
            f.write_bytes(b"x")
            os.chmod(f, 0o644)
            cc.lock_down(str(sub), True)
            cc.lock_down(str(f), False)
            self.assertEqual(stat.S_IMODE(os.stat(sub).st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(os.stat(f).st_mode), 0o600)

    def test_put_leaves_nothing_behind_and_file_was_0600(self):
        seen = {}

        def fake_run(cmd, **kw):
            path = cmd[cmd.index("--cli-input-json") + 1][len("file://"):]
            seen["path"] = path
            seen["file"] = stat.S_IMODE(os.stat(path).st_mode)
            seen["dir"] = stat.S_IMODE(os.stat(os.path.dirname(path)).st_mode)
            return SimpleNamespace(returncode=0, stdout="{}", stderr="")
        cc.Aws(run=fake_run, which=lambda n: "/usr/bin/aws").put(cc.CALENDLY_PARAM, CAL_TOKEN, "SecureString", False, "d")
        self.assertEqual((seen["file"], seen["dir"]), (0o600, 0o700))
        self.assertFalse(os.path.exists(os.path.dirname(seen["path"])))


class Hygiene(unittest.TestCase):
    def test_hidden_prompt_that_would_echo_is_refused(self):
        def echoing(prompt):
            import warnings
            warnings.warn("Can not control echo on the terminal.", getpass.GetPassWarning)
            return "should-never-be-read"
        with self.assertRaises(cc.Abort) as ctx:
            cc.Io(hidden=echoing).secret("token: ")
        self.assertIn("cannot hide", str(ctx.exception))

    def test_no_subcommand_accepts_a_secret_on_the_command_line(self):
        parser = cc.parser()
        options = set()
        for action in parser._subparsers._group_actions[0].choices.values():
            for a in action._actions:
                options.update(a.option_strings)
                if a.dest not in ("only", "help", "dry_run"):
                    self.fail("unexpected argument " + a.dest)
                if a.dest == "dry_run":
                    self.assertEqual(a.nargs, 0)
        self.assertLessEqual(options, {"-h", "--help", "--dry-run", "--only"})

    def test_source_never_prints_or_logs_directly_and_never_uses_shell(self):
        src = (ROOT / "scripts" / "connect_credentials.py").read_text()
        self.assertEqual(len(re.findall(r"(?<![\w.])print\(", src)), 1)  # the single print is inside say()
        self.assertNotIn("import logging", src)
        self.assertNotIn("shell=True", src)
        self.assertNotIn("os.system", src)
        self.assertNotIn("--value", src)
        self.assertNotIn("--from-argv", src)

    def test_unprintable_characters_do_not_crash_a_legacy_console(self):
        raw = io.BytesIO()
        stream = io.TextIOWrapper(raw, encoding="cp1252", errors="strict")
        with patch.object(sys, "stdout", stream), patch.object(sys, "stderr", stream):
            cc.harden_streams()
            cc.say("channel \u4e2d\u6587 ok")
            stream.flush()
        self.assertIn(b"channel", raw.getvalue())

    def test_dragged_powershell_path_is_accepted(self):
        with tempfile.TemporaryDirectory() as d:
            path = client_file(d)
            for text in (path, '"%s"' % path, "'%s'" % path, "& '%s'" % path, '  & "%s"  ' % path):
                self.assertEqual(cc.load_client(text)["client_id"], "123-abc.apps.googleusercontent.com")

    def test_windows_does_not_print_a_misleading_chmod_tip(self):
        with tempfile.TemporaryDirectory() as d:
            path = client_file(d)
            os.chmod(path, 0o644)
            out = io.StringIO()
            with patch.object(cc, "IS_WINDOWS", True), contextlib.redirect_stdout(out):
                cc.load_client(path)
            self.assertNotIn("chmod", out.getvalue())

    def test_get_secret_refuses_unknown_names(self):
        aws = cc.Aws(run=lambda *a, **k: self.fail("must not call aws"), which=lambda n: "/usr/bin/aws")
        with self.assertRaises(cc.Abort):
            aws.get_secret("/launchlayer/publora/secure-key")

    def test_aws_windows_hint_uses_powershell_syntax(self):
        with patch.object(cc, "IS_WINDOWS", True):
            fix = cc.aws_fix()
        self.assertIn("$env:AWS_PROFILE", fix)
        self.assertIn("aws login", fix)
        self.assertNotIn("export AWS_PROFILE", fix)


# ------------------------------------------------------------------ health

YT_ALL = " ".join(cc.YOUTUBE_SCOPES)
GM_ALL = " ".join(cc.GMAIL_SCOPES)
READ = "https://www.googleapis.com/auth/gmail.readonly"


def yt_cfg(**over):
    cfg = {"client_id": "123-abc.apps.googleusercontent.com", "client_secret": CLIENT_SECRET, "refresh_token": REFRESH,
           "token_uri": cc.GOOGLE_TOKEN, "scopes": list(cc.YOUTUBE_SCOPES), "channel_id": cc.YOUTUBE_CHANNEL,
           "created_at": (NOW - timedelta(days=30)).isoformat()}
    cfg.update(over)
    return cfg


class HealthAws(FakeAws):
    def __init__(self, secrets=None, meta=None, **kw):
        super().__init__(**kw)
        self.secrets = secrets or {}
        self.decrypted = []
        if meta is not None:
            self.plain[cc.INSTAGRAM_META_PARAM] = json.dumps(meta)

    def get_secret(self, name):
        if name not in cc.SECRET_NAMES:
            raise cc.Abort("Refusing to decrypt an unexpected parameter.")
        self.calls.append("get_secret")
        self.decrypted.append(name)
        if name not in self.secrets:
            return None
        item = {"Type": "SecureString", "Version": 2, "LastModifiedDate": "2026-12-01", "Value": self.secrets[name]}
        cc.register_secret_text(item["Value"])
        return item

    def get_plain(self, name):
        self.calls.append("get_plain")
        if name not in self.plain:
            raise cc.AwsFailure("ParameterNotFound")
        return self.plain[name]


def good_secrets():
    return {cc.YOUTUBE_PARAM: json.dumps(yt_cfg()),
            cc.GMAIL_PARAM: json.dumps(yt_cfg(scopes=list(cc.GMAIL_SCOPES), account=cc.GMAIL_MAILBOX)),
            cc.GMAIL_READ_PARAM: json.dumps(yt_cfg(scopes=[READ])),
            cc.INSTAGRAM_PARAM: IG_LONG, cc.CALENDLY_PARAM: CAL_TOKEN}


def good_meta(days=40):
    return {"expires_at": (NOW + timedelta(days=days)).isoformat(), "expiry_source": "exchange"}


class FakeNet:
    """One mock for every provider. Records each request so tests can prove read-only behaviour."""

    def __init__(self, yt_scope=YT_ALL, send_scope=GM_ALL, read_scope=READ, mailbox="admin@launchlayer.in", channel=cc.YOUTUBE_CHANNEL,
                 refresh_error=None, ig_me_error=None, ig_denied=(), cal_url="https://calendly.com/launchlayer-techh", cal_error=None,
                 analytics_error=None):
        self.__dict__.update(locals())
        self.requests = []

    def __call__(self, url, headers=None, form=None, timeout=15):
        self.requests.append((url, form, headers))
        if url == cc.GOOGLE_TOKEN:
            assert form["grant_type"] == "refresh_token"
            if self.refresh_error:
                raise cc.HttpFailure(400, self.refresh_error)
            scope = {REFRESH: None}.get(form["refresh_token"])
            by_client = {"yt": self.yt_scope}
            return {"access_token": ACCESS, "expires_in": 3599, "scope": self.current_scope, "token_type": "Bearer"}
        assert form is None, "only the token endpoint may receive a POST"
        if url.startswith("https://www.googleapis.com/youtube/v3/channels"):
            return {"items": [{"id": self.channel, "snippet": {"title": "LaunchLayer"}}]}
        if url.startswith(cc.YT_ANALYTICS):
            if self.analytics_error:
                raise cc.HttpFailure(403)
            return {"rows": [[1]]}
        if url.endswith("/users/me/profile"):
            return {"emailAddress": self.mailbox}
        if url.startswith(cc.IG_HOST + "v25.0/me?"):
            if self.ig_me_error:
                raise cc.HttpFailure(400, None, 190)
            return {"user_id": cc.IG_ACTOR, "username": "launchlayer.tech", "account_type": "Business"}
        if url.startswith(cc.IG_HOST):
            for needle in self.ig_denied:
                if needle in url:
                    raise cc.HttpFailure(400, None, 10)
            if "/media?" in url:
                return {"data": [{"id": "17900000000000001"}]}
            return {"data": []}
        if url.startswith(cc.CALENDLY_ME):
            if self.cal_error:
                raise cc.HttpFailure(401)
            return {"resource": {"name": "Shreyo", "email": "someone@gmail.com", "scheduling_url": self.cal_url,
                                 "uri": "https://api.calendly.com/users/ABC-1"}}
        if url.startswith("https://api.calendly.com/scheduled_events"):
            return {"collection": []}
        raise AssertionError("unexpected url " + url)


def health(aws, net, only=None):
    argv = ["health"] + (["--only"] + only if only else [])
    # Pick the scope Google reports for each credential by looking at which client is refreshing.
    orig = net.__call__

    def router(url, headers=None, form=None, timeout=15):
        if url == cc.GOOGLE_TOKEN:
            net.current_scope = {"yt": net.yt_scope, "send": net.send_scope, "read": net.read_scope}[router.which]
        return orig(url, headers, form, timeout)
    router.which = "yt"
    seq = {"youtube": "yt", "gmail": "send", "gmail-read": "read"}

    def route(name):
        router.which = seq.get(name, "yt")
    real = dict(cc.HEALTH)
    wrapped = {k: (lambda a, n, r, f=v, k=k: (route(k), f(a, n, r))[1]) for k, v in real.items()}
    with patch.dict(cc.HEALTH, wrapped):
        return run(argv, aws, FakeIo(), http=router)


class Health(unittest.TestCase):
    def test_all_healthy_reports_identity_permissions_and_expiry(self):
        aws, net = HealthAws(good_secrets(), meta=good_meta(40)), FakeNet()
        code, out = health(aws, net)
        self.assertEqual(code, 0, out)
        for expected in ("channel identity: LaunchLayer (%s)" % cc.YOUTUBE_CHANNEL, "mailbox identity: admin@launchlayer.in",
                         "granted permissions: gmail.send, gmail.metadata", "granted permissions: gmail.readonly",
                         "account @launchlayer.tech, id %s, Business" % cc.IG_ACTOR, "expires %s (40 days left)" % (NOW + timedelta(days=40)).date(),
                         "personal access tokens do not expire", "email at gmail.com", "YouTube Analytics API answered",
                         "instagram_business_content_publish: granted", "instagram_business_manage_comments: granted"):
            self.assertIn(expected, out)
        self.assertIn("0 failed", out)

    def test_output_never_contains_a_secret_or_a_full_email(self):
        aws, net = HealthAws(good_secrets(), meta=good_meta()), FakeNet()
        _, out = health(aws, net)
        for secret in SECRETS + ("someone@gmail.com",):
            self.assertNotIn(secret, out)

    def test_read_only_no_writes_and_no_provider_mutations(self):
        aws, net = HealthAws(good_secrets(), meta=good_meta()), FakeNet()
        health(aws, net)
        self.assertEqual(aws.puts, [])
        self.assertNotIn("put", aws.calls)
        posts = [(u, f) for u, f, _ in net.requests if f is not None]
        self.assertTrue(posts)
        for url, form in posts:
            self.assertEqual(url, cc.GOOGLE_TOKEN)
            self.assertEqual(form["grant_type"], "refresh_token")
        for url, form, _ in net.requests:
            self.assertFalse(any(w in url for w in ("media_publish", "/messages", "/replies", "messages/send", "/upload/", "refresh_access_token", "access_token?")), url)
            self.assertNotIn("access_token=", url)

    def test_only_the_five_known_credentials_are_decrypted(self):
        aws, net = HealthAws(good_secrets(), meta=good_meta()), FakeNet()
        health(aws, net)
        self.assertEqual(set(aws.decrypted), set(cc.SECRET_NAMES))
        self.assertNotIn(cc.YOUTUBE_LEGACY_PARAM, aws.decrypted)
        self.assertNotIn(cc.INSTAGRAM_META_PARAM, aws.decrypted)

    def test_instagram_missing_meta_is_a_warning_not_a_failure(self):
        aws, net = HealthAws(good_secrets()), FakeNet()
        code, out = health(aws, net, only=["instagram"])
        self.assertEqual(code, 0, out)
        self.assertIn("expiry unknown", out)
        self.assertIn("token-meta is missing", out)

    def test_instagram_expiry_warning_and_expired_failure(self):
        code, out = health(HealthAws(good_secrets(), meta=good_meta(9)), FakeNet(), only=["instagram"])
        self.assertEqual(code, 0)
        self.assertIn("[WARN] expiry: expires", out)
        self.assertIn("Renew now", out)
        code, out = health(HealthAws(good_secrets(), meta=good_meta(-3)), FakeNet(), only=["instagram"])
        self.assertEqual(code, 3)
        self.assertIn("EXPIRED", out)

    def test_instagram_missing_permissions_are_reported_per_permission(self):
        net = FakeNet(ig_denied=("/insights", "/conversations"))
        code, out = health(HealthAws(good_secrets(), meta=good_meta()), net, only=["instagram"])
        self.assertEqual(code, 0, out)
        self.assertIn("[WARN] instagram_business_manage_insights: NOT granted", out)
        self.assertIn("[INFO] instagram_business_manage_messages: NOT granted", out)
        self.assertIn("DM replies stay OFF", out)

    def test_instagram_rejected_token_fails(self):
        code, out = health(HealthAws(good_secrets(), meta=good_meta()), FakeNet(ig_me_error=True), only=["instagram"])
        self.assertEqual(code, 3)
        self.assertIn("invalid, expired or revoked", out)

    def test_instagram_json_envelope_or_facebook_style_value_fails(self):
        secrets = good_secrets()
        secrets[cc.INSTAGRAM_PARAM] = json.dumps({"access_token": IG_LONG})
        code, out = health(HealthAws(secrets, meta=good_meta()), FakeNet(), only=["instagram"])
        self.assertEqual(code, 3)
        self.assertIn("neither a raw Instagram Login token nor a schema-2", out)
        self.assertNotIn(IG_LONG, out)

    def test_youtube_refresh_revoked_and_missing_scope_and_wrong_channel(self):
        code, out = health(HealthAws(good_secrets()), FakeNet(refresh_error="invalid_grant"), only=["youtube"])
        self.assertEqual(code, 3)
        self.assertIn("invalid_grant", out)
        self.assertIn("'Testing'", out)
        code, out = health(HealthAws(good_secrets()), FakeNet(yt_scope=" ".join(cc.YOUTUBE_SCOPES[:2])), only=["youtube"])
        self.assertEqual(code, 3)
        self.assertIn("permissions missing: youtube.force-ssl, youtube.upload", out)
        code, out = health(HealthAws(good_secrets()), FakeNet(channel="UCother"), only=["youtube"])
        self.assertEqual(code, 3)
        self.assertIn("different YouTube channel", out)

    def test_youtube_stored_scope_list_missing_upload_fails(self):
        secrets = good_secrets()
        secrets[cc.YOUTUBE_PARAM] = json.dumps(yt_cfg(scopes=list(cc.YOUTUBE_SCOPES[:2])))
        code, out = health(HealthAws(secrets), FakeNet(), only=["youtube"])
        self.assertEqual(code, 3)
        self.assertIn("stored scope list is missing: youtube.upload, youtube.force-ssl", out)

    def test_youtube_recent_credential_warns_about_testing_mode(self):
        secrets = good_secrets()
        secrets[cc.YOUTUBE_PARAM] = json.dumps(yt_cfg(created_at=(NOW - timedelta(days=2)).isoformat()))
        code, out = health(HealthAws(secrets), FakeNet(), only=["youtube"])
        self.assertEqual(code, 0)
        self.assertIn("[WARN] credential stored 2 days ago", out)

    def test_gmail_wrong_mailbox_and_extra_scope_fail(self):
        code, out = health(HealthAws(good_secrets()), FakeNet(mailbox="someone@gmail.com"), only=["gmail"])
        self.assertEqual(code, 3)
        self.assertIn("an account at gmail.com, not admin@launchlayer.in", out)
        code, out = health(HealthAws(good_secrets()), FakeNet(send_scope=GM_ALL + " https://www.googleapis.com/auth/gmail.readonly"), only=["gmail"])
        self.assertEqual(code, 3)
        self.assertIn("extra permissions granted: gmail.readonly", out)

    def test_calendly_legacy_json_warns_and_revoked_token_fails(self):
        secrets = good_secrets()
        secrets[cc.CALENDLY_PARAM] = json.dumps({"access_token": CAL_TOKEN})
        code, out = health(HealthAws(secrets), FakeNet(), only=["calendly"])
        self.assertEqual(code, 0)
        self.assertIn("legacy JSON", out)
        code, out = health(HealthAws(good_secrets()), FakeNet(cal_error=True), only=["calendly"])
        self.assertEqual(code, 3)
        self.assertIn("revoked", out)

    def test_missing_credentials_are_failures_with_the_fix(self):
        code, out = health(HealthAws({}), FakeNet())
        self.assertEqual(code, 3)
        self.assertEqual(out.count("is not stored"), 5)

    def test_wrong_aws_account_and_broken_login(self):
        aws = HealthAws(good_secrets(), identity={"Account": "111111111111", "Arn": "arn:aws:iam::111111111111:user/x"})
        code, out = health(aws, FakeNet())
        self.assertEqual(code, 1)
        self.assertEqual(aws.decrypted, [])
        aws = HealthAws(good_secrets(), fail="InvalidClientTokenId")
        code, out = health(aws, FakeNet())
        self.assertEqual(code, 2)
        self.assertIn("aws login", out)

    def test_unexpected_error_in_one_check_does_not_hide_the_others(self):
        class Boom(FakeNet):
            def __call__(self, url, headers=None, form=None, timeout=15):
                if url.startswith(cc.CALENDLY_ME):
                    raise RuntimeError("secret " + CAL_TOKEN)
                return super().__call__(url, headers, form, timeout)
        code, out = health(HealthAws(good_secrets(), meta=good_meta()), Boom())
        self.assertEqual(code, 3)
        self.assertIn("calendly check stopped: unexpected RuntimeError", out)
        self.assertNotIn(CAL_TOKEN, out)
        self.assertIn("mailbox identity", out)

    def test_health_accepts_exactly_what_the_connect_steps_write(self):
        with tempfile.TemporaryDirectory() as d:
            w = FakeAws()
            run(["youtube"], w, FakeIo(answers=[client_file(d), "yes"]), http=google_http(refresh_scope=YT_ALL), consent=fake_consent(YT_ALL))
            run(["gmail"], w, FakeIo(answers=[client_file(d), "yes"]), http=google_http(refresh_scope=GM_ALL), consent=fake_consent(GM_ALL))
        from test_connect_credentials import calendly_http, instagram_http
        run(["instagram"], w, FakeIo(answers=["yes"], hidden=[IG_SHORT, IG_APP_SECRET]), http=instagram_http())
        run(["calendly"], w, FakeIo(answers=["yes"], hidden=[CAL_TOKEN]), http=calendly_http())
        written = {p["name"]: p["value"] for p in w.puts}
        secrets = {k: v for k, v in written.items() if k in cc.SECRET_NAMES}
        secrets[cc.GMAIL_READ_PARAM] = json.dumps(yt_cfg(scopes=[READ]))
        aws = HealthAws(secrets)
        aws.plain[cc.INSTAGRAM_META_PARAM] = written[cc.INSTAGRAM_META_PARAM]
        code, out = health(aws, FakeNet())
        self.assertEqual(code, 0, out)
        self.assertIn("expires", out)


# ------------------------------------------------------------------ legacy SSM names

LEGACY = "/launchlayer/youtube/analytics-oauth"
LAMBDA_NAME = re.compile(r"/launchlayer/[a-z0-9_-]+/[a-z0-9_-]+")


class LegacyNames(unittest.TestCase):
    def lambdas(self):
        import avengers_cd
        return {fn: {n: (ROOT / p).read_text() for n, p in avengers_cd.paths(fn).items()} for fn in avengers_cd.FUNCTIONS}

    def test_only_friday_next_and_daredevil_bundle_the_legacy_name_and_only_as_a_fallback(self):
        users = sorted(fn for fn, files in self.lambdas().items() if any(LEGACY in text for text in files.values()))
        self.assertEqual(users, ["launchlayer-daredevil", "launchlayer-friday-next"])
        chat = (ROOT / "friday-next" / "chat.py").read_text()
        self.assertEqual(chat.count(LEGACY), 1)
        self.assertIn('"/launchlayer/youtube/oauth","/launchlayer/youtube/analytics-oauth"', chat)

    def test_no_other_source_or_terraform_references_the_legacy_name(self):
        hits = []
        for path in ROOT.rglob("*"):
            if path.suffix in (".py", ".tf", ".yml", ".json") and ".git" not in path.parts and path.is_file():
                if LEGACY in path.read_text(errors="ignore"):
                    hits.append(path.relative_to(ROOT).as_posix())
        self.assertEqual(sorted(hits), ["friday-next/chat.py", "friday-next/test_connect_health.py", "friday-next/test_live_analytics.py", "scripts/connect_credentials.py"])

    def test_no_function_reads_a_name_outside_the_documented_set(self):
        known = {"/launchlayer/youtube/oauth", "/launchlayer/youtube/analytics-oauth", "/launchlayer/instagram/access-token",
                 "/launchlayer/instagram/token-meta", "/launchlayer/gmail/oauth", "/launchlayer/gmail/send-oauth",
                 "/launchlayer/calendly/read-token", "/launchlayer/linkedin/analytics-token", "/launchlayer/publora/secure-key",
                 "/launchlayer/hubspot/deals-read", "/launchlayer/hubspot/contacts-read", "/launchlayer/gemini/api-key"}
        for fn, files in self.lambdas().items():
            for text in files.values():
                self.assertLessEqual(set(LAMBDA_NAME.findall(text)), known, fn)


if __name__ == "__main__":
    unittest.main()
