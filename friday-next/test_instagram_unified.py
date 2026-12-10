"""Instagram API with Unified Login support, Calendly transport and HTTP error classification.

Every Meta, Calendly and AWS call is mocked; nothing contacts a provider or writes to SSM."""
import ast
import email.message
import io
import json
import os
import sys
import unittest
import urllib.error
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[1]
for folder in ("scripts", "friday-next", "nick-fury", "launchlayer-operations", "src"):
    if str(ROOT / folder) not in sys.path:
        sys.path.append(str(ROOT / folder))

import connect_credentials as cc
from test_connect_credentials import CAL_TOKEN, NOW, FakeAws, FakeIo, run
from test_connect_health import FakeWindows, HealthAws

UNI = "EAAG" + "unified-system-user-token-0123456789"
META_SECRET = "meta-app-secret-value-77777"
REQUIRED = list(cc.IG_REQUIRED)


def debug_data(**over):
    data = {"app_id": cc.META_APP_ID, "type": "SYSTEM_USER", "application": "LaunchLayer FRIDAY", "is_valid": True,
            "expires_at": 0, "data_access_expires_at": 0,
            "scopes": REQUIRED + ["instagram_manage_messages", "ads_management", "ads_read", "business_management"]}
    data.update(over)
    return data


def meta_http(token=UNI, login="unified", assigned=None, debug=None, self_debug=False, ident=None, denied=(), record=None,
              assigned_pages=None, ig_failure=None, revoked=()):
    """Fake Meta: graph.instagram.com refuses the token; graph.facebook.com accepts it for the chosen login.

    assigned_pages: answers for me/assigned_instagram_accounts for any login, page n chosen by the `after` cursor."""
    calls = record if record is not None else []

    def http(url, headers=None, form=None, timeout=15):
        calls.append((url, headers, form))
        assert form is None, "Meta probes must be GET"
        q = parse_qs(urlsplit(url).query)
        if url.startswith(cc.IG_HOST):
            raise ig_failure or cc.HttpFailure(400, None, 190)
        assert url.startswith(cc.FB_HOST + "v25.0/"), url
        path = urlsplit(url).path[len("/v25.0/"):]
        if path == "debug_token":
            assert q["input_token"] == [token]
            app_token = headers["Authorization"] == "Bearer %s|%s" % (cc.META_APP_ID, META_SECRET)
            if not (app_token or (self_debug and headers["Authorization"] == "Bearer " + token)):
                raise cc.HttpFailure(400, None, 100)
            return {"data": debug or debug_data()}
        assert headers == {"Authorization": "Bearer " + token}, headers
        assert "access_token" not in q
        for needle in revoked:
            if needle in path:
                raise cc.HttpFailure(400, None, 190)
        if path == "me/assigned_instagram_accounts" and assigned_pages is not None:
            return assigned_pages[int(q.get("after", ["0"])[0])]
        if path == "me/assigned_instagram_accounts":
            if login != "unified":
                raise cc.HttpFailure(400, None, 100)
            return {"data": assigned if assigned is not None else [{"id": cc.IG_ACTOR, "username": "launchlayer.tech"}]}
        if path == "me/accounts":
            if login != "facebook":
                return {"data": []}
            return {"data": [{"id": "1234", "instagram_business_account": {"id": cc.IG_ACTOR, "username": "launchlayer.tech"}}]}
        if path == "me":
            return {"client_business_id": "998877", "id": "app-scoped-1"}
        if path == cc.IG_ACTOR:
            return ident or {"id": cc.IG_ACTOR, "username": "launchlayer.tech"}
        for needle in denied:
            if needle in path:
                raise cc.HttpFailure(400, None, 10)
        if path.endswith("/media"):
            return {"data": [{"id": "17900000000000001"}]}
        return {"data": []}
    return http


def written(aws):
    return {p["name"]: p for p in aws.puts}


