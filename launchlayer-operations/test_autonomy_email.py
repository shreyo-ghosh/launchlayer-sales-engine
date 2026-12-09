"""Unit tests for autonomous email lanes, cold batch approval, bookings, suppression, caps, and uncertain outcomes."""
import json
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parent.parent
for folder in ("launchlayer-operations", "friday-next"):
    if str(ROOT / folder) not in sys.path:
        sys.path.append(str(ROOT / folder))

import chat
import daredevil as d
import gmail_eligibility as e
import gmail_outbound as o
import native_crm as n
import native_sales_tick as tick_mod

IST = o.IST
NOW = datetime(2026, 12, 10, 12, 0, tzinfo=IST)
OWNER = "user#google_owner123"


class FakeTable:
    def __init__(self, name="launchlayer-friday-next"):
        self.name = name
        self.rows = {}
        self.meta = Mock()
        self.meta.client = Mock()

    def get_item(self, Key, ConsistentRead=True):
        pk = Key["pk"]
        return {"Item": dict(self.rows[pk])} if pk in self.rows else {}

    def put_item(self, Item, ConditionExpression=None, ExpressionAttributeValues=None, ExpressionAttributeNames=None):
        pk = Item["pk"]
        from botocore.exceptions import ClientError
        if ConditionExpression == "attribute_not_exists(pk)" and pk in self.rows:
            raise ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "PutItem")
        if ConditionExpression and "rev = :rev" in ConditionExpression:
            if self.rows.get(pk, {}).get("rev") != (ExpressionAttributeValues or {}).get(":rev"):
                raise ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "PutItem")
        if ConditionExpression and "rev=:rev" in ConditionExpression:
            if self.rows.get(pk, {}).get("rev") != (ExpressionAttributeValues or {}).get(":rev"):
                raise ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "PutItem")
        if ConditionExpression and "#s = :r" in ConditionExpression:
            if self.rows.get(pk, {}).get("status") != (ExpressionAttributeValues or {}).get(":r"):
                raise ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "PutItem")
        self.rows[pk] = dict(Item)

    def update_item(self, Key, UpdateExpression=None, ConditionExpression=None, ExpressionAttributeValues=None, **kw):
        pk = Key["pk"]
        from botocore.exceptions import ClientError
        cur = self.rows.get(pk, {}).get("attempts", 0)
        limit = (ExpressionAttributeValues or {}).get(":limit", 5)
        if cur >= limit:
            raise ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "UpdateItem")
        self.rows[pk] = {"pk": pk, "attempts": cur + 1}


class FakeTransport:
    def __init__(self, fail_exc=None):
        self.sent = []
        self.fail_exc = fail_exc

    def identity(self):
        return o.MAILBOX

    def send(self, raw, thread_id=None):
        if self.fail_exc is not None:
            raise self.fail_exc
        self.sent.append({"raw": raw, "thread_id": thread_id})
        return {"id": f"msg{len(self.sent)}", "threadId": thread_id or f"thr{len(self.sent)}"}


def enable_config(table, *, warm=True, cold=True, booking=True, kill=False, daily_cap=20, warmup_enabled=False):
    cfg = chat.autonomy_default_config()
    cfg["global_enabled"] = True
    cfg["kill_switch"] = kill
    cfg["email"]["warm_enabled"] = warm
    cfg["email"]["cold_batch_enabled"] = cold
    cfg["email"]["booking_confirmations_enabled"] = booking
    cfg["email"]["daily_cap"] = daily_cap
    cfg["email"]["warmup_enabled"] = warmup_enabled
    chat.autonomy_save_config(table, OWNER, cfg, 0, NOW)


