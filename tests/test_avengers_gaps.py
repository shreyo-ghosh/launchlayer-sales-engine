"""Regression tests for the 6 Avengers workflow gaps."""
import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parent.parent
for folder in ("nick-fury", "launchlayer-operations", "friday-next", "bootstrap"):
    if str(ROOT / folder) not in sys.path:
        sys.path.insert(0, str(ROOT / folder))

import vision
import native_crm
import chat
import avengers_cd


class AvengersGapRegressionTests(unittest.TestCase):
    def test_vision_attributes_r5_offer_without_double_counting_social(self):
        now = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)
        ssm = Mock()
        ssm.get_parameter.return_value = {"Parameter": {"Type": "SecureString", "Value": "tok"}}
        tracking = {
            "utm_source": "website",
            "utm_medium": "website",
            "utm_campaign": "r5_offer",
            "utm_content": "r5-cost-assessment",
        }
        created = (now - timedelta(hours=2)).isoformat()

        def read(_, path, _token):
            if path == "users/me":
                return {"resource": {"scheduling_url": vision.CAL, "uri": "https://api.calendly.com/users/u1"}}
            if path.startswith("scheduled_events?"):
                return {"collection": [{"uri": "https://api.calendly.com/scheduled_events/e1"}], "pagination": {}}
            return {"collection": [{"uri": "https://api.calendly.com/invitees/i1", "created_at": created, "tracking": tracking}], "pagination": {}}

        result = vision.calendar(ssm, now, [], read=read)
        self.assertEqual(result["state"], "OBSERVED")
        self.assertEqual(result["offer_bookings"], 1)
        self.assertEqual(result["matched_bookings"], 0)
        self.assertEqual(result["offer_matches"][0]["offer"], "cloud_cost_assessment")

    def test_native_crm_tolerates_small_timestamp_drift_and_blocks_prior_outbound(self):
        table = Mock()
        table.name = "launchlayer-friday-next"
        now = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)
        crm = native_crm.CRM(table, "user#owner", clock=lambda: now)
        cid = native_crm.ident("contact", "buyer@example.com")
        data = {
            "schema": 1,
            "companies": {},
            "contacts": {cid: {"email": "buyer@example.com", "permission": "EXPLICIT_EMAIL_PERMISSION"}},
            "deals": {},
            "activities": {},
        }
        base = {
            "email": "buyer@example.com",
            "provider_id": "msg123",
            "thread_id": "thr123",
            "direction": "OUTBOUND",
            "at": "2026-12-09T10:00:00+00:00",
            "subject": "Hello",
        }
        crm.add_activity(data, base)
        # 2-second drift on same provider_id should not raise activity conflict
        crm.add_activity(data, {**base, "at": "2026-12-09T10:00:02+00:00"})
        self.assertEqual(len(data["activities"]), 1)

        # no_prior_outbound should return False when an OUTBOUND activity exists
        table.get_item.return_value = {"Item": {"rev": 1, "data": json.dumps(data)}}
        self.assertFalse(crm.no_prior_outbound(cid))

    def test_friday_lead_promote_preview_and_commit_idempotent(self):
        now = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)
        store = {}
        lead_id = chat.crm_ident("r5-lead", "agency.example:https://agency.example/cloud")
        store["user#owner#business-leads-v1"] = {
            "rev": 1,
            "data": json.dumps({
                lead_id: {
                    "domain": "agency.example",
                    "source_url": "https://agency.example/cloud",
                    "observed_at": now.isoformat(),
                    "intent_kind": "EXPLICIT_REQUEST",
                    "score": 85,
                    "next_action": "VERIFY_PUBLIC_REQUEST",
                    "state": "REVIEW_REQUIRED",
                    "permission": "UNKNOWN",
                }
            }),
        }
        store["user#owner#crm-v1"] = {
            "rev": 1,
            "data": json.dumps({"schema": 1, "companies": {}, "contacts": {}, "deals": {}, "activities": {}}),
        }

        table = Mock()
        table.get_item.side_effect = lambda Key, ConsistentRead=True: {"Item": store.get(Key["pk"])} if Key["pk"] in store else {}

        def put_item(Item, **_kw):
            store[Item["pk"]] = Item

        table.put_item.side_effect = put_item

        prev = chat.r5_business_operation(table, "user#owner", {
            "action": "r5_lead_promote_preview",
            "lead_id": lead_id,
            "company_name": "Agency Example",
            "deal_name": "AWS Cost Assessment",
            "currency": "INR",
        }, now)
        self.assertEqual(prev["statusCode"], 200)
        pbody = json.loads(prev["body"])
        self.assertEqual(pbody["state"], "PREVIEW")
        self.assertFalse(pbody["permission_inferred"])

        comm = chat.r5_business_operation(table, "user#owner", {
            "action": "r5_lead_promote_commit",
            "lead_id": lead_id,
            "company_name": "Agency Example",
            "deal_name": "AWS Cost Assessment",
            "currency": "INR",
            "revision": pbody["revision"],
            "digest": pbody["digest"],
            "confirm": True,
        }, now)
        self.assertEqual(comm["statusCode"], 200)
        cbody = json.loads(comm["body"])
        self.assertEqual(cbody["state"], "PROMOTED")
        self.assertTrue(cbody["company_created"])
        self.assertTrue(cbody["deal_created"])

    def test_friday_receipt_partial_payments_and_cash_view(self):
        now = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)
        store = {
            "user#owner#crm-v1": {
                "rev": 1,
                "data": json.dumps({
                    "schema": 1,
                    "companies": {"c1": {"domain": "agency.example", "name": "Agency"}},
                    "contacts": {},
                    "deals": {"d1": {"company_id": "c1", "name": "Pilot", "stage": "WON", "amount": "9999", "currency": "INR"}},
                    "activities": {},
                }),
            }
        }
        table = Mock()
        table.get_item.side_effect = lambda Key, ConsistentRead=True: {"Item": store.get(Key["pk"])} if Key["pk"] in store else {}
        table.put_item.side_effect = lambda Item, **_kw: store.__setitem__(Item["pk"], Item)

        for rid, amt in (("rcpt-1", "5000"), ("rcpt-2", "4999")):
            ev = "a" * 64
            prev = chat.r5_business_operation(table, "user#owner", {
                "action": "r5_receipt_preview",
                "receipt_id": rid,
                "deal_id": "d1",
                "amount": amt,
                "currency": "INR",
                "received_at": "2026-12-09T10:00:00+00:00",
                "evidence_sha256": ev,
            }, now)
            pbody = json.loads(prev["body"])
            self.assertEqual(prev["statusCode"], 200)
            comm = chat.r5_business_operation(table, "user#owner", {
                "action": "r5_receipt_commit",
                "receipt_id": rid,
                "deal_id": "d1",
                "amount": amt,
                "currency": "INR",
                "received_at": "2026-12-09T10:00:00+00:00",
                "evidence_sha256": ev,
                "revision": pbody["revision"],
                "digest": pbody["digest"],
                "confirm": True,
            }, now)
            self.assertEqual(comm["statusCode"], 200)

        view = chat.r5_business_operation(table, "user#owner", {"action": "r5_business_view"}, now)
        vbody = json.loads(view["body"])
        self.assertEqual(vbody["cash_received"], {"INR": "9999"})

    def test_growth_monetization_10x_pack_and_asset_ledger(self):
        now = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)
        store = {}
        table = Mock()
        table.get_item.side_effect = lambda Key, ConsistentRead=True: {"Item": store.get(Key["pk"])} if Key["pk"] in store else {}
        table.put_item.side_effect = lambda Item, **_kw: store.__setitem__(Item["pk"], Item)

        # 1. Record YouTube snapshot and verify YPP progress + recommended path
        sp = chat.r5_business_operation(table, "user#owner", {
            "action": "r5_growth_snapshot_preview",
            "channel": "YouTube",
            "observed_at": "2026-12-09T10:00:00+00:00",
            "subscribers_or_followers": 600,
            "uploads_90d": 12,
            "watch_hours_365d": 2000,
            "shorts_views_90d": 50000,
            "stayed_to_watch_pct": 54.5,
            "avg_viewed_pct": 88.0,
            "monetized_streams": ["service_pilot", "affiliate"],
        }, now)
        self.assertEqual(sp["statusCode"], 200)
        spb = json.loads(sp["body"])
        sc = chat.r5_business_operation(table, "user#owner", {
            "action": "r5_growth_snapshot_commit",
            "channel": "YouTube",
            "observed_at": "2026-12-09T10:00:00+00:00",
            "subscribers_or_followers": 600,
            "uploads_90d": 12,
            "watch_hours_365d": 2000,
            "shorts_views_90d": 50000,
            "stayed_to_watch_pct": 54.5,
            "avg_viewed_pct": 88.0,
            "monetized_streams": ["service_pilot", "affiliate"],
            "revision": spb["revision"],
            "digest": spb["digest"],
            "confirm": True,
        }, now)
        self.assertEqual(sc["statusCode"], 200)
        scb = json.loads(sc["body"])
        self.assertEqual(scb["monetization"]["YouTube"]["recommended_path"], "LONG_FORM_WATCH_HOURS")
        self.assertEqual(scb["monetization"]["YouTube"]["ypp_tier2_adsense"]["watch_hours_pct"], 50.0)

        # 2. R10 5-hook gate holds if max score < 18/20
        weak = [{"text": f"Hook {i}", "scores": {"specificity": 3, "curiosity": 3, "visible_proof": 3, "truthfulness": 3, "audience_fit": 3}} for i in range(5)]
        held = chat.r5_business_operation(table, "user#owner", {
            "action": "r5_content_pack_create",
            "topic": "AWS NAT Gateway Cost Leak",
            "symptom": "Monthly AWS NAT transfer exceeds EC2 compute cost",
            "lab_proof": "VPC Gateway Endpoint eliminates S3 NAT processing charges in sandbox",
            "offer_tag": "r5-cost-assessment",
            "dm_keyword": "FINOPS",
            "hooks": weak,
        }, now)
        self.assertEqual(json.loads(held["body"])["state"], "HOLD_HOOK_SCORE")

        # 3. Strong hook (>=18/20) creates 8-asset 10X cross-platform content pack
        strong = list(weak)
        strong[2] = {"text": "Why your AWS NAT Gateway costs more than your EC2 servers", "scores": {"specificity": 4, "curiosity": 4, "visible_proof": 4, "truthfulness": 4, "audience_fit": 3}}
        created = chat.r5_business_operation(table, "user#owner", {
            "action": "r5_content_pack_create",
            "topic": "AWS NAT Gateway Cost Leak",
            "symptom": "Monthly AWS NAT transfer exceeds EC2 compute cost",
            "lab_proof": "VPC Gateway Endpoint eliminates S3 NAT processing charges in sandbox",
            "offer_tag": "r5-cost-assessment",
            "dm_keyword": "FINOPS",
            "hooks": strong,
        }, now)
        cb = json.loads(created["body"])
        self.assertEqual(cb["state"], "PACK_CREATED")
        self.assertEqual(cb["asset_count"], 8)
        self.assertFalse(cb["publish_authorized"])

        # 4. Approve video asset with THOR >=95 and opening >=18/20
        fp = "b" * 64
        app = chat.r5_business_operation(table, "user#owner", {
            "action": "r5_asset_approve_commit",
            "fingerprint": fp,
            "channel": "YouTube",
            "kind": "video",
            "rights_clear": True,
            "technical_review": fp,
            "owner_approval": fp,
            "thor_final_review": fp,
            "thor_score": 96,
            "thor_opening_scores": {"specificity": 4, "curiosity": 4, "visible_proof": 4, "truthfulness": 4, "audience_fit": 3},
        }, now)
        self.assertEqual(json.loads(app["body"])["state"], "APPROVED_ASSET_RECORDED")

        # 5. Growth view aggregates monetization, reserve, and 10X packs
        gv = json.loads(chat.r5_business_operation(table, "user#owner", {"action": "r5_growth_view"}, now)["body"])
        self.assertEqual(gv["approved_reserve"]["YouTube"], 1)
        self.assertEqual(gv["pack_count"], 1)

    def test_all_ten_lambda_packages_build_cleanly(self):
        for name in avengers_cd.FUNCTIONS:
            raw = avengers_cd.build_package(name, avengers_cd.candidate_sources(name))
            self.assertGreater(len(raw), 100)

    def test_dashboard_allows_all_r5_actions(self):
        html = (ROOT / "docs/friday-next/index.html").read_text()
        for action in chat.R5_ACTIONS:
            self.assertIn(f"'{action}'", html)


if __name__ == "__main__":
    unittest.main()