class UnifiedConnect(unittest.TestCase):
    def connect(self, hidden, answers, **kw):
        aws = FakeAws()
        code, out = run(["instagram"], aws, FakeIo(answers=answers, hidden=hidden), http=meta_http(**kw))
        return aws, code, out

    def test_dashboard_token_is_stored_as_unified_json_with_meta_reported_expiry(self):
        aws, code, out = self.connect([UNI, META_SECRET], ["yes"])
        self.assertEqual(code, 0, out)
        w = written(aws)
        cred = json.loads(w[cc.INSTAGRAM_PARAM]["value"])
        self.assertEqual(w[cc.INSTAGRAM_PARAM]["type"], "SecureString")
        self.assertEqual({k: cred[k] for k in ("schema", "login", "api_host", "ig_user_id", "app_id", "config_id", "client_business_id", "access_token")},
                         {"schema": 2, "login": "unified", "api_host": "graph.facebook.com", "ig_user_id": cc.IG_ACTOR,
                          "app_id": "1531294118923221", "config_id": "2403935217111747", "client_business_id": "998877", "access_token": UNI})
        meta = json.loads(w[cc.INSTAGRAM_META_PARAM]["value"])
        self.assertEqual(w[cc.INSTAGRAM_META_PARAM]["type"], "String")
        self.assertEqual((meta["never_expires"], meta["expires_at"], meta["expiry_source"], meta["token_type"]),
                         (True, None, "debug_token", "SYSTEM_USER"))
        self.assertNotIn(UNI, w[cc.INSTAGRAM_META_PARAM]["value"])
        self.assertIn("Instagram API with Unified Login", out)
        self.assertIn("does not expire", out)
        self.assertIn("Least privilege note: ads_management", out)
        self.assertIn("Least privilege note: ads_read", out)
        for secret in (UNI, META_SECRET):
            self.assertNotIn(secret, out)

    def test_debug_token_uses_app_token_in_header_and_never_puts_tokens_in_argv_or_output(self):
        calls = []
        aws = FakeAws()
        run(["instagram"], aws, FakeIo(answers=["yes"], hidden=[UNI, META_SECRET]), http=meta_http(record=calls))
        debug = [c for c in calls if "/debug_token?" in c[0]]
        self.assertEqual(debug[0][1]["Authorization"], "Bearer %s|%s" % (cc.META_APP_ID, META_SECRET))
        for url, _, _ in calls:
            self.assertNotIn("access_token=", url)

    def test_dated_expiry_is_taken_from_meta_not_assumed(self):
        at = int((NOW + timedelta(days=30)).timestamp())
        aws, code, out = self.connect([UNI, META_SECRET], ["yes"], debug=debug_data(expires_at=at))
        meta = json.loads(written(aws)[cc.INSTAGRAM_META_PARAM]["value"])
        self.assertEqual(code, 0, out)
        self.assertEqual(meta["expires_at"][:10], (NOW + timedelta(days=30)).date().isoformat())
        self.assertFalse(meta["never_expires"])
        self.assertIn("30 days left", out)

    def test_without_app_secret_owner_reads_never_from_configuration(self):
        aws, code, out = self.connect([UNI, ""], ["never", "yes"])
        meta = json.loads(written(aws)[cc.INSTAGRAM_META_PARAM]["value"])
        self.assertEqual(code, 0, out)
        self.assertEqual((meta["never_expires"], meta["expiry_source"], meta["scopes"]), (True, "owner_configuration", None))
        self.assertIn(cc.META_CONFIG_ID, out)

    def test_unknown_expiry_is_recorded_as_unknown_never_as_60_days(self):
        aws, code, out = self.connect([UNI, ""], ["", "yes"])
        meta = json.loads(written(aws)[cc.INSTAGRAM_META_PARAM]["value"])
        self.assertEqual(code, 0, out)
        self.assertEqual((meta["expires_at"], meta["never_expires"], meta["expiry_source"]), (None, False, "unknown"))
        self.assertNotIn("60 days", out)

    def test_configured_number_of_days(self):
        aws, code, _ = self.connect([UNI, ""], ["90", "yes"])
        meta = json.loads(written(aws)[cc.INSTAGRAM_META_PARAM]["value"])
        self.assertEqual(meta["expires_at"][:10], (NOW + timedelta(days=90)).date().isoformat())

    def test_account_not_assigned_to_token_stores_nothing(self):
        aws, code, out = self.connect([UNI], [], assigned=[{"id": "1111", "username": "other"}])
        self.assertEqual((code, aws.puts), (1, []))
        self.assertIn("not @launchlayer.tech", out)

    def test_identity_mismatch_stores_nothing(self):
        aws, code, _ = self.connect([UNI], [], ident={"id": cc.IG_ACTOR, "username": "someone.else"})
        self.assertEqual((code, aws.puts), (1, []))

    def test_token_from_other_meta_app_or_invalid_stores_nothing(self):
        for debug in (debug_data(app_id="999"), debug_data(is_valid=False)):
            aws, code, _ = self.connect([UNI, META_SECRET], [], debug=debug)
            self.assertEqual((code, aws.puts), (1, []))

    def test_missing_required_permission_needs_explicit_yes(self):
        scopes = [s for s in REQUIRED if s != "instagram_content_publish"]
        aws, code, out = self.connect([UNI, META_SECRET], ["no"], debug=debug_data(scopes=scopes))
        self.assertEqual((code, aws.puts), (1, []))
        self.assertIn("Missing permissions LaunchLayer needs: instagram_content_publish", out)

    def test_permission_granted_for_a_different_account_counts_as_missing(self):
        granular = [{"scope": "instagram_content_publish", "target_ids": ["555"]}]
        aws, code, out = self.connect([UNI, META_SECRET], ["no"], debug=debug_data(granular_scopes=granular))
        self.assertEqual((code, aws.puts), (1, []))
        self.assertIn("not granted for @launchlayer.tech", out)

    def test_probe_refusal_without_app_secret_is_reported(self):
        aws, code, out = self.connect([UNI, ""], ["never", "no"], denied=("/insights",))
        self.assertEqual((code, aws.puts), (1, []))
        self.assertIn("instagram_manage_insights", out)

    def test_dry_run_writes_nothing(self):
        aws = FakeAws()
        code, out = run(["instagram", "--dry-run"], aws, FakeIo(hidden=[UNI, META_SECRET]), http=meta_http())
        self.assertEqual((code, aws.puts), (0, []))
        self.assertIn("Would also write", out)
        self.assertNotIn(UNI, out)

    def test_page_based_facebook_login_is_supported(self):
        aws, code, out = self.connect([UNI, META_SECRET], ["yes"], login="facebook")
        cred = json.loads(written(aws)[cc.INSTAGRAM_PARAM]["value"])
        self.assertEqual(code, 0, out)
        self.assertEqual((cred["login"], cred["config_id"]), ("facebook", None))

    def test_token_prefix_does_not_decide_the_login_type(self):
        ig_looking = "IGAA" + "actually-a-unified-token-000111"
        aws, code, out = self.connect([ig_looking, META_SECRET], ["yes"], token=ig_looking)
        self.assertEqual(code, 0, out)
        self.assertEqual(json.loads(written(aws)[cc.INSTAGRAM_PARAM]["value"])["login"], "unified")

        eaa_looking = "EAA" + "actually-an-instagram-login-token-99"

        def instagram_only(url, headers=None, form=None, timeout=15):
            if url.startswith(cc.IG_HOST + "v25.0/me?"):
                return {"user_id": cc.IG_ACTOR, "username": "launchlayer.tech", "account_type": "Business"}
            raise cc.HttpFailure(400, None, 190)
        aws = FakeAws()
        code, out = run(["instagram"], aws, FakeIo(answers=["yes", "yes"], hidden=[eaa_looking, ""]), http=instagram_only)
        self.assertEqual(code, 0, out)
        self.assertEqual(written(aws)[cc.INSTAGRAM_PARAM]["value"], eaa_looking)
        self.assertEqual(json.loads(written(aws)[cc.INSTAGRAM_META_PARAM]["value"])["login"], "instagram")

    def test_token_meta_never_holds_the_secret_and_shape_is_redacted(self):
        aws, _, out = self.connect([UNI, META_SECRET], ["yes"])
        self.assertIn('"access_token": "<redacted', out)
        self.assertIn('"config_id": "2403935217111747"', out)

    def test_empty_assigned_list_falls_through_to_page_based_login(self):
        aws, code, out = self.connect([UNI, META_SECRET], ["yes"], login="facebook", assigned_pages=[{"data": []}])
        self.assertEqual(code, 0, out)
        self.assertEqual(json.loads(written(aws)[cc.INSTAGRAM_PARAM]["value"])["login"], "facebook")

    def test_assigned_accounts_are_followed_across_pages(self):
        pages = [{"data": [{"id": "1111", "username": "other"}], "paging": {"cursors": {"after": "1"}, "next": "https://graph.facebook.com/next"}},
                 {"data": [{"id": cc.IG_ACTOR, "username": "launchlayer.tech"}]}]
        aws, code, out = self.connect([UNI, META_SECRET], ["yes"], assigned_pages=pages)
        self.assertEqual(code, 0, out)
        self.assertEqual(json.loads(written(aws)[cc.INSTAGRAM_PARAM]["value"])["login"], "unified")

    def test_meta_outage_is_not_reported_as_an_invalid_token(self):
        def http(url, headers=None, form=None, timeout=15):
            if url.startswith(cc.IG_HOST):
                raise cc.HttpFailure(503)
            raise cc.HttpFailure(400, None, 190)
        aws = FakeAws()
        code, out = run(["instagram"], aws, FakeIo(hidden=[UNI]), http=http)
        self.assertEqual((code, aws.puts), (1, []))
        self.assertIn("server problem", out)
        self.assertNotIn("invalid, expired or revoked", out)

    def test_wrong_app_secret_is_named(self):
        _, code, out = self.connect([UNI, "wrong-secret-value-0000"], ["never", "yes"])
        self.assertEqual(code, 0, out)
        self.assertIn("Meta did not accept the app secret", out)
        self.assertNotIn("wrong-secret-value-0000", out)

    def test_token_revoked_during_permission_tests_stores_nothing(self):
        aws, code, out = self.connect([UNI, ""], [], revoked=("/insights",))
        self.assertEqual((code, aws.puts), (1, []))
        self.assertIn("stopped accepting this token", out)

    def test_page_based_missing_permission_points_to_facebook_login_dialog(self):
        aws, code, out = self.connect([UNI, ""], ["never", "no"], login="facebook", denied=("/insights",))
        self.assertEqual((code, aws.puts), (1, []))
        self.assertIn("Facebook Login dialog", out)
        self.assertNotIn("Add them in configuration", out)


