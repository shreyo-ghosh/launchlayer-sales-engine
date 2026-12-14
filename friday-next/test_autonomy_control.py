"""Unit tests for FRIDAY autonomy control plane, kill switches, queues, and INR 300 spend meter."""
import json
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import chat

IST = chat.IST
NOW = datetime(2026, 12, 10, 11, 0, tzinfo=IST)
OWNER = "user#google_owner123"


class MemTable:
    def __init__(self, deny_nickfury=False):
        self.rows = {}
        self.deny_nickfury = deny_nickfury

    def get_item(self, Key, ConsistentRead=True):
        pk = Key["pk"]
        if self.deny_nickfury and pk.startswith("nickfury#"):
            from botocore.exceptions import ClientError
            raise ClientError({"Error": {"Code": "AccessDeniedException", "Message": "denied"}}, "GetItem")
        return {"Item": self.rows[pk]} if pk in self.rows else {}

    def put_item(self, Item, ConditionExpression=None, ExpressionAttributeValues=None, ExpressionAttributeNames=None):
        pk = Item["pk"]
        if self.deny_nickfury and pk.startswith("nickfury#"):
            from botocore.exceptions import ClientError
            raise ClientError({"Error": {"Code": "AccessDeniedException", "Message": "denied"}}, "PutItem")
        if ConditionExpression == "attribute_not_exists(pk)" and pk in self.rows:
            from botocore.exceptions import ClientError
            raise ClientError({"Error": {"Code": "ConditionalCheckFailedException", "Message": "exists"}}, "PutItem")
        if ConditionExpression and "rev = :rev" in ConditionExpression:
            cur = self.rows.get(pk, {}).get("rev")
            if cur != (ExpressionAttributeValues or {}).get(":rev"):
                from botocore.exceptions import ClientError
                raise ClientError({"Error": {"Code": "ConditionalCheckFailedException", "Message": "rev mismatch"}}, "PutItem")
        if ConditionExpression and "#s = :r" in ConditionExpression:
            cur = self.rows.get(pk, {}).get("status")
            if cur != (ExpressionAttributeValues or {}).get(":r"):
                from botocore.exceptions import ClientError
                raise ClientError({"Error": {"Code": "ConditionalCheckFailedException", "Message": "status mismatch"}}, "PutItem")
        self.rows[pk] = dict(Item)

    def update_item(self, Key, UpdateExpression=None, ConditionExpression=None, ExpressionAttributeValues=None, **kw):
        pk = Key["pk"]
        cur = self.rows.get(pk, {}).get("attempts", 0)
        self.rows[pk] = {"pk": pk, "attempts": cur + 1}


