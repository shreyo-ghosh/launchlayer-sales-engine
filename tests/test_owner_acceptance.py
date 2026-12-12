"""Owner acceptance checks for the FRIDAY dashboard (PR #37) against the real handlers.

Offline only: in-memory DynamoDB, stubbed Lambda and boto3, no network, nothing sent or
published. Bodies are built from the exact key lists in tests/friday_mock.js, which the
click-through harness (tests/friday_dashboard.cjs) holds the UI to, so a pass here means the
backend accepts what the dashboard really sends.

expectedFailure marks a backend gap this PR cannot close (backend Python is out of scope).
Fixing the gap makes the test an unexpected success, which fails the run until the marker
is removed.
"""
import io
import json
import os
import re
import sys
import types
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
for folder in ("friday-next", "nick-fury", "launchlayer-operations"):
    if str(ROOT / folder) not in sys.path:
        sys.path.append(str(ROOT / folder))

try:
    import botocore.exceptions  # noqa: F401
except ImportError:
    # CI runs this directory before installing boto3; the handlers only need these names.
    class ClientError(Exception):
        def __init__(self, error_response, operation_name):
            super().__init__(operation_name)
            self.response = error_response
            self.operation_name = operation_name

    class Config:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    stub = types.ModuleType("botocore")
    stub.exceptions = types.ModuleType("botocore.exceptions")
    stub.exceptions.ClientError = ClientError
    stub.config = types.ModuleType("botocore.config")
    stub.config.Config = Config
    sys.modules.update({"botocore": stub, "botocore.exceptions": stub.exceptions, "botocore.config": stub.config})

import chat  # noqa: E402
import hawkeye  # noqa: E402
import manager  # noqa: E402
import test_e2e_chain as e2e  # noqa: E402
import test_pepper_bridge as bridge  # noqa: E402
import vision  # noqa: E402

OWNER = "user#owner-acceptance"
NOW = datetime(2026, 12, 10, 11, 0, tzinfo=chat.IST)
DAY = NOW.date().isoformat()
YESTERDAY = (NOW.date() - timedelta(days=1)).isoformat()
MOCK = (ROOT / "tests" / "friday_mock.js").read_text(encoding="utf-8")


def mock_keys(action):
    """Exact key list the strict mock (and therefore the UI) uses for an action."""
    m = re.search(r"\b" + action + r"\(b\)\{if\(!sameKeys\(b,\[([^\]]*)\]\)", MOCK)
    if not m:
        raise AssertionError("no exact key list for " + action + " in friday_mock.js")
    return set(re.findall(r"'([a-z0-9_]+)'", m.group(1)))


def mock_req_opt(anchor):
    seg = MOCK[MOCK.index(anchor):]
    req = re.search(r"req=(?:commit\?\[[^\]]*\]:)?\[([^\]]*)\]", seg).group(1)
    opt = re.search(r"opt=\[([^\]]*)\]", seg).group(1)
    return set(re.findall(r"'([a-z0-9_]+)'", req)), set(re.findall(r"'([a-z0-9_]+)'", opt))


def call(table, body, fn=chat.r5_business_operation):
    try:
        r = fn(table, OWNER, body, NOW)
    except ValueError as exc:
        return 400, {"error": str(exc)}
    return r["statusCode"], json.loads(r["body"])


def crm_with_deal(table, currency="INR", amount="150000"):
    manifest = {"source": "OWNER_REVIEWED", "companies": [{"source_id": "101", "domain": "acme-cloud.io", "name": "Acme Cloud"}], "contacts": [],
                "deals": [{"source_id": "201", "domain": "acme-cloud.io", "name": "Acme · AWS cost assessment", "stage": "QUALIFIED", "currency": currency,
                           "amount": amount, "closed_at": None, "campaign": ""}], "activities": []}
    status, p = call(table, {"action": "native_crm_import_preview", "manifest": manifest}, chat.crm_operation)
    assert status == 200, p
    status, r = call(table, {"action": "native_crm_import_commit", "manifest": manifest, "revision": p["revision"], "digest": p["digest"], "confirm": True}, chat.crm_operation)
    assert status == 200, r
    _, listed = call(table, {"action": "native_crm_list"}, chat.crm_operation)
    return listed["deals"][0]["id"], listed["revision"]


def hooks():
    good = {"specificity": 4, "curiosity": 4, "visible_proof": 4, "truthfulness": 4, "audience_fit": 3}
    return [{"text": "Your NAT gateway is quietly doubling your AWS bill", "scores": good}] + [
        {"text": "Hook " + str(i), "scores": dict.fromkeys(good, 2)} for i in range(4)]