class UnifiedHealth(unittest.TestCase):
    def cred(self, **over):
        c = {"schema": 2, "login": "unified", "api_host": "graph.facebook.com", "api_version": "v25.0", "access_token": UNI,
             "ig_user_id": cc.IG_ACTOR, "username": "launchlayer.tech", "app_id": cc.META_APP_ID, "config_id": cc.META_CONFIG_ID}
        c.update(over)
        return json.dumps(c)

    def health(self, value, meta=None, record=None, **kw):
        aws = HealthAws({cc.INSTAGRAM_PARAM: value}, meta=meta)
        code, out = run(["health", "--only", "instagram"], aws, FakeIo(), http=meta_http(record=record, **kw))
        return aws, code, out

    def test_unified_credential_reports_identity_permissions_and_configured_expiry(self):
        calls = []
        aws, code, out = self.health(self.cred(), meta={"never_expires": True, "expiry_source": "owner_configuration"}, record=calls)
        self.assertEqual(code, 0, out)
        for expected in ("token type: Instagram API with Unified Login", "@launchlayer.tech is assigned to this system-user token",
                         "expiry: does not expire (the Meta configuration says 'never')", "instagram_basic works",
                         "instagram_manage_insights works", "instagram_manage_comments works",
                         "instagram_content_publish works (the publishing-quota read (nothing was published))"):
            self.assertIn(expected, out)
        self.assertNotIn(UNI, out)
        self.assertEqual(aws.puts, [])
        for url, _, form in calls:
            self.assertIsNone(form)
            self.assertFalse(any(w in url for w in ("media_publish", "/messages", "/replies", "oauth/access_token")), url)

    def test_meta_details_when_available_override_stored_expiry(self):
        past = int((NOW - timedelta(days=1)).timestamp())
        _, code, out = self.health(self.cred(), meta={"never_expires": True}, self_debug=True, debug=debug_data(expires_at=past))
        self.assertEqual(code, 3)
        self.assertIn("expiry (from Meta): token EXPIRED", out)

    def test_least_privilege_and_missing_scope_from_meta(self):
        scopes = [s for s in REQUIRED if s != "instagram_manage_insights"] + ["ads_management"]
        _, code, out = self.health(self.cred(), self_debug=True, debug=debug_data(scopes=scopes))
        self.assertEqual(code, 3)
        self.assertIn("[FAIL] instagram_manage_insights: NOT granted", out)
        self.assertIn("[WARN] least privilege: ads_management is granted but not used by LaunchLayer", out)

    def test_refused_probe_names_the_configuration(self):
        _, code, out = self.health(self.cred(), meta={"never_expires": True}, denied=("content_publishing_limit",))
        self.assertEqual(code, 3)
        self.assertIn("instagram_content_publish: Meta refused", out)
        self.assertIn(cc.META_CONFIG_ID, out)

    def test_meta_invalid_or_foreign_app_token_fails_health_despite_stored_expiry(self):
        for debug, expected in ((debug_data(is_valid=False), "not valid"), (debug_data(app_id="999"), "different Meta app")):
            _, code, out = self.health(self.cred(), meta={"never_expires": True}, self_debug=True, debug=debug)
            self.assertEqual(code, 3, out)
            self.assertIn(expected, out)
            self.assertNotIn("does not expire", out)

    def test_page_based_credential_health(self):
        _, code, out = self.health(self.cred(login="facebook", config_id=None), meta={"never_expires": True},
                                   login="facebook", denied=("content_publishing_limit",))
        self.assertEqual(code, 3)
        self.assertIn("Instagram API with Facebook Login", out)
        self.assertIn("Facebook Login dialog", out)

    def test_revoked_during_probes_is_a_token_failure_not_a_missing_permission(self):
        _, code, out = self.health(self.cred(), meta={"never_expires": True}, revoked=("/insights",))
        self.assertEqual(code, 3)
        self.assertIn("token was rejected during the permission tests", out)
        self.assertNotIn("Meta refused", out)

    def test_unknown_expiry_is_a_warning(self):
        _, code, out = self.health(self.cred())
        self.assertEqual(code, 0, out)
        self.assertIn("[WARN] expiry unknown", out)

    def test_malformed_credentials_fail_without_leaking(self):
        for bad in (self.cred(ig_user_id="555"), self.cred(schema=1), self.cred(api_host="graph.instagram.com"),
                    self.cred(login="personal"), "{not json " + UNI):
            _, code, out = self.health(bad)
            self.assertEqual(code, 3)
            self.assertIn("neither a raw Instagram Login token nor a schema-2", out)
            self.assertNotIn(UNI, out)

    def test_check_shows_never_and_unknown_expiry(self):
        self.assertEqual(cc.instagram_expiry_line({"never_expires": True, "expiry_source": "debug_token"}, NOW),
                         "Instagram token does not expire (Meta reports no expiry).")
        self.assertIn("expiry unknown", cc.instagram_expiry_line({"expires_at": None}, NOW))


