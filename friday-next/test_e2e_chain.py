"""End-to-end technical verification of the Avengers sales & marketing engine.

Drives real Lambda handler functions (FRIDAY chat, Vision, Nick Fury manager,
Hawkeye, Daredevil) against an in-memory DynamoDB enforcing ConditionExpression
CAS semantics. No live AWS calls, no sends, and no publishing.
"""
import copy
import io
import json
import os
import re
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from botocore.exceptions import ClientError

ROOT = Path(__file__).resolve().parent.parent
for folder in ("friday-next", "nick-fury", "launchlayer-operations"):
    path = str(ROOT / folder)
    if path not in sys.path:
        sys.path.append(path)

import chat
import hawkeye
import manager
import native_sales_tick
import vision

OWNER_SUB = "owner-sub-e2e"
OWNER_KEY = "user#" + OWNER_SUB
CLIENT_ID = "cognito-client-e2e"
ISSUER = "https://cognito-idp.ap-south-1.amazonaws.com/ap-south-1_e2e"
NOW = datetime(2026, 12, 9, 17, 30, tzinfo=chat.IST)
DAY = NOW.date().isoformat()


class FakeDynamoTable:
    """In-memory DynamoDB Table enforcing ConditionExpression rev & status CAS."""

    def __init__(self, name="launchlayer-friday-next"):
        self.name = name
        self.rows = {}

    def get_item(self, Key, ConsistentRead=True):
        pk = Key["pk"]
        return {"Item": copy.deepcopy(self.rows[pk])} if pk in self.rows else {}

    def _eval_condition(self, cur, expr, names, values):
        expr = " ".join(expr.split())
        vals = values or {}
        if expr == "attribute_not_exists(pk)":
            return cur is None
        if expr == "attribute_not_exists(rev)":
            return cur is not None and "rev" not in cur
        if expr in ("attribute_not_exists(pk) OR rev=:rev", "attribute_not_exists(pk) OR rev = :rev"):
            return cur is None or cur.get("rev") == vals[":rev"]
        if expr in ("rev=:r", "rev = :r"):
            return cur is not None and cur.get("rev") == vals[":r"]
        if expr in ("rev=:rev", "rev = :rev"):
            return cur is not None and cur.get("rev") == vals[":rev"]
        if expr in ("#s = :s", "#s=:s"):
            attr = (names or {})["#s"]
            return cur is not None and cur.get(attr) == vals[":s"]
        if expr in ("#s=:running", "#s = :running"):
            attr = (names or {})["#s"]
            return cur is not None and cur.get(attr) == vals[":running"]
        if expr in ("#s=:running AND #d=:claimed", "#s = :running AND #d = :claimed"):
            sa, da = (names or {})["#s"], (names or {})["#d"]
            return cur is not None and cur.get(sa) == vals[":running"] and cur.get(da) == vals[":claimed"]
        if expr in ("#s=:blocked AND #d=:prior", "#s = :blocked AND #d = :prior"):
            sa, da = (names or {})["#s"], (names or {})["#d"]
            return cur is not None and cur.get(sa) == vals[":blocked"] and cur.get(da) == vals[":prior"]
        if expr == "attribute_not_exists(attempts) OR attempts < :limit":
            return cur is None or "attempts" not in cur or cur["attempts"] < vals[":limit"]
        raise AssertionError(f"Unhandled ConditionExpression: {expr}")

    def put_item(self, Item, ConditionExpression=None, ExpressionAttributeNames=None, ExpressionAttributeValues=None):
        pk = Item["pk"]
        cur = self.rows.get(pk)
        if ConditionExpression and not self._eval_condition(cur, ConditionExpression, ExpressionAttributeNames, ExpressionAttributeValues):
            raise ClientError({"Error": {"Code": "ConditionalCheckFailedException", "Message": "CAS conflict"}}, "PutItem")
        self.rows[pk] = copy.deepcopy(Item)
        return {"ResponseMetadata": {"HTTPStatusCode": 200}}

    def update_item(self, Key, UpdateExpression, ConditionExpression=None, ExpressionAttributeNames=None, ExpressionAttributeValues=None):
        pk = Key["pk"]
        cur = copy.deepcopy(self.rows.get(pk))
        if ConditionExpression and not self._eval_condition(cur, ConditionExpression, ExpressionAttributeNames, ExpressionAttributeValues):
            raise ClientError({"Error": {"Code": "ConditionalCheckFailedException", "Message": "Quota exceeded"}}, "UpdateItem")
        item = cur or {"pk": pk}
        vals = ExpressionAttributeValues or {}
        if UpdateExpression == "SET expires = :expiry ADD attempts :one":
            item["expires"] = vals[":expiry"]
            item["attempts"] = int(item.get("attempts", 0)) + int(vals[":one"])
        else:
            raise AssertionError(f"Unhandled UpdateExpression: {UpdateExpression}")
        self.rows[pk] = item
        return {"Attributes": copy.deepcopy(item)}