def pack_body(topic="NAT gateway bill shock"):
    return {"action": "r5_content_pack_create", "topic": topic, "symptom": "Data processing charges doubled", "lab_proof": "Lab account bill before and after a gateway endpoint",
            "offer_tag": "r5-cost-assessment", "dm_keyword": "NAT", "hooks": hooks()}


class FakeDB:
    def __init__(self, tables):
        self.tables = tables

    def Table(self, name):
        return self.tables[name]


class RecordingLambda:
    def __init__(self):
        self.calls = []

    def invoke(self, FunctionName, InvocationType, Payload):
        self.calls.append((FunctionName, InvocationType, json.loads(Payload.decode())))
        return {"StatusCode": 202, "Payload": io.BytesIO(b"{}")}


def fake_boto3(tables, client):
    mod = types.ModuleType("boto3")
    mod.resource = lambda name, **kw: FakeDB(tables)
    mod.client = lambda name, **kw: client
    return mod


def fixed_clock(module):
    class Fixed(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW.astimezone(tz) if tz else NOW.replace(tzinfo=None)
    return patch.object(module, "datetime", Fixed)


class B1Forms(unittest.TestCase):
    """Journeys d, e, g: payment, content pack, asset approval and channel numbers."""

    def test_payment_preview_and_commit_accept_the_dashboard_fields(self):
        t = e2e.FakeDynamoTable()
        deal_id, _ = crm_with_deal(t)
        keys = mock_keys("r5_receipt_preview")
        body = {"action": "r5_receipt_preview", "receipt_id": "INV-2001", "deal_id": deal_id, "amount": "45000", "currency": "INR",
                "received_at": (NOW - timedelta(hours=2)).isoformat(), "evidence_sha256": "a" * 64}
        self.assertEqual(set(body), keys)
        status, p = call(t, body)
        self.assertEqual(status, 200, p)
        commit = dict(body, action="r5_receipt_commit", revision=p["revision"], digest=p["digest"], confirm=True)
        self.assertEqual(set(commit), mock_keys("r5_receipt_commit"))
        status, r = call(t, commit)
        self.assertEqual(status, 200, r)
        self.assertEqual(r["cash_received"], {"INR": "45000"})
        self.assertFalse(r["send_authorized"])

    def test_backend_refuses_the_draft_text_the_form_now_blocks(self):
        js = (ROOT / "docs" / "friday-next" / "index.html").read_text(encoding="utf-8")
        self.assertIn("const UNSAFE_DRAFT=", js)
        for text in ("Cut NAT charges 92%", "Billing you ₹40k a month", "See https://example.com", "We guarantee savings", "#aws tips", "ask @launchlayer"):
            status, r = call(e2e.FakeDynamoTable(), dict(pack_body(), symptom=text))
            self.assertEqual((status, r.get("error")), (400, "unsafe draft text"), text)

    def test_content_pack_create_accepts_the_dashboard_fields(self):
        t = e2e.FakeDynamoTable()
        body = pack_body()
        self.assertEqual(set(body), mock_keys("r5_content_pack_create"))
        status, r = call(t, body)
        self.assertEqual(status, 200, r)
        self.assertEqual(r["state"], "PACK_CREATED")
        self.assertFalse(r["publish_authorized"])

    def test_asset_approval_accepts_text_and_video_dashboard_fields(self):
        t = e2e.FakeDynamoTable()
        req, opt = mock_req_opt("r5_asset_approve_commit(b){")
        text_fp, video_fp = "b" * 64, "c" * 64
        text = {"action": "r5_asset_approve_commit", "fingerprint": text_fp, "channel": "LinkedIn", "kind": "text", "rights_clear": True,
                "technical_review": text_fp, "owner_approval": text_fp}
        video = {"action": "r5_asset_approve_commit", "fingerprint": video_fp, "channel": "YouTube", "kind": "video", "rights_clear": True,
                 "technical_review": video_fp, "owner_approval": video_fp, "thor_final_review": video_fp, "thor_score": 97,
                 "thor_opening_scores": {"specificity": 4, "curiosity": 4, "visible_proof": 4, "truthfulness": 4, "audience_fit": 4}}
        self.assertEqual(set(text), req)
        self.assertEqual(set(video), req | opt)
        for body in (text, video):
            status, r = call(t, body)
            self.assertEqual(status, 200, r)
            self.assertEqual(r["state"], "APPROVED_ASSET_RECORDED")

    def test_channel_numbers_preview_and_commit_accept_the_dashboard_fields(self):
        t = e2e.FakeDynamoTable()
        req, opt = mock_req_opt("function snapshot(b,commit){")
        body = {"action": "r5_growth_snapshot_preview", "channel": "YouTube", "observed_at": (NOW - timedelta(hours=1)).isoformat(),
                "subscribers_or_followers": 312, "uploads_90d": 9, "watch_hours_365d": 1240, "shorts_views_90d": 180000,
                "stayed_to_watch_pct": 41.5, "avg_viewed_pct": 62.0, "monetized_streams": []}
        self.assertEqual(req, {"action", "channel", "observed_at"})
        self.assertTrue(set(body) - req <= opt)
        status, p = call(t, body)
        self.assertEqual(status, 200, p)
        commit = dict(body, action="r5_growth_snapshot_commit", revision=p["revision"], digest=p["digest"], confirm=True)
        status, r = call(t, commit)
        self.assertEqual(status, 200, r)
        self.assertEqual(r["monetization"]["YouTube"]["subscribers"], 312)


class B2OfferAttribution(unittest.TestCase):
    """Journey h: a 10X social click should be attributed to the offer it led to."""

    def test_manager_evidence_accepts_native_crm_wins(self):
        result = unittest.TestResult()
        bridge.PepperBridgeTests("test_manager_evidence_valid_accepts_native_crm_and_exposes_offer_bookings").run(result)
        self.assertTrue(result.wasSuccessful(), result.failures + result.errors)

    def test_website_utms_still_classify(self):
        tags = {"utm_source": "website", "utm_medium": "website", "utm_campaign": "r5_offer", "utm_content": "r5-cost-assessment"}
        self.assertEqual(vision.classify_offer(tags, NOW.isoformat(), NOW), "cloud_cost_assessment")

    @unittest.expectedFailure
    def test_social_utms_classify(self):
        # OPEN (nick-fury/vision.py classify_offer): only utm_source=website is accepted.
        for source in ("youtube", "instagram", "linkedin"):
            tags = {"utm_source": source, "utm_medium": "social", "utm_campaign": "r5_offer", "utm_content": "r5-cost-assessment"}
            self.assertEqual(vision.classify_offer(tags, NOW.isoformat(), NOW), "cloud_cost_assessment", source)

    @unittest.expectedFailure
    def test_calendar_with_more_than_25_events_does_not_raise(self):
        # OPEN (nick-fury/vision.py calendar): >25 events raises "calendar window exceeds bound".
        events = [{"uri": "https://api.calendly.com/scheduled_events/E" + str(i), "created_at": NOW.isoformat(), "start_time": NOW.isoformat()} for i in range(26)]

        def read(kind, path, token):
            if path == "users/me":
                return {"resource": {"scheduling_url": vision.CAL, "uri": "https://api.calendly.com/users/U1"}}
            if path.startswith("scheduled_events?"):
                return {"collection": events, "pagination": {}}
            return {"collection": [], "pagination": {}}

        with patch.object(vision, "credential", return_value="token"):
            vision.calendar(None, NOW, [], read=read)

    @unittest.expectedFailure
    def test_landing_pages_forward_incoming_utms(self):
        # OPEN (docs/cloud-cost-audit, docs/partners): booking links hardcode utm_source=website.
        for page in ("docs/cloud-cost-audit/index.html", "docs/partners/index.html"):
            self.assertNotIn("utm_source=website", (ROOT / page).read_text(encoding="utf-8"), page)


class B3PepperLedger(unittest.TestCase):
    """Journey f: what FRIDAY records on approval is what Pepper reads."""

    def test_approval_bridge_payload_is_accepted_by_nick_fury_and_feeds_pepper(self):
        t = e2e.FakeDynamoTable()
        fp = "d" * 64
        status, r = call(t, {"action": "r5_asset_approve_commit", "fingerprint": fp, "channel": "LinkedIn", "kind": "text", "rights_clear": True,
                             "technical_review": fp, "owner_approval": fp})
        self.assertEqual(status, 200, r)
        bridge_payload = r["pepper_sync"]
        self.assertEqual((bridge_payload["endpoint"], bridge_payload["action"], bridge_payload["confirm"]), ("nick-fury", "nick_fury_sync_approved_assets", True))
        # The dashboard forwards exactly {action, assets, confirm} (see the pepper harness test).
        forwarded = {"action": bridge_payload["action"], "assets": bridge_payload["assets"], "confirm": True}
        self.assertEqual(set(forwarded), mock_keys("nick_fury_sync_approved_assets"))

        fury = bridge.StrictFakeTable()
        client = bridge.StubLambdaClient(fury, NOW)
        with patch.dict(os.environ, {"HAWKEYE_FUNCTION": "hawkeye-fn"}):
            res = manager.sync_approved_assets_action(client, forwarded, NOW)
        self.assertEqual(res["statusCode"], 200, res["body"])
        body = json.loads(res["body"])
        self.assertEqual((body["status"], body["count"]), ("SYNCED", 1))
        self.assertFalse(body["publication_authorized"])

    def test_budget_and_reserve_bodies_match_the_dashboard(self):
        self.assertEqual(mock_keys("nick_fury_record_budget_check"), {"action", "budget_ok", "source", "spend_note", "observed_at", "confirm"})
        self.assertEqual(mock_keys("nick_fury_reserve_asset"), {"action", "day", "channel", "fingerprint", "confirm"})
        result = unittest.TestResult()
        for name in ("test_sync_budget_preflight_pepper_propose_and_reserve_no_publish", "test_reserve_fails_closed_without_budget_or_invalid_video_thor"):
            bridge.PepperBridgeTests(name).run(result)
        self.assertTrue(result.wasSuccessful(), result.failures + result.errors)


class H1Hawkeye(unittest.TestCase):
    """Journey j: yesterday's SUBMITTED LinkedIn delivery gets reconciled."""

    def setUp(self):
        self.table = e2e.FakeDynamoTable()
        record = {"day": YESTERDAY, "channel": "LinkedIn", "status": "SUBMITTED", "group": "grp_8f2a", "draft_fingerprint": "e" * 64}
        self.table.rows["nickfury#delivery#" + YESTERDAY + "#linkedin"] = {"pk": "nickfury#delivery#" + YESTERDAY + "#linkedin", "data": json.dumps(record), "status": "SUBMITTED"}
        self.table.rows["nickfury#delivery#" + DAY + "#status"] = {"pk": "nickfury#delivery#" + DAY + "#status", "data": json.dumps({"observed_at": (NOW - timedelta(hours=1)).isoformat()})}

    def test_manager_dispatches_reconcile_for_yesterday(self):
        client = RecordingLambda()
        env = {"WORKFLOW_TABLE": "wf", "LEGACY_TABLE": "legacy", "HAWKEYE_FUNCTION": "hawkeye-fn"}
        with patch.dict(sys.modules, {"boto3": fake_boto3({"wf": self.table, "legacy": e2e.FakeDynamoTable()}, client)}), \
                patch.dict(os.environ, env, clear=True), fixed_clock(manager), \
                patch.object(manager, "tick", return_value={"status": "MANAGED", "day": DAY}), \
                patch.object(manager, "revision_dispatch", return_value=None):
            result = manager.handler({"action": "nick_fury_tick"}, None)
        self.assertEqual(result.get("hawkeye_dispatch"), "ACCEPTED")
        self.assertIn(("hawkeye-fn", "Event", {"action": "hawkeye_reconcile", "day": YESTERDAY}), client.calls)

    @unittest.expectedFailure
    def test_hawkeye_accepts_the_reconcile_for_yesterday(self):
        # OPEN (nick-fury/hawkeye.py handler): any event whose day is not today is REJECTED,
        # so the dispatch above is dropped and yesterday's delivery stays SUBMITTED.
        with patch.dict(sys.modules, {"boto3": fake_boto3({"wf": self.table}, RecordingLambda())}), \
                patch.dict(os.environ, {"WORKFLOW_TABLE": "wf"}), fixed_clock(hawkeye):
            try:
                rejected = hawkeye.handler({"action": "hawkeye_reconcile", "day": YESTERDAY}, None) == {"status": "REJECTED"}
            except Exception:
                rejected = False
        self.assertFalse(rejected)


class H2NewAccount(unittest.TestCase):
    """Journeys a, b, d, i on a brand-new account."""

    def test_empty_crm_can_be_started_from_the_dashboard(self):
        t = e2e.FakeDynamoTable()
        self.assertEqual(call(t, {"action": "native_crm_list"}, chat.crm_operation)[1]["state"], "NOT_MIGRATED")
        manifest = {"source": "OWNER_REVIEWED", "companies": [], "contacts": [], "deals": [], "activities": []}
        status, p = call(t, {"action": "native_crm_import_preview", "manifest": manifest}, chat.crm_operation)
        self.assertEqual(status, 200, p)
        status, r = call(t, {"action": "native_crm_import_commit", "manifest": manifest, "revision": p["revision"], "digest": p["digest"], "confirm": True}, chat.crm_operation)
        self.assertEqual(status, 200, r)
        self.assertEqual(call(t, {"action": "native_crm_list"}, chat.crm_operation)[1]["state"], "OBSERVED")

    def test_business_view_on_a_new_account_is_explicit_not_an_error(self):
        status, r = call(e2e.FakeDynamoTable(), {"action": "r5_business_view"})
        self.assertEqual(status, 200, r)
        self.assertIsNone(r["stages"])
        self.assertIsNone(r["cash_received"])

    @unittest.expectedFailure
    def test_daily_review_queue_is_exposed_to_the_dashboard(self):
        # OPEN (friday-next/chat.py): daily_review_queue exists only in native_sales_tick.py.
        self.assertIn("daily_review_queue", (ROOT / "friday-next" / "chat.py").read_text(encoding="utf-8"))


class H3Deals(unittest.TestCase):
    """Journey c: deals without a value."""

    def test_blank_amount_can_be_set_when_the_deal_moves(self):
        t = e2e.FakeDynamoTable()
        deal_id, rev = crm_with_deal(t, amount=None)
        body = {"action": "native_crm_deal_stage", "revision": rev, "confirm": True, "id": deal_id, "stage": "DISCOVERY",
                "note": "Scoping call done; they agreed the budget", "amount": "120000"}
        self.assertTrue(set(body) - set(mock_keys_stage()) <= {"amount", "campaign"})
        status, r = call(t, body, chat.crm_operation)
        self.assertEqual(status, 200, r)
        deal = call(t, {"action": "native_crm_list"}, chat.crm_operation)[1]["deals"][0]
        self.assertEqual((deal["amount"], deal["currency"]), ("120000", "INR"))

    @unittest.expectedFailure
    def test_currency_can_be_set_on_a_currency_less_deal(self):
        # OPEN (friday-next/chat.py native_crm_deal_stage): no currency field, and an amount
        # needs an existing 3-letter currency, so imported currency-less deals stay unpriced.
        t = e2e.FakeDynamoTable()
        deal_id, rev = crm_with_deal(t, currency="", amount=None)
        status, r = call(t, {"action": "native_crm_deal_stage", "revision": rev, "confirm": True, "id": deal_id, "stage": "DISCOVERY",
                             "note": "Scoping call done; they agreed the budget", "amount": "120000", "currency": "INR"}, chat.crm_operation)
        self.assertEqual(status, 200, r)


def mock_keys_stage():
    seg = MOCK[MOCK.index("native_crm_deal_stage(b){"):]
    return set(re.findall(r"'([a-z0-9_]+)'", re.search(r"subset\(b,\[([^\]]*)\]", seg).group(1)))


class M1Growth(unittest.TestCase):
    @unittest.expectedFailure
    def test_pack_id_is_unique_per_creation(self):
        # OPEN (friday-next/chat.py r5_build_10x_pack): pack_id hashes topic, offer and day only.
        t = e2e.FakeDynamoTable()
        first = call(t, pack_body())[1]["pack"]["pack_id"]
        second = call(t, pack_body())[1]["pack"]["pack_id"]
        self.assertNotEqual(first, second)

    def test_monetization_exposes_the_fields_the_dashboard_shows(self):
        m = chat.r5_monetization_status({}, None)
        self.assertTrue({"source", "fields_from_manual", "recommended_path"} <= set(m["YouTube"]))
        self.assertTrue({"saves", "shares", "source", "fields_from_manual"} <= set(m["Instagram"]))
        self.assertTrue({"saves", "shares", "day1_monetization_ready", "source"} <= set(m["LinkedIn"]))


class M2AssistantContext(unittest.TestCase):
    @unittest.expectedFailure
    def test_assistant_context_includes_r5_summaries(self):
        # OPEN (friday-next/chat.py ask): Bedrock sees business_context + executive_snapshot only.
        src = (ROOT / "friday-next" / "chat.py").read_text(encoding="utf-8")
        start = src.index("snapshot = business_context(operational_snapshot(")
        segment = src[start:src.index(".converse(", start)]
        self.assertRegex(segment, r"r5_|crm_load|receipts")


if __name__ == "__main__":
    unittest.main()