def http_error(status, body, server="cloudflare"):
    hdrs = email.message.Message()
    hdrs["Server"] = server
    return urllib.error.HTTPError("https://api.calendly.com/users/me", status, "x", hdrs, io.BytesIO(body))


class Transport(unittest.TestCase):
    def send(self, error=None):
        seen = {}

        class Opener:
            def open(self, req, timeout=None):
                seen["req"] = req
                if error:
                    raise error
                return io.BytesIO(b'{"resource": {}}')
        with patch.object(cc.urllib.request, "build_opener", lambda *a: Opener()):
            try:
                cc.http_json(cc.CALENDLY_ME, cc.bearer(CAL_TOKEN))
            except cc.HttpFailure as exc:
                return seen["req"], exc
        return seen["req"], None

    def test_every_request_names_itself_instead_of_python_urllib(self):
        req, _ = self.send()
        self.assertEqual(req.get_header("User-agent"), cc.USER_AGENT)
        self.assertNotIn("Python-urllib", cc.USER_AGENT)

    def test_cloudflare_1010_problem_json_is_a_firewall_block_not_a_token_error(self):
        body = json.dumps({"type": "https://developers.cloudflare.com/support/troubleshooting/http-status-codes/cloudflare-1xxx-errors/error-1010/",
                           "title": "Error 1010: Access denied", "status": 403}).encode()
        _, exc = self.send(http_error(403, body))
        self.assertEqual(exc.blocked, 1010)
        text = cc.explain_http(exc, "Calendly")
        self.assertIn("not a token problem", text)
        for wrong in ("revoked", "invalid", "permission"):
            self.assertNotIn(wrong, text)

    def test_cloudflare_plain_text_block(self):
        _, exc = self.send(http_error(403, b"error code: 1010"))
        self.assertEqual(exc.blocked, 1010)

    def test_calendly_401_and_403_are_told_apart(self):
        _, exc = self.send(http_error(401, b'{"title":"Unauthenticated","message":"The access token is invalid"}'))
        self.assertEqual((exc.blocked, exc.title), (None, "Unauthenticated"))
        self.assertIn("invalid, expired or revoked", cc.explain_http(exc, "Calendly"))
        _, exc = self.send(http_error(403, b'{"title":"Permission Denied","message":"You do not have permission"}'))
        self.assertIsNone(exc.blocked)
        text = cc.explain_http(exc, "Calendly")
        self.assertIn("permission or scope is missing", text)
        self.assertNotIn("revoked", text)

    def test_error_body_text_is_never_kept(self):
        _, exc = self.send(http_error(403, b'{"title":"Permission Denied","message":"secret ' + CAL_TOKEN.encode() + b'"}'))
        self.assertNotIn(CAL_TOKEN, repr(vars(exc)))

    def test_proxy_hint_never_shows_proxy_credentials(self):
        with patch.object(cc.urllib.request, "getproxies", lambda: {"https": "http://user:pw-secret@proxy.corp:8080"}):
            hint = cc.proxy_hint()
        self.assertIn("proxy.corp", hint)
        self.assertNotIn("pw-secret", hint)
        with patch.object(cc.urllib.request, "getproxies", lambda: {"https": "user:pw-secret@proxy.corp:8080"}):
            hint = cc.proxy_hint()
        self.assertIn("proxy.corp", hint)
        self.assertNotIn("pw-secret", hint)

    def test_genuine_403_behind_cloudflare_is_not_called_a_firewall_block(self):
        for body in (b"<html><body>Forbidden</body></html>", b'[{"title":"Permission Denied"}]',
                     b'{"title":"Permission Denied","details":"' + b"x" * 5000 + b'"}'):
            _, exc = self.send(http_error(403, body))
            self.assertIsNone(exc.blocked, body[:30])
            self.assertIn("permission or scope is missing", cc.explain_http(exc, "Calendly"))

    def test_cloudflare_challenge_header_is_a_block(self):
        err = http_error(403, b"<html>challenge</html>")
        err.headers["cf-mitigated"] = "challenge"
        _, exc = self.send(err)
        self.assertIs(exc.blocked, True)
        err = http_error(401, b'{"title":"Unauthenticated"}')
        err.headers["cf-mitigated"] = "challenge"
        _, exc = self.send(err)
        self.assertIsNone(exc.blocked)

    def test_cloudflare_html_block_page(self):
        _, exc = self.send(http_error(403, b'<h1><span data-translate="error">Error</span><span>1010</span></h1>'))
        self.assertEqual(exc.blocked, 1010)

    def test_health_and_connect_report_a_block_as_a_block(self):
        def blocked(url, headers=None, form=None, timeout=15):
            raise cc.HttpFailure(403, blocked=1010)
        _, out = run(["health", "--only", "calendly"], HealthAws({cc.CALENDLY_PARAM: CAL_TOKEN}), FakeIo(), http=blocked)
        self.assertIn("network firewall (Cloudflare 1010)", out)
        self.assertNotIn("revoked", out)
        aws = FakeAws()
        code, out = run(["calendly"], aws, FakeIo(hidden=[CAL_TOKEN]), http=blocked)
        self.assertEqual((code, aws.puts), (1, []))
        self.assertIn("not a token problem", out)