class FakeDynamoResource:
    def __init__(self, tables):
        self.tables = tables

    def Table(self, name):
        return self.tables[name]


class FakeLambdaClient:
    """Dispatches synchronous Nick Fury -> Hawkeye calls in-process."""

    def __init__(self, tables, now):
        self.tables = tables
        self.now = now
        self.invocations = []

    def invoke(self, FunctionName, InvocationType="RequestResponse", Payload=b"{}"):
        payload = json.loads(Payload.decode())
        self.invocations.append((FunctionName, InvocationType, payload))
        if FunctionName in ("hawkeye-fn","intake-fn"):
            fixed_dt = _FixedDatetime(self.now)
            with (
                patch.dict(os.environ, {"WORKFLOW_TABLE": "launchlayer-friday-next"}),
                patch.object(hawkeye, "datetime", fixed_dt),
                patch("boto3.resource", return_value=FakeDynamoResource(self.tables)),
            ):
                res = (hawkeye.intake_handler if FunctionName == "intake-fn" else hawkeye.handler)(payload, None)
            return {"StatusCode": 200, "Payload": io.BytesIO(json.dumps(res).encode())}
        raise AssertionError(f"Unexpected lambda invoke: {FunctionName}")


def _FixedDatetime(fixed):
    class FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed if tz is None else fixed.astimezone(tz)
    return FixedDatetime


def auth_event(body):
    return {
        "requestContext": {
            "http": {"method": "POST"},
            "authorizer": {
                "jwt": {
                    "claims": {
                        "token_use": "id",
                        "email": "admin@launchlayer.in",
                        "email_verified": "true",
                        "aud": CLIENT_ID,
                        "iss": ISSUER,
                        "cognito:username": "google_owner_1",
                        "sub": OWNER_SUB,
                    }
                }
            },
        },
        "body": json.dumps(body),
    }