def seed_crm(table, *, with_inbound=True, permission="UNKNOWN", suppressed=False):
    crm = n.CRM(table, OWNER, lambda: NOW)
    email = "cto@acme.example"
    cid = n.ident("contact", email)
    comp = n.ident("company", "acme.example")
    acts = {}
    if with_inbound:
        acts[n.ident("gmail", "in1")] = {
            "contact_id": cid, "provider_id": "in1", "thread_id": "thr99",
            "direction": "INBOUND", "at": (NOW - timedelta(hours=2)).isoformat(), "subject": "AWS Cost Review",
        }
    data = {
        "schema": 1,
        "companies": {comp: {"domain": "acme.example", "name": "Acme Cloud", "source_id": "1", "source": "OWNER_REVIEWED"}},
        "contacts": {cid: {"email": email, "company_id": comp, "name": "Alex", "title": "CTO",
                           "source_id": "2", "source": "OWNER_REVIEWED",
                           "permission": "SUPPRESSED" if suppressed else permission,
                           "verified_at": NOW.isoformat(), "evidence_sha256": "a" * 64}},
        "deals": {},
        "activities": acts,
    }
    crm.save(data, 0)
    return crm, email, cid


class AutonomyEmailTests(unittest.TestCase):
    def test_default_off_never_sends_or_reads_secrets(self):
        table, ledger, ssm = FakeTable(), FakeTable("launchlayer-sales-dev-ledger"), Mock()
        crm, _, _ = seed_crm(table)
        enable_config(table)
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(d.execute_warm_lanes(ledger, table, ssm, OWNER, crm, clock=lambda: NOW)["state"], "DISABLED")
            self.assertEqual(d.execute_approved_cold_batch(ledger, table, ssm, OWNER, crm, clock=lambda: NOW)["state"], "DISABLED")
            self.assertEqual(d.process_booking_confirmations(ledger, table, ssm, OWNER, crm, clock=lambda: NOW)["state"], "DISABLED")
        ssm.get_parameter.assert_not_called()

    def test_kill_switch_stops_all_lanes(self):
        table, ledger, ssm = FakeTable(), FakeTable("launchlayer-sales-dev-ledger"), Mock()
        crm, _, _ = seed_crm(table)
        enable_config(table, kill=True)
        with patch.dict(os.environ, {"AUTONOMY_ENABLED": "true", "NATIVE_SEND_ENABLED": "true",
                                     "AUTO_EMAIL_WARM_ENABLED": "true", "AUTO_EMAIL_COLD_BATCH_ENABLED": "true",
                                     "AUTO_BOOKING_ENABLED": "true"}):
            self.assertEqual(d.execute_warm_lanes(ledger, table, ssm, OWNER, crm, clock=lambda: NOW)["state"], "DISABLED")
            self.assertEqual(d.execute_approved_cold_batch(ledger, table, ssm, OWNER, crm, clock=lambda: NOW)["state"], "DISABLED")
            self.assertEqual(d.process_booking_confirmations(ledger, table, ssm, OWNER, crm, clock=lambda: NOW)["state"], "DISABLED")
        ssm.get_parameter.assert_not_called()

    def test_warm_engaged_thread_auto_send_and_idempotency(self):
        table, ledger, ssm = FakeTable(), FakeTable("launchlayer-sales-dev-ledger"), Mock()
        crm, _, _ = seed_crm(table, with_inbound=True)
        enable_config(table)
        tr = FakeTransport()
        with patch.dict(os.environ, {"AUTONOMY_ENABLED": "true", "NATIVE_SEND_ENABLED": "true", "AUTO_EMAIL_WARM_ENABLED": "true"}):
            r1 = d.execute_warm_lanes(ledger, table, ssm, OWNER, crm, clock=lambda: NOW, transport=tr)
            self.assertEqual(r1["sent"], 1)
            self.assertEqual(tr.sent[0]["thread_id"], "thr99")
            # Re-running with same inbound activity is idempotent (0 new sends)
            r2 = d.execute_warm_lanes(ledger, table, ssm, OWNER, crm, clock=lambda: NOW, transport=tr)
            self.assertEqual(r2["sent"], 0)
            self.assertEqual(len(tr.sent), 1)

    def test_explicit_permission_contact_auto_sends_once(self):
        table, ledger, ssm = FakeTable(), FakeTable("launchlayer-sales-dev-ledger"), Mock()
        crm, email, cid = seed_crm(table, with_inbound=False, permission="EXPLICIT_EMAIL_PERMISSION")
        ledger.rows[e.CONSENT + e.hash_text(email)] = {
            "pk": e.CONSENT + e.hash_text(email), "state": "EXPLICIT_EMAIL_PERMISSION",
            "verified_by": o.MAILBOX, "email": email, "contact_id": cid, "subscription_id": n.SUB,
            "verified_at": NOW.isoformat(), "evidence_sha256": "a" * 64,
        }
        enable_config(table)
        tr = FakeTransport()
        with patch.dict(os.environ, {"AUTONOMY_ENABLED": "true", "NATIVE_SEND_ENABLED": "true", "AUTO_EMAIL_WARM_ENABLED": "true"}):
            r1 = d.execute_warm_lanes(ledger, table, ssm, OWNER, crm, clock=lambda: NOW, transport=tr)
            self.assertEqual(r1["sent"], 1)
            r2 = d.execute_warm_lanes(ledger, table, ssm, OWNER, crm, clock=lambda: NOW, transport=tr)
            self.assertEqual(r2["sent"], 0)

    def test_suppression_and_inbound_optout_block_sends(self):
        table, ledger, ssm = FakeTable(), FakeTable("launchlayer-sales-dev-ledger"), Mock()
        crm, email, cid = seed_crm(table, with_inbound=True)
        # Inbound mail containing "Unsubscribe" auto-suppresses in CRM sync_mail
        mailbox = Mock()
        mailbox.request.side_effect = [
            {"messages": [{"id": "in2"}], "resultSizeEstimate": 1},
            {"id": "in2", "threadId": "thr99", "labelIds": ["INBOX"],
             "internalDate": str(int(NOW.timestamp() * 1000)),
             "payload": {"headers": [{"name": "From", "value": email}, {"name": "To", "value": o.MAILBOX},
                                     {"name": "Subject", "value": "Please unsubscribe me"}]}},
        ]
        sync_res = crm.sync_mail(mailbox, confirm=True)
        self.assertEqual(sync_res.get("auto_suppressed"), 1)
        crm.suppress_contact(email, "INBOUND_UNSUBSCRIBE", ledger=ledger)
        enable_config(table)
        tr = FakeTransport()
        with patch.dict(os.environ, {"AUTONOMY_ENABLED": "true", "NATIVE_SEND_ENABLED": "true", "AUTO_EMAIL_WARM_ENABLED": "true"}):
            r = d.execute_warm_lanes(ledger, table, ssm, OWNER, crm, clock=lambda: NOW, transport=tr)
            self.assertEqual(r["sent"], 0)
            self.assertEqual(len(tr.sent), 0)

    def test_cold_batch_requires_owner_approval_and_honors_exclusions(self):
        table, ledger, ssm = FakeTable(), FakeTable("launchlayer-sales-dev-ledger"), Mock()
        crm, _, _ = seed_crm(table, with_inbound=False)
        enable_config(table)
        staged = d.stage_cold_batch(table, ledger, crm, OWNER, [
            {"recipient": "p1@alpha.example", "subject": "AWS review", "body": "Short note about FinOps."},
            {"recipient": "p2@beta.example", "subject": "AWS review", "body": "Short note about Terraform."},
        ], clock=lambda: NOW)
        self.assertEqual(staged["state"], "PENDING_APPROVAL")
        self.assertEqual(staged["staged"], 2)
        tr = FakeTransport()
        with patch.dict(os.environ, {"AUTONOMY_ENABLED": "true", "NATIVE_SEND_ENABLED": "true", "AUTO_EMAIL_COLD_BATCH_ENABLED": "true"}):
            # Never sends while PENDING_APPROVAL
            self.assertEqual(d.execute_approved_cold_batch(ledger, table, ssm, OWNER, crm, clock=lambda: NOW, transport=tr)["sent"], 0)
            # Owner approves batch in one tap, excluding p2
            q, rev = chat.autonomy_batch_load(table, OWNER)
            ex_id = q["batches"][0]["items"][1]["id"]
            chat.autonomy_operation(table, OWNER, {
                "action": "autonomy_batch_approve",
                "batch_id": staged["batch_id"],
                "batch_digest": staged["batch_digest"],
                "revision": rev,
                "excluded_ids": [ex_id],
                "confirm": True,
            }, NOW)
            res = d.execute_approved_cold_batch(ledger, table, ssm, OWNER, crm, clock=lambda: NOW, transport=tr)
            self.assertEqual(res["sent"], 1)
            self.assertEqual(len(tr.sent), 1)
            # Second run never resends
            self.assertEqual(d.execute_approved_cold_batch(ledger, table, ssm, OWNER, crm, clock=lambda: NOW, transport=tr)["sent"], 0)

    def test_warmup_ramp_daily_cap_and_quota_error_uncertain_no_resend(self):
        self.assertEqual(o.warmup_daily_cap({"daily_cap": 20, "warmup_enabled": True, "warmup_start_day": "2026-12-10"}, NOW), 5)
        self.assertEqual(o.warmup_daily_cap({"daily_cap": 20, "warmup_enabled": True, "warmup_start_day": "2026-12-01"}, NOW), 10)
        self.assertEqual(o.warmup_daily_cap({"daily_cap": 20, "warmup_enabled": True, "warmup_start_day": "2026-11-20"}, NOW), 20)

        table, ledger, ssm = FakeTable(), FakeTable("launchlayer-sales-dev-ledger"), Mock()
        crm, _, _ = seed_crm(table, with_inbound=True)
        enable_config(table, daily_cap=1, warmup_enabled=False)
        tr = FakeTransport(fail_exc=RuntimeError("HTTP 429 userRateLimitExceeded"))
        with patch.dict(os.environ, {"AUTONOMY_ENABLED": "true", "NATIVE_SEND_ENABLED": "true", "AUTO_EMAIL_WARM_ENABLED": "true"}):
            r1 = d.execute_warm_lanes(ledger, table, ssm, OWNER, crm, clock=lambda: NOW, transport=tr)
            self.assertEqual(r1["uncertain"], 1)
            self.assertEqual(r1["sent"], 0)
            # Retrying later NEVER resends an uncertain outcome
            tr.fail_exc = None
            r2 = d.execute_warm_lanes(ledger, table, ssm, OWNER, crm, clock=lambda: NOW, transport=tr)
            self.assertEqual(r2["sent"], 0)
            self.assertEqual(len(tr.sent), 0)

    def test_booking_confirmations_and_lead_enrichment(self):
        table, ledger, ssm = FakeTable(), FakeTable("launchlayer-sales-dev-ledger"), Mock()
        crm, _, _ = seed_crm(table, with_inbound=False)
        enable_config(table)
        ssm.get_parameter.return_value = {"Parameter": {"Type": "SecureString", "Value": json.dumps({"access_token": "cal_tok"})}}
        start_time = (NOW + timedelta(hours=10)).isoformat()

        def cal_req(url, headers=None, data=None):
            if url.endswith("users/me"):
                return {"resource": {"uri": "https://api.calendly.com/users/u1"}}
            if "scheduled_events?" in url:
                return {"collection": [{"uri": "https://api.calendly.com/scheduled_events/ev1", "start_time": start_time}]}
            if "invitees?" in url:
                return {"collection": [{"uri": "https://api.calendly.com/invitees/inv1", "status": "active",
                                        "email": "guest@client.example", "name": "Sam",
                                        "created_at": (NOW - timedelta(minutes=30)).isoformat()}]}
            raise AssertionError(url)

        tr = FakeTransport()
        with patch.dict(os.environ, {"AUTONOMY_ENABLED": "true", "NATIVE_SEND_ENABLED": "true", "AUTO_BOOKING_ENABLED": "true"}):
            r1 = d.process_booking_confirmations(ledger, table, ssm, OWNER, crm, clock=lambda: NOW, transport=tr, request=cal_req)
            self.assertEqual(r1["sent"], 1)
            r2 = d.process_booking_confirmations(ledger, table, ssm, OWNER, crm, clock=lambda: NOW, transport=tr, request=cal_req)
            self.assertEqual(r2["sent"], 0)

        enr = crm.enrich_companies([
            {"domain": "acme.example", "name": "Duplicate"},
            {"domain": "newco.example", "name": "NewCo Systems", "source_id": "lead1"},
        ], confirm=True)
        self.assertEqual(enr["added"], 1)
        self.assertEqual(enr["skipped_duplicate"], 1)
        self.assertFalse(enr["permission_inferred"])


if __name__ == "__main__":
    unittest.main()