class LambdaCalendlyAgent(unittest.TestCase):
    def capture(self, module, call):
        seen = {}

        class Opener:
            def open(self, req, timeout=None):
                seen["req"] = req
                return io.BytesIO(b"{}")
        with patch.object(module.urllib.request, "build_opener", lambda *a: Opener()):
            call()
        return seen["req"]

    def test_friday_analytics_sends_user_agent(self):
        import chat
        req = self.capture(chat, lambda: chat.analytics_http(chat.CAL_API + "users/me", {"Authorization": "Bearer t"}))
        self.assertTrue(req.get_header("User-agent").startswith("LaunchLayer-FRIDAY/"))

    def test_vision_sends_user_agent(self):
        import vision
        req = self.capture(vision, lambda: vision.request("calendar", "users/me", "t"))
        self.assertTrue(req.get_header("User-agent").startswith("LaunchLayer-FRIDAY/"))

    def test_daredevil_calendly_headers_include_user_agent(self):
        tree = ast.parse((ROOT / "launchlayer-operations" / "daredevil.py").read_text())
        dicts = [n for n in ast.walk(tree) if isinstance(n, ast.Dict)
                 and any(isinstance(k, ast.Constant) and k.value == "Authorization" for k in n.keys)
                 and any(isinstance(v, ast.BinOp) and isinstance(v.right, ast.Name) and v.right.id == "access_token" for v in n.values)]
        self.assertEqual(len(dicts), 1)
        keys = [k.value for k in dicts[0].keys]
        self.assertIn("User-Agent", keys)