class AutonomyControlTests(unittest.TestCase):
    def test_defaults_are_off_and_budget_is_300(self):
        t = MemTable()
        res = chat.autonomy_operation(t, OWNER, {"action": "autonomy_status"}, NOW)
        self.assertEqual(res["statusCode"], 200)
        body = json.loads(res["body"])
        self.assertFalse(body["global_enabled"])
        self.assertFalse(body["kill_switch"])
        self.assertFalse(body["config"]["email"]["warm_enabled"])
        self.assertFalse(body["config"]["email"]["cold_batch_enabled"])
        self.assertFalse(body["config"]["social"]["auto_publish_enabled"])
        self.assertFalse(body["config"]["comments"]["auto_reply_enabled"])
        self.assertEqual(body["budget_target_inr"], 300)
        self.assertEqual(body["hard_stop_pct"], 90)
        self.assertEqual(body["hard_stop_inr"], 270)
        self.assertTrue(all(v is False for v in body["env_gates"].values()))

    def test_status_handles_access_denied_on_nickfury_keys(self):
        t = MemTable(deny_nickfury=True)
        res = chat.autonomy_operation(t, OWNER, {"action": "autonomy_status"}, NOW)
        self.assertEqual(res["statusCode"], 200)
        body = json.loads(res["body"])
        self.assertEqual(body["spend"]["budget_target_inr"], 300)
        self.assertEqual(body["pending_comment_escalations"], [])

    def test_config_preview_commit_validation_and_cas(self):
        t = MemTable()
        prev = json.loads(chat.autonomy_operation(t, OWNER, {
            "action": "autonomy_config_preview",
            "patch": {"global_enabled": True, "email": {"warm_enabled": True, "daily_cap": 15}},
        }, NOW)["body"])
        self.assertEqual(prev["state"], "PREVIEW")
        # Tampered digest or missing confirm fails 409
        bad = chat.autonomy_operation(t, OWNER, {
            "action": "autonomy_config_commit",
            "patch": {"global_enabled": True, "email": {"warm_enabled": True, "daily_cap": 15}},
            "revision": prev["revision"],
            "digest": "0" * 64,
            "confirm": True,
        }, NOW)
        self.assertEqual(bad["statusCode"], 409)
        ok = json.loads(chat.autonomy_operation(t, OWNER, {
            "action": "autonomy_config_commit",
            "patch": {"global_enabled": True, "email": {"warm_enabled": True, "daily_cap": 15}},
            "revision": prev["revision"],
            "digest": prev["digest"],
            "confirm": True,
        }, NOW)["body"])
        self.assertEqual(ok["state"], "RECORDED")
        self.assertTrue(ok["config"]["global_enabled"])
        self.assertEqual(ok["config"]["email"]["daily_cap"], 15)
        # Daily cap > 20 and disabling synthetic disclosure are rejected
        with self.assertRaises(ValueError):
            chat.autonomy_operation(t, OWNER, {"action": "autonomy_config_preview", "patch": {"email": {"daily_cap": 21}}}, NOW)
        with self.assertRaises(ValueError):
            chat.autonomy_operation(t, OWNER, {"action": "autonomy_config_preview", "patch": {"social": {"require_synthetic_disclosure": False}}}, NOW)
        with self.assertRaises(ValueError):
            chat.autonomy_operation(t, OWNER, {"action": "autonomy_config_preview", "patch": {"comments": {"dm_keywords": {"TEST": {"label": "Bad", "url": "https://evil.example/"}}}}}, NOW)

    def test_kill_switch_global_and_per_channel(self):
        t = MemTable()
        r1 = json.loads(chat.autonomy_operation(t, OWNER, {
            "action": "autonomy_kill_switch", "scope": "GLOBAL", "engaged": True, "reason": "Manual pause", "confirm": True
        }, NOW)["body"])
        self.assertTrue(r1["kill_switch"])
        self.assertTrue(json.loads(t.rows["nickfury#autonomy#config-v1"]["data"])["kill_switch"])
        r2 = json.loads(chat.autonomy_operation(t, OWNER, {
            "action": "autonomy_kill_switch", "scope": "Instagram", "engaged": True, "confirm": True
        }, NOW)["body"])
        self.assertTrue(r2["config"]["social"]["channels"]["Instagram"]["paused"])
        self.assertFalse(r2["config"]["social"]["channels"]["LinkedIn"]["paused"])
        log = json.loads(chat.autonomy_operation(t, OWNER, {"action": "autonomy_action_log"}, NOW)["body"])
        self.assertEqual(log["count"], 2)

    def test_cold_batch_approve_and_reject(self):
        t = MemTable()
        item1 = {"id": "a" * 64, "payload": {"recipient": "a@example.com"}, "status": "PENDING_APPROVAL"}
        item2 = {"id": "b" * 64, "payload": {"recipient": "b@example.com"}, "status": "PENDING_APPROVAL"}
        batch = {"batch_id": "batch-2026-12-10-001", "day": "2026-12-10", "status": "PENDING_APPROVAL",
                 "batch_digest": "c" * 64, "item_count": 2, "items": [item1, item2]}
        chat.autonomy_batch_save(t, OWNER, {"schema": 1, "batches": [batch]}, 0, NOW)
        res = json.loads(chat.autonomy_operation(t, OWNER, {
            "action": "autonomy_batch_approve",
            "batch_id": "batch-2026-12-10-001",
            "batch_digest": "c" * 64,
            "revision": 1,
            "excluded_ids": ["b" * 64],
            "confirm": True,
        }, NOW)["body"])
        self.assertEqual(res["state"], "BATCH_APPROVED")
        self.assertEqual(res["approved_count"], 1)
        self.assertEqual(res["sent"], 0)
        q, _ = chat.autonomy_batch_load(t, OWNER)
        self.assertEqual(q["batches"][0]["items"][0]["status"], "BATCH_APPROVED")
        self.assertEqual(q["batches"][0]["items"][1]["status"], "EXCLUDED")

        # Reject path on a second batch
        batch2 = {"batch_id": "batch-2026-12-10-002", "day": "2026-12-10", "status": "PENDING_APPROVAL",
                  "batch_digest": "d" * 64, "item_count": 1, "items": [dict(item1, status="PENDING_APPROVAL")]}
        chat.autonomy_batch_save(t, OWNER, {"schema": 1, "batches": [batch2]}, 2, NOW)
        rej = json.loads(chat.autonomy_operation(t, OWNER, {
            "action": "autonomy_batch_reject",
            "batch_id": "batch-2026-12-10-002",
            "batch_digest": "d" * 64,
            "revision": 3,
            "reason": "Hold cold outreach today",
            "confirm": True,
        }, NOW)["body"])
        self.assertEqual(rej["state"], "REJECTED")

    def test_comment_escalation_decide(self):
        t = MemTable()
        t.rows["nickfury#autonomy#comment-escalations-v1"] = {
            "pk": "nickfury#autonomy#comment-escalations-v1",
            "rev": 1,
            "data": json.dumps({"schema": 1, "items": [{"id": "e" * 64, "channel": "YouTube", "comment_id": "c1",
                                                       "excerpt": "How much does an audit cost?", "escalation_reason": "pricing", "status": "ESCALATED"}]}),
        }
        res = json.loads(chat.autonomy_operation(t, OWNER, {
            "action": "autonomy_comment_decide",
            "id": "e" * 64,
            "decision": "APPROVE_REPLY",
            "reply_text": "Happy to scope this privately — please email admin@launchlayer.in.",
            "revision": 1,
            "confirm": True,
        }, NOW)["body"])
        self.assertEqual(res["state"], "APPROVED_FOR_REPLY")

    def test_paid_chat_requires_readable_owner_meter(self):
        t = MemTable(deny_nickfury=True)
        self.assertTrue(chat.autonomy_spend_allows_paid_ai(t, OWNER, NOW)[0])
        for raw in ("{", "{}", '{"schema":1,"month":"2026-12","millipaise":-1}',
                    '{"schema":true,"month":"2026-12","millipaise":0}'):
            t.rows[OWNER+"#autonomy-spend-v1#2026-12"] = {"data":raw}
            self.assertFalse(chat.autonomy_spend_allows_paid_ai(t, OWNER, NOW)[0])
        with patch.object(t, "get_item", side_effect=RuntimeError):
            self.assertFalse(chat.autonomy_spend_allows_paid_ai(t, OWNER, NOW)[0])

    def test_idempotency_and_90pct_budget_hard_stop(self):
        t = MemTable()
        k = "1" * 64
        self.assertTrue(chat.autonomy_claim_idempotency(t, OWNER, k, NOW, {"lane": "test"}))
        self.assertFalse(chat.autonomy_claim_idempotency(t, OWNER, k, NOW, {"lane": "test"}))
        chat.autonomy_complete_idempotency(t, OWNER, k, "UNCERTAIN", NOW, "timeout")
        self.assertEqual(t.rows[OWNER + "#autonomy-idemp-v1#" + k]["status"], "UNCERTAIN")

        # Seed projected spend >= INR 270 (90% of INR 300) -> day 10 of 31: actual INR 150 projects to INR 465
        month = NOW.strftime("%Y-%m")
        t.rows[OWNER + "#autonomy-spend-v1#" + month] = {
            "pk": OWNER + "#autonomy-spend-v1#" + month,
            "rev": 1,
            "data": json.dumps({"schema": 1, "month": month, "lambda_invocations": 100, "ddb_reads": 500,
                                "ddb_writes": 300, "bedrock_calls": 200, "bedrock_input_tokens": 100000,
                                "bedrock_output_tokens": 30000, "gemini_free_calls": 50, "ce_calls": 0,
                                "millipaise": 15_000_000}),
        }
        allowed, summary = chat.autonomy_spend_allows_paid_ai(t, OWNER, NOW)
        self.assertFalse(allowed)
        self.assertTrue(summary["hard_stop_active"])
        self.assertGreaterEqual(summary["projected_inr"], 270.0)

        # The guard cannot be bypassed by a stale environment override.
        claims = {"token_use": "id", "email": "admin@launchlayer.in", "email_verified": "true",
                  "aud": "c", "iss": "i", "cognito:username": "google_owner123", "sub": "google_owner123"}
        event = {"requestContext": {"http": {"method": "POST"}, "authorizer": {"jwt": {"claims": claims}}},
                 "body": json.dumps({"action": "ask", "message": "Hello", "revision": 0})}
        cur_month = datetime.now(IST).strftime("%Y-%m")
        t.rows[OWNER + "#autonomy-spend-v1#" + cur_month] = {
            "pk": OWNER + "#autonomy-spend-v1#" + cur_month, "rev": 1,
            "data": json.dumps({"schema": 1, "month": cur_month, "millipaise": 27_000_000}),
        }
        import boto3
        with patch.dict(os.environ, {"CHAT_TABLE": "tbl", "OPERATIONS_TABLE": "ops", "CLIENT_ID": "c", "ISSUER": "i", "MODEL_ID": "m",
                                     "AUTONOMY_BUDGET_GUARD_ENABLED": "false"}), \
             patch.object(boto3, "resource") as res_mock, \
             patch.object(boto3, "client") as cli_mock:
            res_mock.return_value.Table.return_value = t
            resp = chat.handler(event, None)
            self.assertEqual(resp["statusCode"], 429)
            cli_mock.return_value.converse.assert_not_called()

    def test_weekly_report_deterministic(self):
        t = MemTable()
        chat.autonomy_log_append(t, OWNER, NOW, idempotency_key="2" * 64, lane="email", channel="Gmail",
                                 action="warm_sent", target_hash="3" * 64, status="EXECUTED", cost_millipaise=36)
        rep = json.loads(chat.autonomy_operation(t, OWNER, {"action": "autonomy_weekly_report", "refresh": True}, NOW)["body"])
        self.assertEqual(rep["total_logged_actions"], 1)
        self.assertEqual(rep["actions_by_lane"]["email"], 1)
        self.assertEqual(rep["spend"]["budget_target_inr"], 300)


if __name__ == "__main__":
    unittest.main()