class EndToEndChainTests(unittest.TestCase):
    def setUp(self):
        self.main_table = FakeDynamoTable("launchlayer-friday-next")
        self.legacy_table = FakeDynamoTable("launchlayer-sales-dev-ledger")
        self.tables = {
            "launchlayer-friday-next": self.main_table,
            "launchlayer-sales-dev-ledger": self.legacy_table,
        }
        self.legacy_table.rows["friday#manager"] = {
            "pk": "friday#manager",
            "data": json.dumps({
                "sales": "Legacy summary",
                "budget": "INR 45 / INR 300",
                "calendar": "Active",
                "status": "OK",
                "orders": [],
                "posts": [{
                    "campaign": "ll-li-2026-12-08",
                    "channel": "LinkedIn",
                    "state": "published",
                    "at": (NOW - timedelta(days=1)).isoformat(),
                    "posted_id": "urn:li:share:987654",
                }],
            }),
        }
        self.lambda_client = FakeLambdaClient(self.tables, NOW)
        self.publora_calls = []

    def _call_friday(self, body):
        fixed_dt = _FixedDatetime(NOW)
        env = {
            "CHAT_TABLE": "launchlayer-friday-next",
            "OPERATIONS_TABLE": "launchlayer-sales-dev-ledger",
            "CLIENT_ID": CLIENT_ID,
            "ISSUER": ISSUER,
            "MODEL_ID": "apac.amazon.nova-micro-v1:0",
        }
        with (
            patch.dict(os.environ, env),
            patch.object(chat, "datetime", fixed_dt),
            patch.object(chat.time, "time", return_value=int(NOW.timestamp())),
            patch("boto3.resource", return_value=FakeDynamoResource(self.tables)),
            patch("boto3.client", side_effect=AssertionError("Bedrock should not be called in deterministic E2E path")),
        ):
            res = chat.handler(auth_event(body), None)
        return res["statusCode"], json.loads(res["body"])

    def _call_manager(self, body):
        fixed_dt = _FixedDatetime(NOW)
        env = {
            "WORKFLOW_TABLE": "launchlayer-friday-next",
            "LEGACY_TABLE": "launchlayer-sales-dev-ledger",
            "HAWKEYE_FUNCTION": "hawkeye-fn", "HAWKEYE_INTAKE_FUNCTION": "intake-fn",
            "CLIENT_ID": CLIENT_ID,
            "ISSUER": ISSUER,
        }

        def boto_client(service, **_kw):
            if service == "lambda":
                return self.lambda_client
            raise AssertionError(f"Unexpected boto3.client({service})")

        with (
            patch.dict(os.environ, env),
            patch.object(manager, "datetime", fixed_dt),
            patch("boto3.resource", return_value=FakeDynamoResource(self.tables)),
            patch("boto3.client", side_effect=boto_client),
        ):
            res = manager.handler(auth_event(body), None)
        return res["statusCode"], json.loads(res["body"])

    def _preflight_api(self, path, payload=None, idempotency=None):
        self.publora_calls.append((path, payload))
        if payload is not None:
            raise AssertionError(f"Publishing endpoint must NEVER be called: {path}")
        if path == "platform-connections":
            return {
                "success": True,
                "connections": [
                    {"platformId": v, "connectionStatus": "active", "tokenStatus": "valid"}
                    for v in hawkeye.PAGES.values()
                ],
            }
        if path == "account-context":
            return {
                "success": True,
                "context": {
                    "quotas": {
                        "monthlyPosts": {"scope": "account", "remaining": 8},
                        "scheduledPosts": {"remaining": 8, "used": 0},
                    },
                    "features": {"publishing": True},
                },
            }
        if path == hawkeye.QUEUE_PATH:
            return {"success": True, "posts": [], "pagination": {"page": 1, "hasNextPage": False, "totalItems": 0}}
        raise AssertionError(f"Unexpected path: {path}")

    def test_condition_expression_cas_enforcement(self):
        self.main_table.put_item(Item={"pk": "k1", "rev": 1, "data": "a"}, ConditionExpression="attribute_not_exists(pk)")
        with self.assertRaises(ClientError):
            self.main_table.put_item(Item={"pk": "k1", "rev": 2, "data": "b"}, ConditionExpression="attribute_not_exists(pk)")
        with self.assertRaises(ClientError):
            self.main_table.put_item(
                Item={"pk": "k1", "rev": 2, "data": "b"},
                ConditionExpression="rev = :rev",
                ExpressionAttributeValues={":rev": 99},
            )
        self.main_table.put_item(
            Item={"pk": "k1", "rev": 2, "data": "b"},
            ConditionExpression="rev = :rev",
            ExpressionAttributeValues={":rev": 1},
        )
        self.assertEqual(self.main_table.rows["k1"]["rev"], 2)

    def test_full_end_to_end_avengers_chain(self):
        # ── 1. Migrate empty NativeCRM & import reviewed lead -> promote -> proposal -> stage -> WON -> receipt -> cash ──
        manifest = {
            "source": "OWNER_REVIEWED",
            "companies": [{"source_id": "comp-1", "domain": "finops-client.example", "name": "FinOps Client"}],
            "contacts": [{"source_id": "cont-1", "email": "cto@finops-client.example", "domain": "finops-client.example", "name": "CTO", "title": "CTO", "opt_out": None}],
            "deals": [],
            "activities": [],
        }
        st, crm_prev = self._call_friday({"action": "native_crm_import_preview", "manifest": manifest})
        self.assertEqual(st, 200)
        st, crm_comm = self._call_friday({
            "action": "native_crm_import_commit",
            "manifest": manifest,
            "revision": crm_prev["revision"],
            "digest": crm_prev["digest"],
            "confirm": True,
        })
        self.assertEqual(st, 200)

        lead = {
            "domain": "agency-buyer.example",
            "source_url": "https://news.ycombinator.com/item?id=42001234",
            "observed_at": (NOW - timedelta(hours=4)).isoformat(),
            "intent_kind": "EXPLICIT_REQUEST",
            "score": 88,
            "next_action": "VERIFY_PUBLIC_REQUEST",
        }
        st, lp = self._call_friday({"action": "r5_leads_preview", "leads": [lead]})
        self.assertEqual(st, 200)
        st, lc = self._call_friday({
            "action": "r5_leads_commit",
            "leads": [lead],
            "revision": lp["revision"],
            "digest": lp["digest"],
            "confirm": True,
        })
        self.assertEqual(st, 200)
        self.assertEqual(lc["sent"], 0)
        # Replay commit hits CAS 409
        st_dup, _ = self._call_friday({
            "action": "r5_leads_commit",
            "leads": [lead],
            "revision": lp["revision"],
            "digest": lp["digest"],
            "confirm": True,
        })
        self.assertEqual(st_dup, 409)

        lead_id = chat.crm_ident("r5-lead", lead["domain"] + ":" + lead["source_url"])
        st, pp = self._call_friday({
            "action": "r5_lead_promote_preview",
            "lead_id": lead_id,
            "company_name": "Agency Buyer Ltd",
            "deal_name": "AWS FinOps Assessment",
            "currency": "INR",
        })
        self.assertEqual(st, 200)
        st, pc = self._call_friday({
            "action": "r5_lead_promote_commit",
            "lead_id": lead_id,
            "company_name": "Agency Buyer Ltd",
            "deal_name": "AWS FinOps Assessment",
            "currency": "INR",
            "revision": pp["revision"],
            "digest": pp["digest"],
            "confirm": True,
        })
        self.assertEqual(st, 200)
        deal_id = pc["deal_id"]

        st, prop = self._call_friday({
            "action": "r5_proposal_preview",
            "deal_id": deal_id,
            "scope": "Bounded white-label AWS billing & NAT Gateway audit",
            "deliverables": "Redacted findings report and Terraform remediations",
            "price": "45000",
            "delivery_cost": "15000",
            "min_margin_pct": "30",
            "currency": "INR",
        })
        self.assertEqual(st, 200)
        self.assertTrue(prop["margin_met"])
        self.assertFalse(prop["send_authorized"])

        # Advance deal QUALIFIED -> DISCOVERY -> PROPOSAL -> WON with amount & campaign tag
        _, crm_list = self._call_friday({"action": "native_crm_list"})
        rev = crm_list["revision"]
        for stage, extra in (
            ("DISCOVERY", {}),
            ("PROPOSAL", {"amount": "45000", "campaign": "ll-li-2026-12-08"}),
            ("WON", {"amount": "45000", "campaign": "ll-li-2026-12-08"}),
        ):
            st, res = self._call_friday({
                "action": "native_crm_deal_stage",
                "revision": rev,
                "confirm": True,
                "id": deal_id,
                "stage": stage,
                "note": f"Owner recorded stage {stage} after discovery verification",
                **extra,
            })
            self.assertEqual(st, 200)
            rev = res["revision"]

        ev_hash = "c" * 64
        st, rp = self._call_friday({
            "action": "r5_receipt_preview",
            "receipt_id": "inv-e2e-001",
            "deal_id": deal_id,
            "amount": "45000",
            "currency": "INR",
            "received_at": (NOW - timedelta(minutes=20)).isoformat(),
            "evidence_sha256": ev_hash,
        })
        self.assertEqual(st, 200)
        st, rc = self._call_friday({
            "action": "r5_receipt_commit",
            "receipt_id": "inv-e2e-001",
            "deal_id": deal_id,
            "amount": "45000",
            "currency": "INR",
            "received_at": (NOW - timedelta(minutes=20)).isoformat(),
            "evidence_sha256": ev_hash,
            "revision": rp["revision"],
            "digest": rp["digest"],
            "confirm": True,
        })
        self.assertEqual(st, 200)
        self.assertEqual(rc["cash_received"], {"INR": "45000"})

        # ── 2. Offer-page booking -> Vision -> Manager advance -> visible across Nick Fury & FRIDAY ──
        with patch.object(manager, "datetime", _FixedDatetime(NOW)):
            init_tick = manager.tick(self.main_table, self.legacy_table, NOW)
        self.assertEqual(init_tick["status"], "MANAGED")

        ssm = Mock()
        ssm.get_parameter.return_value = {"Parameter": {"Type": "SecureString", "Value": "cal-tok"}}

        def cal_read(_, path, _tok):
            if path == "users/me":
                return {"resource": {"scheduling_url": vision.CAL, "uri": "https://api.calendly.com/users/u1"}}
            if path.startswith("scheduled_events?"):
                return {"collection": [{"uri": "https://api.calendly.com/scheduled_events/ev1"}], "pagination": {}}
            return {
                "collection": [{
                    "uri": "https://api.calendly.com/invitees/inv-offer-1",
                    "created_at": (NOW - timedelta(minutes=30)).isoformat(),
                    "tracking": {
                        "utm_source": "website",
                        "utm_medium": "website",
                        "utm_campaign": "r5_offer",
                        "utm_content": "r5-cost-assessment",
                    },
                }],
                "pagination": {},
            }

        collectors = {
            "Calendly": lambda n, posts: vision.calendar(ssm, n, posts, read=cal_read),
            "NativeCRM": lambda n, posts: vision.native_crm(self.main_table, OWNER_KEY, n, posts),
        }
        vres = vision.run(self.main_table, self.legacy_table, DAY, NOW, collectors, clock=lambda: NOW)
        self.assertEqual(vres["status"], "COMPLETE")

        with (
            patch.object(manager, "datetime", _FixedDatetime(NOW)),
        ):
            tick_res = manager.tick(self.main_table, self.legacy_table, NOW)
        self.assertEqual(tick_res["status"], "MANAGED")

        st, nf_status = self._call_manager({"action": "nick_fury_status"})
        self.assertEqual(st, 200)
        self.assertEqual(nf_status["plan"]["vision_summary"]["offer_bookings"], 1)
        self.assertEqual(nf_status["plan"]["vision_summary"]["offer_booking_breakdown"], {"cloud_cost_assessment": 1})
        self.assertEqual(nf_status["plan"]["vision_summary"]["matched_wins"], 1)

        st, bview = self._call_friday({"action": "r5_business_view"})
        self.assertEqual(st, 200)
        self.assertEqual(bview["cash_received"], {"INR": "45000"})
        self.assertEqual(bview["stages"]["WON"]["known_value"], {"INR": "45000"})
        self.assertEqual(bview["offer_bookings"], 1)
        self.assertEqual(bview["offer_booking_breakdown"], {"cloud_cost_assessment": 1})

        st, tview = self._call_friday({"action": "r5_thor_view"})
        self.assertEqual(st, 200)
        self.assertEqual(tview["cash_received"], {"INR": "45000"})
        self.assertEqual(tview["offer_bookings"], 1)
        self.assertEqual(tview["offer_booking_breakdown"], {"cloud_cost_assessment": 1})

        st, ex = self._call_friday({"action": "executive_status"})
        self.assertEqual(st, 200)
        self.assertEqual(ex["vision"]["offer_bookings"], 1)
        self.assertEqual(ex["vision"]["crm_source"], "NativeCRM")

        st, hist = self._call_friday({"action": "history"})
        self.assertEqual(st, 200)
        st, ask = self._call_friday({"action": "ask", "message": "Give me a daily briefing", "revision": hist["revision"]})
        self.assertEqual(st, 200)
        self.assertIn("offer-page bookings: 1", ask["messages"][-1]["content"])

        # ── 3. Growth snapshot -> monetization -> safe R10 draft pack -> asset approve -> Pepper bridge -> Hawkeye reserve ──
        st, gsp = self._call_friday({
            "action": "r5_growth_snapshot_preview",
            "channel": "YouTube",
            "observed_at": (NOW - timedelta(minutes=10)).isoformat(),
            "subscribers_or_followers": 640,
            "uploads_90d": 14,
            "watch_hours_365d": 2200,
            "shorts_views_90d": 60000,
            "stayed_to_watch_pct": 53.0,
            "avg_viewed_pct": 86.0,
            "monetized_streams": ["service_pilot"],
        })
        self.assertEqual(st, 200)
        self.assertEqual(gsp["monetization"]["LinkedIn"]["verified_cash"], {"INR": "45000"})
        st, gsc = self._call_friday({
            "action": "r5_growth_snapshot_commit",
            "channel": "YouTube",
            "observed_at": (NOW - timedelta(minutes=10)).isoformat(),
            "subscribers_or_followers": 640,
            "uploads_90d": 14,
            "watch_hours_365d": 2200,
            "shorts_views_90d": 60000,
            "stayed_to_watch_pct": 53.0,
            "avg_viewed_pct": 86.0,
            "monetized_streams": ["service_pilot"],
            "revision": gsp["revision"],
            "digest": gsp["digest"],
            "confirm": True,
        })
        self.assertEqual(st, 200)
        self.assertEqual(gsc["monetization"]["LinkedIn"]["verified_cash"], {"INR": "45000"})

        strong_hooks = [
            {"text": "Why NAT transfer spikes during AWS S3 backups", "scores": {"specificity": 4, "curiosity": 4, "visible_proof": 4, "truthfulness": 4, "audience_fit": 3}},
            {"text": "Check route tables before resizing NAT Gateways", "scores": {"specificity": 3, "curiosity": 3, "visible_proof": 3, "truthfulness": 4, "audience_fit": 3}},
            {"text": "Sandbox check for AWS NAT Gateway routing", "scores": {"specificity": 3, "curiosity": 3, "visible_proof": 3, "truthfulness": 4, "audience_fit": 3}},
            {"text": "How VPC endpoints isolate S3 traffic in lab", "scores": {"specificity": 3, "curiosity": 3, "visible_proof": 3, "truthfulness": 4, "audience_fit": 3}},
            {"text": "AWS VPC traffic inspection without blind spots", "scores": {"specificity": 3, "curiosity": 3, "visible_proof": 3, "truthfulness": 4, "audience_fit": 3}},
        ]
        # Unsafe claims / links are rejected fail-closed
        st_bad, _ = self._call_friday({
            "action": "r5_content_pack_create",
            "topic": "We guarantee 90% AWS savings",
            "symptom": "High NAT bill",
            "lab_proof": "Sandbox trace",
            "offer_tag": "r5-cost-assessment",
            "dm_keyword": "FINOPS",
            "hooks": strong_hooks,
        })
        self.assertEqual(st_bad, 400)

        st, pack_res = self._call_friday({
            "action": "r5_content_pack_create",
            "topic": "AWS NAT Gateway S3 Routing",
            "symptom": "Private subnets route S3 backups through paid NAT gateways",
            "lab_proof": "VPC Gateway Endpoint routes S3 traffic locally in sandbox trace",
            "offer_tag": "r5-cost-assessment",
            "dm_keyword": "FINOPS",
            "hooks": strong_hooks,
        })
        self.assertEqual(st, 200)
        self.assertTrue(pack_res["draft_only"])
        self.assertFalse(pack_res["publish_authorized"])
        pack = pack_res["pack"]
        self.assertEqual(pack["status"], "DRAFT_REQUIRES_REVIEW")
        self.assertTrue(pack["r10_rules"]["labeled_lab"])
        self.assertTrue(all(a["draft"] is True and a["publish_authorized"] is False and a["lab_label"] == "LAB_DEMONSTRATION_ONLY" for a in pack["assets"]))

        fp_yt = "e" * 64
        fp_li = "f" * 64
        st, app_yt = self._call_friday({
            "action": "r5_asset_approve_commit",
            "fingerprint": fp_yt,
            "channel": "YouTube",
            "kind": "video",
            "rights_clear": True,
            "technical_review": fp_yt,
            "owner_approval": fp_yt,
            "thor_final_review": fp_yt,
            "thor_score": 97,
            "thor_opening_scores": {"specificity": 4, "curiosity": 4, "visible_proof": 4, "truthfulness": 3, "audience_fit": 4},
        })
        self.assertEqual(st, 200)
        st, app_li = self._call_friday({
            "action": "r5_asset_approve_commit",
            "fingerprint": fp_li,
            "channel": "LinkedIn",
            "kind": "text",
            "rights_clear": True,
            "technical_review": fp_li,
            "owner_approval": fp_li,
        })
        self.assertEqual(st, 200)
        pepper_sync = app_li["pepper_sync"]
        self.assertEqual(pepper_sync["action"], "nick_fury_sync_approved_assets")
        self.assertEqual(len(pepper_sync["assets"]), 2)

        st, gv_before = self._call_friday({"action": "r5_growth_view"})
        self.assertEqual(st, 200)
        self.assertFalse(gv_before["pepper_ledger"]["synced"])
        self.assertEqual(gv_before["pepper_ledger"]["pending_sync_count"], 2)

        # Independent test signers supply the proofs missing from the draft.
        from test_hawkeye_native_campaign import sign_reserve
        sign_reserve(pepper_sync["assets"],NOW)
        st, sync_out = self._call_manager({
            "action": pepper_sync["action"],
            "assets": pepper_sync["assets"],
            "confirm": True,
        })
        self.assertEqual(st, 200)
        self.assertEqual(sync_out["count"], 2)
        self.assertFalse(sync_out["publication_authorized"])

        st, gv_after = self._call_friday({"action": "r5_growth_view"})
        self.assertEqual(st, 200)
        self.assertTrue(gv_after["pepper_ledger"]["synced"])
        self.assertEqual(gv_after["pepper_ledger"]["pending_sync_count"], 0)
        self.assertEqual(gv_after["available_reserve"], {"YouTube": 1, "Instagram": 0, "LinkedIn": 1})

        # Preflight + Budget + Pepper evaluation
        hawkeye.preflight(self.main_table, DAY, NOW, self._preflight_api, legacy_disabled=True)
        st, bud_out = self._call_manager({
            "action": "nick_fury_record_budget_check",
            "budget_ok": True,
            "source": "AWS Cost Explorer",
            "spend_note": "INR 45 MTD under INR 300 target",
            "observed_at": NOW.isoformat(),
            "confirm": True,
        })
        self.assertEqual(st, 200)

        st, nf_ready = self._call_manager({"action": "nick_fury_status"})
        self.assertEqual(st, 200)
        pm = nf_ready["plan"]["pepper_marketing"]
        self.assertTrue(pm["inventory_complete"])
        self.assertTrue(pm["budget_verified"])
        self.assertFalse(pm["publication_authorized"])
        self.assertEqual(pm["reservation_candidates"], {"LinkedIn": fp_li, "YouTube": fp_yt})

        # Reserve YouTube asset via Pepper -> Hawkeye (NO publishing)
        st, res_out = self._call_manager({
            "action": "nick_fury_reserve_asset",
            "day": DAY,
            "channel": "YouTube",
            "fingerprint": fp_yt,
            "confirm": True,
        })
        self.assertEqual(st, 200)
        self.assertEqual(res_out["status"], "RESERVED")
        self.assertFalse(res_out["publication_authorized"])
        self.assertFalse(res_out["send_authorized"])
        self.assertTrue(all(path != "create-post" for path, _ in self.publora_calls))

        # Re-checking status shows YouTube consumed, duplicate reserve blocked, and growth view decrements available_reserve
        st, res_dup = self._call_manager({
            "action": "nick_fury_reserve_asset",
            "day": DAY,
            "channel": "YouTube",
            "fingerprint": fp_yt,
            "confirm": True,
        })
        self.assertEqual(res_dup["statusCode"] if "statusCode" in res_dup else st, 409)

        st, nf_post = self._call_manager({"action": "nick_fury_status"})
        self.assertEqual(st, 200)
        self.assertEqual(nf_post["plan"]["pepper_marketing"]["channels"]["YouTube"]["approved_buffer_days"], 0)
        self.assertEqual(nf_post["plan"]["pepper_marketing"]["channels"]["YouTube"]["policy"]["action"], "BUILD_BUFFER")

        st, gv_reserved = self._call_friday({"action": "r5_growth_view"})
        self.assertEqual(st, 200)
        self.assertEqual(gv_reserved["available_reserve"], {"YouTube": 0, "Instagram": 0, "LinkedIn": 1})
        self.assertEqual(gv_reserved["pepper_ledger"]["used_count"], 1)

        # ── 4. Daredevil preview confirms NATIVE_SEND_ENABLED remains false ──
        fake_ssm = Mock()
        fake_ssm.get_parameter.return_value = {"Parameter": {"Type": "SecureString", "Value": json.dumps({"email": "admin@launchlayer.in"})}}
        with (
            patch.dict(os.environ, {"NATIVE_CRM_OWNER": OWNER_KEY, "NATIVE_SEND_ENABLED": "false"}),
            patch.object(native_sales_tick.e, "now", return_value=NOW),
            patch("boto3.resource", return_value=FakeDynamoResource(self.tables)),
            patch("boto3.client", return_value=fake_ssm),
            patch.object(native_sales_tick.e.ReadMailbox, "identity", return_value={"emailAddress": "admin@launchlayer.in"}),
        ):
            dd = native_sales_tick.handler({"action": "native_sales_preview", "day": DAY}, None)
        self.assertEqual(dd["state"], "PREVIEW")
        self.assertFalse(dd["send_enabled"])
        self.assertEqual(dd["sent"], 0)
        self.assertEqual(dd["writes"], 0)


if __name__ == "__main__":
    unittest.main()