def unified_value():
    return json.dumps({"schema": 2, "login": "unified", "api_host": "graph.facebook.com", "access_token": UNI, "ig_user_id": "17841476097716229"})


def ssm_with(value):
    ssm = Mock()
    ssm.get_parameter.side_effect = lambda Name, WithDecryption=True: {"Parameter": {"Type": "SecureString", "Value": value}}
    return ssm


class InstagramConsumers(unittest.TestCase):
    def test_hawkeye_publishes_through_graph_facebook_with_account_id_path(self):
        import hawkeye as hk
        calls = []

        def http(url, headers=None, data=None, method=None):
            calls.append((url, headers))
            if url == hk.IG_FB_BASE + hk.IG_ACTOR_ID + "?fields=id,username":
                return {"id": hk.IG_ACTOR_ID, "username": "launchlayer.tech"}
            if url == hk.IG_FB_BASE + hk.IG_ACTOR_ID + "/media":
                return {"id": "cont_7"}
            if url == hk.IG_FB_BASE + "cont_7?fields=status_code":
                return {"status_code": "FINISHED"}
            if url == hk.IG_FB_BASE + hk.IG_ACTOR_ID + "/media_publish":
                return {"id": "ig_post_7"}
            raise AssertionError(url)
        asset = {"media_url": "https://cdn.example/v.mp4", "copy": "Hello", "synthetic_media": False}
        out = hk._publish_instagram_official(ssm_with(unified_value()), asset, NOW, http_fn=http, sleep=lambda s: None)
        self.assertEqual(out, {"status": "PUBLISHED", "provider_post_id": "ig_post_7"})
        for url, headers in calls:
            self.assertTrue(url.startswith(hk.IG_FB_BASE))
            self.assertNotIn("access_token", url)
            self.assertEqual(headers["Authorization"], "Bearer " + UNI)
        self.assertEqual(hk._instagram_token(ssm_with(unified_value())), (UNI, hk.IG_FB_BASE))
        self.assertEqual(hk._instagram_token(ssm_with("ig_tok")), ("ig_tok", hk.IG_GRAPH_BASE))

    def test_hawkeye_legacy_token_uses_graph_instagram_with_token_in_header(self):
        import hawkeye as hk
        calls = []

        def http(url, headers=None, data=None, method=None):
            calls.append((url, headers))
            if url == hk.IG_GRAPH_BASE + "me?fields=user_id,username":
                return {"user_id": hk.IG_ACTOR_ID, "username": "launchlayer.tech"}
            if url == hk.IG_GRAPH_BASE + hk.IG_ACTOR_ID + "/media":
                return {"id": "cont_8"}
            if url == hk.IG_GRAPH_BASE + "cont_8?fields=status_code":
                return {"status_code": "FINISHED"}
            if url == hk.IG_GRAPH_BASE + hk.IG_ACTOR_ID + "/media_publish":
                return {"id": "ig_post_8"}
            raise AssertionError(url)
        asset = {"media_url": "https://cdn.example/v.mp4", "copy": "Hello", "synthetic_media": False}
        out = hk._publish_instagram_official(ssm_with("IGAA-legacy-token"), asset, NOW, http_fn=http, sleep=lambda s: None)
        self.assertEqual(out, {"status": "PUBLISHED", "provider_post_id": "ig_post_8"})
        for url, headers in calls:
            self.assertNotIn("access_token", url)
            self.assertEqual(headers["Authorization"], "Bearer IGAA-legacy-token")

    def test_captain_america_private_reply_refuses_graph_facebook_credential(self):
        import captain_america as ca
        post = Mock(side_effect=AssertionError("must not send"))
        with self.assertRaises(ValueError):
            ca._send_instagram_private_reply(ssm_with(unified_value()), "1790001", "hi", post_fn=post)
        sent = []
        ca._send_instagram_private_reply(ssm_with("ig_tok"), "1790001", "hi", post_fn=lambda u, t, b: sent.append(u))
        self.assertEqual(sent, [ca.IG_BASE + ca.IG_ACTOR + "/messages"])

    def test_legacy_manager_refuses_foreign_or_non_object_json(self):
        import instagram as legacy
        foreign = json.dumps({"schema": 2, "login": "unified", "api_host": "graph.facebook.com", "access_token": UNI, "ig_user_id": "555"})
        for bad in (foreign, "{not json"):
            with self.assertRaises(ValueError):
                legacy.credential(bad)

    def test_hawkeye_refuses_malformed_or_foreign_json(self):
        import hawkeye as hk
        for bad in ('{"schema":2}', json.dumps({"schema": 2, "login": "unified", "api_host": "graph.facebook.com", "access_token": UNI, "ig_user_id": "555"})):
            out = hk._publish_instagram_official(ssm_with(bad), {"media_url": "https://x/v.mp4"}, NOW, http_fn=Mock(side_effect=AssertionError))
            self.assertEqual(out["status"], "MISSING_CREDENTIALS")

    def test_captain_america_reads_comments_and_metrics_via_graph_facebook(self):
        import captain_america as ca
        urls = []

        def read(url, token=None, form=None):
            urls.append(url)
            self.assertEqual(token, UNI)
            if url.startswith(ca.IG_FB_BASE + ca.IG_ACTOR + "?"):
                return {"id": ca.IG_ACTOR, "username": "launchlayer.tech", "followers_count": 10, "media_count": 1}
            if "/media?" in url:
                return {"data": []}
            raise AssertionError(url)
        ssm = ssm_with(unified_value())
        ca.instagram(ssm, NOW, read=read)
        ca.metrics_instagram(ssm, NOW, read=read)
        ca._collect_raw_instagram(ssm, NOW, read=read)
        self.assertTrue(urls and all(u.startswith(ca.IG_FB_BASE) for u in urls))
        posted = []
        ca._post_comment_reply_official(ssm, "Instagram", "1790001", "Thanks", NOW, post_fn=lambda u, t, b: posted.append((u, t)))
        self.assertEqual(posted, [(ca.IG_FB_BASE + "1790001/replies", UNI)])
        with self.assertRaises(ValueError):
            ca.request("https://graph.facebook.com/v25.0/../evil", form={"a": "b"})

    def test_friday_analytics_reads_unified_credential(self):
        import chat
        urls = []

        def read(url, headers=None, form=None):
            urls.append(url)
            self.assertEqual(headers, {"Authorization": "Bearer " + UNI})
            if url.startswith(chat.IG_FB_API + chat.IG_ACTOR + "?"):
                return {"id": chat.IG_ACTOR, "username": "launchlayer.tech", "followers_count": 5, "media_count": 0}
            return {"data": []}
        result = chat.analytics_instagram(lambda names: unified_value(), read, NOW)
        self.assertEqual(result["metrics"]["followers"], 5)
        self.assertTrue(all(u.startswith(chat.IG_FB_API) for u in urls))
        with self.assertRaises(chat.AnalyticsNotConnected):
            chat.analytics_instagram(lambda names: '{"schema":2,"login":"unified"}', read, NOW)

    def test_legacy_manager_module_accepts_both_shapes(self):
        import instagram as legacy
        seen = []

        def urlopen(req, timeout=None):
            seen.append((req.full_url, req.get_header("Authorization")))
            return io.BytesIO(json.dumps({"id": "17841476097716229", "username": "launchlayer.tech"}).encode())
        with patch.object(legacy, "urlopen", urlopen):
            self.assertEqual(legacy.verify(unified_value()), "17841476097716229")
        self.assertEqual(seen[0], ("https://graph.facebook.com/v25.0/17841476097716229?fields=id%2Cusername", "Bearer " + UNI))
        self.assertEqual(legacy.credential("IGAAraw")[1], "https://graph.instagram.com/v25.0/")


class WindowsUnified(unittest.TestCase):
    def test_unified_json_credential_goes_through_acl_locked_file_only(self):
        fake = FakeWindows()
        with patch.object(cc, "IS_WINDOWS", True):
            cc.Aws(run=fake, which=lambda n: "C:\\Program Files\\Amazon\\AWSCLIV2\\aws.exe").put(
                cc.INSTAGRAM_PARAM, unified_value(), "SecureString", True, "d")
        self.assertEqual(fake.events, ["icacls-grant", "icacls-list", "icacls-grant", "icacls-list", "aws"])
        self.assertIn(UNI.encode(), fake.written)
        for cmd in fake.cmds:
            self.assertFalse(any(UNI in part for part in cmd))

    def test_console_without_unicode_shows_unified_report(self):
        raw = io.BytesIO()
        stream = io.TextIOWrapper(raw, encoding="cp1252", errors="strict")
        with patch.object(sys, "stdout", stream):
            cc.harden_streams()
            cc.say("Token type: " + cc.IG_LOGIN_LABELS["unified"] + " \u2713")
            stream.flush()
        self.assertIn(b"Unified Login", raw.getvalue())


if __name__ == "__main__":
    unittest.main()
