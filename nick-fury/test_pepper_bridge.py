"""Tests for Pepper approved-asset ledger bridge, Hawkeye reservations, and Vision NativeCRM."""
import copy
import json
import os
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

from botocore.exceptions import ClientError

import hawkeye
import manager
import pepper
import vision


class StrictFakeTable:
    def __init__(self):
        self.rows = {}

    def get_item(self, Key, ConsistentRead=True):
        pk = Key["pk"]
        return {"Item": copy.deepcopy(self.rows[pk])} if pk in self.rows else {}

    def put_item(self, Item, ConditionExpression=None, ExpressionAttributeNames=None, ExpressionAttributeValues=None):
        pk = Item["pk"]
        cur = self.rows.get(pk)
        vals = ExpressionAttributeValues or {}
        if ConditionExpression:
            cond = ConditionExpression.strip()
            ok = True
            if cond == "attribute_not_exists(pk)":
                ok = cur is None
            elif cond == "attribute_not_exists(rev)":
                ok = cur is not None and "rev" not in cur
            elif cond == "attribute_not_exists(pk) OR rev = :rev":
                ok = cur is None or cur.get("rev") == vals.get(":rev")
            elif cond in ("rev = :r", "rev=:r"):
                ok = cur is not None and cur.get("rev") == vals.get(":r")
            elif cond in ("rev = :rev", "rev=:rev"):
                ok = cur is not None and cur.get("rev") == vals.get(":rev")
            elif cond in ("#s = :s", "#s=:s"):
                ok = cur is not None and cur.get("status") == vals.get(":s")
            else:
                raise AssertionError(f"Unsupported ConditionExpression: {ConditionExpression}")
            if not ok:
                raise ClientError({"Error": {"Code": "ConditionalCheckFailedException", "Message": "CAS failed"}}, "PutItem")
        self.rows[pk] = copy.deepcopy(Item)
        return {"ResponseMetadata": {"HTTPStatusCode": 200}}


class StubLambdaClient:
    def __init__(self, table, now):
        self.table = table
        self.now = now
        self.calls = []

    def invoke(self, FunctionName, InvocationType, Payload):
        payload = json.loads(Payload.decode())
        self.calls.append((FunctionName, InvocationType, payload))
        if FunctionName == "hawkeye-fn":
            action = payload["action"]
            if action == "hawkeye_sync_approved_assets":
                res = hawkeye.sync_approved_assets(self.table, payload["day"], self.now, payload["assets"], payload["assets_sha256"])
            elif action == "hawkeye_record_budget":
                res = hawkeye.record_budget(self.table, payload["day"], self.now, payload["budget_ok"], payload["source"], payload["spend_note"], payload["observed_at"])
            elif action == "hawkeye_reserve_asset":
                res = hawkeye.reserve_asset(self.table, payload["day"], self.now, payload["channel"], payload["fingerprint"])
            else:
                res = {"status": "REJECTED"}
            raw = json.dumps(res).encode()
            return {"StatusCode": 200, "Payload": __import__("io").BytesIO(raw)}
        raise AssertionError(f"Unexpected function invoke: {FunctionName}")


def owner_http_event(body):
    return {
        "requestContext": {
            "http": {"method": "POST"},
            "authorizer": {
                "jwt": {
                    "claims": {
                        "token_use": "id",
                        "email": "admin@launchlayer.in",
                        "email_verified": "true",
                        "aud": "client-1",
                        "iss": "https://issuer.example",
                        "cognito:username": "google_owner123",
                        "sub": "owner-sub-1",
                    }
                }
            },
        },
        "body": json.dumps(body),
    }


def make_preflight_api(now):
    def api(path, payload=None, idempotency=None):
        if payload is not None:
            raise AssertionError(f"Unexpected write path: {path}")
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
                        "monthlyPosts": {"scope": "account", "remaining": 5},
                        "scheduledPosts": {"remaining": 5, "used": 0},
                    },
                    "features": {"publishing": True},
                },
            }
        if path == hawkeye.QUEUE_PATH:
            return {"success": True, "posts": [], "pagination": {"page": 1, "hasNextPage": False, "totalItems": 0}}
        raise AssertionError(f"Unexpected path: {path}")
    return api


class PepperBridgeTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 9, 12, 0, tzinfo=manager.IST)
        self.day = self.now.date().isoformat()
        self.table = StrictFakeTable()
        self.legacy = StrictFakeTable()
        self.legacy.rows["friday#manager"] = {
            "data": json.dumps({
                "posts": [{
                    "campaign": "ll-li-2026-12-08",
                    "channel": "LinkedIn",
                    "state": "published",
                    "at": (self.now - timedelta(days=1)).isoformat(),
                    "posted_id": "urn:li:share:123456",
                }]
            })
        }
        self.fp_yt = "1" * 64
        self.fp_li = "2" * 64
        from test_hawkeye_native_campaign import sign_reserve
        self.assets = sign_reserve([
            {
                "fingerprint": self.fp_yt,
                "channel": "YouTube",
                "kind": "video",
                "rights_clear": True,
                "technical_review": self.fp_yt,
                "owner_approval": self.fp_yt,
                "thor_final_review": self.fp_yt,
                "thor_score": 97,
                "thor_opening_review": {
                    "fingerprint": self.fp_yt,
                    "reviewer": "THOR",
                    "stage": "FINAL_MEDIA",
                    "critical_defects": False,
                    "scores": {"specificity": 4, "curiosity": 4, "visible_proof": 4, "truthfulness": 3, "audience_fit": 4},
                },
            },
            {
                "fingerprint": self.fp_li,
                "channel": "LinkedIn",
                "kind": "text",
                "rights_clear": True,
                "technical_review": self.fp_li,
                "owner_approval": self.fp_li,
            },
        ],self.now)

    def test_sync_budget_preflight_pepper_propose_and_reserve_no_publish(self):
        plan = manager.make_plan(self.now, manager.load_snapshot(self.legacy))
        self.table.rows[manager.key_for(self.day)] = {"rev": 1, "data": json.dumps(plan)}
        hawkeye.preflight(self.table, self.day, self.now, make_preflight_api(self.now), legacy_disabled=True)

        client = StubLambdaClient(self.table, self.now)
        with patch.dict(os.environ, {"HAWKEYE_FUNCTION": "hawkeye-fn", "HAWKEYE_INTAKE_FUNCTION":"hawkeye-fn"}):
            sync_res = manager.sync_approved_assets_action(client, {"action": "nick_fury_sync_approved_assets", "assets": self.assets, "confirm": True}, self.now)
            self.assertEqual(sync_res["statusCode"], 200)
            self.assertFalse(json.loads(sync_res["body"])["publication_authorized"])

            bud_res = manager.record_budget_action(
                client,
                {
                    "action": "nick_fury_record_budget_check",
                    "budget_ok": True,
                    "source": "AWS Cost Explorer",
                    "spend_note": "MTD INR 45 under INR 300 target",
                    "observed_at": self.now.isoformat(),
                    "confirm": True,
                },
                self.now,
            )
            self.assertEqual(bud_res["statusCode"], 200)

            rep = manager.pepper_runtime_report(self.table, plan, self.now)
            self.assertTrue(rep["inventory_complete"])
            self.assertTrue(rep["budget_verified"])
            self.assertFalse(rep["publication_authorized"])
            self.assertEqual(rep["channels"]["YouTube"]["approved_buffer_days"], 1)
            self.assertTrue(rep["channels"]["YouTube"]["final_media_verified"])
            self.assertEqual(rep["channels"]["LinkedIn"]["approved_buffer_days"], 1)
            self.assertEqual(rep["channels"]["YouTube"]["policy"], {"action": "PROPOSE_RESERVATION", "fingerprint": self.fp_yt, "kind": "video"})
            self.assertEqual(rep["channels"]["LinkedIn"]["policy"], {"action": "PROPOSE_RESERVATION", "fingerprint": self.fp_li, "kind": "text"})
            self.assertEqual(rep["channels"]["Instagram"]["policy"], {"action": "BUILD_BUFFER", "reason": "no approved unused asset"})

            r_res = manager.reserve_asset_action(
                self.table,
                client,
                {"action": "nick_fury_reserve_asset", "day": self.day, "channel": "YouTube", "fingerprint": self.fp_yt, "confirm": True},
                self.now,
            )
            self.assertEqual(r_res["statusCode"], 200)
            rb = json.loads(r_res["body"])
            self.assertEqual(rb["status"], "RESERVED")
            self.assertFalse(rb["publication_authorized"])
            self.assertFalse(rb["send_authorized"])

            # Policy immediately sees fingerprint consumed and refuses duplicate reservation.
            rep_after = manager.pepper_runtime_report(self.table, plan, self.now)
            self.assertEqual(rep_after["channels"]["YouTube"]["approved_buffer_days"], 0)
            self.assertEqual(rep_after["channels"]["YouTube"]["policy"], {"action": "BUILD_BUFFER", "reason": "no approved unused asset"})
            dup = manager.reserve_asset_action(
                self.table,
                client,
                {"action": "nick_fury_reserve_asset", "day": self.day, "channel": "YouTube", "fingerprint": self.fp_yt, "confirm": True},
                self.now,
            )
            self.assertEqual(dup["statusCode"], 409)

    def test_reserve_fails_closed_without_budget_or_invalid_video_thor(self):
        plan = manager.make_plan(self.now, manager.load_snapshot(self.legacy))
        hawkeye.preflight(self.table, self.day, self.now, make_preflight_api(self.now), legacy_disabled=True)
        client = StubLambdaClient(self.table, self.now)
        with patch.dict(os.environ, {"HAWKEYE_FUNCTION": "hawkeye-fn", "HAWKEYE_INTAKE_FUNCTION":"hawkeye-fn"}):
            manager.sync_approved_assets_action(client, {"action": "nick_fury_sync_approved_assets", "assets": self.assets, "confirm": True}, self.now)
            # Without budget_check recorded, reservation fails closed in both Pepper and Hawkeye
            blocked = manager.reserve_asset_action(
                self.table,
                client,
                {"action": "nick_fury_reserve_asset", "day": self.day, "channel": "YouTube", "fingerprint": self.fp_yt, "confirm": True},
                self.now,
            )
            self.assertEqual(blocked["statusCode"], 409)
            direct = hawkeye.reserve_asset(self.table, self.day, self.now, "YouTube", self.fp_yt)
            self.assertEqual(direct["status"], "BLOCKED")
            # Invalid THOR opening score (<18) rejected at sync validation
            bad_video = copy.deepcopy(self.assets[0])
            bad_video["thor_opening_review"]["scores"]["specificity"] = 1
            bad_sync = manager.sync_approved_assets_action(client, {"action": "nick_fury_sync_approved_assets", "assets": [bad_video], "confirm": True}, self.now)
            self.assertEqual(bad_sync["statusCode"], 400)

    def test_manager_evidence_valid_accepts_native_crm_and_exposes_offer_bookings(self):
        assign_at = self.now.replace(hour=17, minute=30)
        done_at = self.now.replace(hour=17, minute=31)
        plan = manager.advance(manager.make_plan(assign_at, manager.load_snapshot(self.legacy)), assign_at, lambda d, s: None)
        self.table.rows[manager.key_for(self.day)] = {"rev": 1, "data": json.dumps(plan)}
        self.table.rows["user#owner-sub-1#crm-v1"] = {
            "rev": 1,
            "data": json.dumps({
                "schema": 1,
                "companies": {"c1": {"domain": "acme.example", "name": "Acme"}},
                "contacts": {},
                "deals": {
                    "d1": {
                        "company_id": "c1",
                        "name": "FinOps Pilot",
                        "stage": "WON",
                        "currency": "INR",
                        "amount": "25000",
                        "closed_at": (done_at - timedelta(hours=1)).isoformat(),
                        "campaign": "ll-li-2026-12-08",
                    }
                },
                "activities": {},
            }),
        }
        ssm = unittest.mock.Mock()
        ssm.get_parameter.return_value = {"Parameter": {"Type": "SecureString", "Value": "cal-tok"}}

        def cal_read(_, path, _tok):
            if path == "users/me":
                return {"resource": {"scheduling_url": vision.CAL, "uri": "https://api.calendly.com/users/u1"}}
            if path.startswith("scheduled_events?"):
                return {"collection": [{"uri": "https://api.calendly.com/scheduled_events/ev1"}], "pagination": {}}
            return {
                "collection": [{
                    "uri": "https://api.calendly.com/invitees/inv1",
                    "created_at": (done_at - timedelta(minutes=30)).isoformat(),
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
            "NativeCRM": lambda n, posts: vision.native_crm(self.table, "user#owner-sub-1", n, posts),
        }
        vres = vision.run(self.table, self.legacy, self.day, done_at, collectors, clock=lambda: done_at)
        self.assertEqual(vres["status"], "COMPLETE")

        updated = manager.advance(plan, done_at, manager.revision_reader(plan, self.table))
        attr_task = next(t for t in updated["tasks"] if t["stage"] == "attribution")
        self.assertEqual(attr_task["status"], "COMPLETE")
        vs = manager.vision_summary(updated)
        self.assertEqual(vs["offer_bookings"], 1)
        self.assertEqual(vs["offer_booking_breakdown"], {"cloud_cost_assessment": 1})
        self.assertEqual(vs["matched_wins"], 1)
        self.assertEqual(vs["attributed_deal_value"], {"INR": "25000"})


if __name__ == "__main__":
    unittest.main()
