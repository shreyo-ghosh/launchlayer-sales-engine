import hashlib
import io
import json
import unittest
from datetime import datetime,timedelta
from unittest.mock import Mock
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding,PublicFormat
import hawkeye as h
import manager as m

NOW=datetime.fromisoformat("2026-12-16T19:30:00+05:30")
VIDEO=b"fake video bytes for hashing only"
COVER=b"\xff\xd8fake jpeg bytes"

TEST_SIGNING_KEYS={
    role:Ed25519PrivateKey.generate() for role in h.REVIEWER_ROLES
}
for _role,_sk in TEST_SIGNING_KEYS.items():
    h.TRUSTED_REVIEWER_KEYS[_role][f"test-{_role}-k1"]=_sk.public_key().public_bytes(Encoding.Raw,PublicFormat.Raw).hex()

def sign_proof(a,fp,role,*,scope="native_campaign",issued_at=NOW-timedelta(days=2),expires_at=NOW+timedelta(days=30),key_id=None,signing_key=None,thor_score=95):
    n=a.get("native_payload") or {"publish_at":None,"video":ref(VIDEO),"cover":ref(COVER)}
    payload={
        "schema":1,
        "role":role,
        "key_id":key_id or f"test-{role}-k1",
        "fingerprint":fp,
        "channel":a["channel"],
        "kind":a["kind"],
        "scope":scope,
        "rights_clear":True,
        "issued_at":issued_at.isoformat(),
        "expires_at":expires_at.isoformat(),
        "ballot_digest":h.digest({"prerequisite":role,"fp":fp}),
        "publish_at":n["publish_at"],
        "media":{
            "video_sha256":n["video"]["sha256"],"video_version_id":n["video"]["version_id"],"video_bytes":n["video"]["bytes"],
            "cover_sha256":n["cover"]["sha256"],"cover_version_id":n["cover"]["version_id"],"cover_bytes":n["cover"]["bytes"],
        },
        "thor_score":thor_score,
    }
    if "native_payload" not in a:
        del payload["publish_at"],payload["media"]
    if a["kind"]!="video":
        del payload["thor_score"]
    sk=signing_key or TEST_SIGNING_KEYS[role]
    payload["signature"]=sk.sign(h.approval_signing_message(payload)).hex()
    return payload

def sign_reserve(rows,now):
    for row in rows:
        for role in h.REVIEWER_ROLES:
            if role in row:
                row[role]=sign_proof(row,row["fingerprint"],role,scope="approved_assets",
                    issued_at=now-timedelta(minutes=1),expires_at=now+timedelta(days=7),
                    thor_score=row.get("thor_score"))
    return rows

def ref(raw):
    return {"sha256":hashlib.sha256(raw).hexdigest(),"bytes":len(raw),"version_id":"private-version-1"}

def asset(channel="YouTube",at=NOW,video=VIDEO,thor_score=95):
    p={"schema":1,"publish_at":at.isoformat(),"video":ref(video),"cover":ref(COVER),
       "title":"Why is the website down?","copy":"Check DNS first.","tags":["DNS","DevOps"],
       "synthetic_disclosure":"AI illustrations; original narration."}
    a={"channel":channel,"kind":"video","native_payload":p}
    fp=h.digest(a)
    return dict(a,fingerprint=fp,rights_clear=True,
                technical_review=sign_proof(a,fp,"technical_review",thor_score=thor_score),
                owner_approval=sign_proof(a,fp,"owner_approval",thor_score=thor_score),
                pepper_review=sign_proof(a,fp,"pepper_review",thor_score=thor_score),
                thor_final_review=sign_proof(a,fp,"thor_final_review",thor_score=thor_score),
                thor_score=thor_score,thor_opening_review={"fingerprint":fp,"reviewer":"THOR",
                "stage":"FINAL_MEDIA","critical_defects":False,"scores":{k:4 for k in h.OPENING_DIMS}})

class Table:
    def __init__(self):self.rows={}
    def get_item(self,Key,**kw):
        return {"Item":self.rows[Key["pk"]]} if Key["pk"] in self.rows else {}
    def put_item(self,Item,**kw):
        if kw.get("ConditionExpression")=="attribute_not_exists(pk)" and Item["pk"] in self.rows:
            raise AssertionError("duplicate write")
        if kw.get("ConditionExpression")=="#d = :previous":
            if self.rows.get(Item["pk"],{}).get("data")!=kw["ExpressionAttributeValues"][":previous"]:
                raise h.ClientError({"Error":{"Code":"ConditionalCheckFailedException"}},"PutItem")
        self.rows[Item["pk"]]=Item

class NativeCampaignTests(unittest.TestCase):
    def test_payload_round_trip_and_distinct_channel_fingerprint(self):
        a=asset(); b=asset("Instagram")
        rows=h.validate_approved_assets([a,b],now=NOW)
        self.assertEqual(rows,m.validate_pepper_assets([a,b]))
        self.assertEqual(rows[0]["native_payload"],a["native_payload"])
        self.assertTrue(rows[0]["synthetic_media"])
        self.assertNotEqual(a["fingerprint"],b["fingerprint"])
        self.assertEqual(h.validate_approved_assets(rows,now=NOW),rows)
    def test_metadata_tamper_rejected(self):
        a=asset();a["native_payload"]["copy"]="different caption"
        for validator in (h.validate_approved_assets,m.validate_pepper_assets):
            with self.assertRaises(ValueError):validator([a])
    def test_pepper_required(self):
        a=asset();del a["pepper_review"]
        with self.assertRaises(ValueError):h.validate_approved_assets([a],now=NOW)
    def test_review_gate_not_weakened(self):
        a=asset();a["thor_score"]=94
        with self.assertRaises(ValueError):h.validate_approved_assets([a],now=NOW)
    def test_no_early_or_late_submission(self):
        a=asset()
        self.assertFalse(h.native_due(a,NOW-timedelta(seconds=1)))
        self.assertTrue(h.native_due(a,NOW))
        self.assertFalse(h.native_due(a,NOW+timedelta(minutes=30)))
    def test_stage_and_replay_no_overwrite(self):
        t=Table(); rows=[asset(),asset("Instagram")]; early=NOW-timedelta(minutes=30)
        out=h.stage_native_campaign(t,"2026-12-16",early,rows,h.digest(rows))
        self.assertEqual(out["status"],"STAGED")
        self.assertEqual(out,h.stage_native_campaign(t,"2026-12-16",NOW,rows,h.digest(rows)))
        self.assertEqual(len(h.native_campaign_assets(t,NOW)),2)
        self.assertIsNone(h.native_campaign_assets(t,NOW+timedelta(days=1)))
        new=[asset(at=NOW+timedelta(days=1))]
        with self.assertRaises(ValueError):h.stage_native_campaign(t,"2026-12-16",early,new,h.digest(new))
    def test_stage_rejects_elapsed_and_duplicate_day(self):
        rows=[asset()]
        with self.assertRaises(ValueError):h.stage_native_campaign(Table(),"2026-12-16",NOW,rows,h.digest(rows))
        dup=[asset(),asset(at=NOW-timedelta(hours=1))]
        with self.assertRaises(ValueError):h.stage_native_campaign(Table(),"2026-12-16",NOW-timedelta(hours=2),dup,h.digest(dup))
    def test_missing_stale_budget_blocks(self):
        t=Table()
        self.assertFalse(h.native_budget_ok(t,NOW))
        data={"schema":1,"kind":"budget_check","budget_ok":True,"source":"AWS Budgets DescribeBudget","spend_note":"USD actual=0.1; limit=2.50; forecast=0.2","observed_at":(NOW-timedelta(hours=25)).isoformat()}
        t.put_item({"pk":h.BUDGET_CHECK_KEY,"data":json.dumps(data)})
        self.assertFalse(h.native_budget_ok(t,NOW))
        data["observed_at"]=NOW.isoformat()
        t.put_item({"pk":h.BUDGET_CHECK_KEY,"data":json.dumps(data)})
        self.assertTrue(h.native_budget_ok(t,NOW))
    def test_native_budget_refuses_unsubstantiated_or_excessive_evidence(self):
        table=Table()
        for note in ("owner says yes","USD actual=0; limit=2.50; forecast=None",
                     "USD actual=0; limit=2.51; forecast=0","USD actual=2.5; limit=2.5; forecast=0",
                     "USD actual=0; limit=2.5; forecast=2.51"):
            h.record_budget(table,"test",NOW,True,"AWS Budgets DescribeBudget",note,NOW.isoformat())
            self.assertFalse(h.native_budget_ok(table,NOW))

    def test_private_version_and_media_hash(self):
        s3=Mock()
        def get(**kw):
            self.assertEqual(kw["Bucket"],h.NATIVE_BUCKET)
            self.assertEqual(kw["ExpectedBucketOwner"],h.NATIVE_ACCOUNT)
            self.assertEqual(kw["VersionId"],"private-version-1")
            b=VIDEO if kw["Key"].endswith(".mp4") else COVER
            return {"Body":io.BytesIO(b),"ContentLength":len(b),"VersionId":kw["VersionId"]}
        s3.get_object.side_effect=get
        s3.generate_presigned_url.return_value="https://example.test/temporary"
        a=h.hydrate_native_asset(asset("Instagram"),s3,NOW)
        self.assertIn("cover_url",a)
        self.assertEqual(s3.generate_presigned_url.call_count,2)
        b=h.hydrate_native_asset(asset(),s3,NOW)
        self.assertIn("video_bytes_b64",b)
        self.assertNotIn("media_url",b)
        s3.get_object.side_effect=lambda **kw:{"Body":io.BytesIO(b"x"*len(VIDEO)),"ContentLength":len(VIDEO),"VersionId":kw["VersionId"]}
        with self.assertRaises(ValueError):h.hydrate_native_asset(asset(),s3,NOW)

class ApprovedReserveStagingTests(unittest.TestCase):
    def reserve(self,table,assets):
        rows=h.validate_approved_assets(assets,now=NOW)
        table.put_item({"pk":h.APPROVED_ASSETS_KEY,"data":json.dumps({"schema":1,"kind":"approved_assets","assets":rows,"assets_sha256":h.digest(rows)})})
    def budget(self,table,at=NOW):
        table.put_item({"pk":h.BUDGET_CHECK_KEY,"data":json.dumps({"schema":1,"kind":"budget_check","budget_ok":True,"source":"AWS Budgets DescribeBudget","spend_note":"USD actual=0.1; limit=2.50; forecast=0.2","observed_at":at.isoformat()})})
    def test_empty_reserve_never_stages(self):
        table=Table()
        self.assertEqual(h.stage_approved_reserve(table,"2026-12-16",NOW)["status"],"NO_APPROVED_NATIVE_ASSETS")
        self.assertNotIn(h.NATIVE_CAMPAIGN_KEY,table.rows)
    def test_stage_future_exact_once_and_skip_elapsed(self):
        table=Table(); self.budget(table)
        future=[asset(at=NOW+timedelta(days=1)),asset("Instagram",at=NOW+timedelta(days=1))]
        self.reserve(table,[asset(),*future])
        out=h.stage_approved_reserve(table,"2026-12-16",NOW)
        self.assertEqual((out["status"],out["count"],out["elapsed"]),("STAGED",2,1))
        self.assertEqual(h.native_campaign_assets(table,NOW+timedelta(days=1)),h.validate_approved_assets(future,now=NOW))
        original=table.rows[h.NATIVE_CAMPAIGN_KEY].copy()
        self.assertEqual(h.stage_approved_reserve(table,"2026-12-16",NOW)["status"],"ALREADY_STAGED")
        self.assertEqual(table.rows[h.NATIVE_CAMPAIGN_KEY],original)
    def test_missing_budget_and_elapsed_are_not_staged(self):
        table=Table();self.reserve(table,[asset(at=NOW+timedelta(days=1))])
        self.assertEqual(h.stage_approved_reserve(table,"2026-12-16",NOW)["status"],"BLOCKED")
        self.budget(table,NOW-timedelta(hours=25))
        self.assertEqual(h.stage_approved_reserve(table,"2026-12-16",NOW)["status"],"BLOCKED")
        self.reserve(table,[asset()])
        self.assertEqual(h.stage_approved_reserve(table,"2026-12-16",NOW)["status"],"NO_FUTURE_APPROVED_NATIVE_ASSETS")
        self.assertNotIn(h.NATIVE_CAMPAIGN_KEY,table.rows)
    def test_invalid_digest_and_missing_review_are_not_staged(self):
        table=Table();self.budget(table)
        self.reserve(table,[asset(at=NOW+timedelta(days=1))])
        row=table.rows[h.APPROVED_ASSETS_KEY];data=json.loads(row["data"])
        data["assets_sha256"]="0"*64;row["data"]=json.dumps(data)
        with self.assertRaises(ValueError):h.stage_approved_reserve(table,"2026-12-16",NOW)
        data["assets"][0].pop("pepper_review");row["data"]=json.dumps(data)
        with self.assertRaises(ValueError):h.stage_approved_reserve(table,"2026-12-16",NOW)
        self.assertNotIn(h.NATIVE_CAMPAIGN_KEY,table.rows)
    def test_duplicate_future_channel_day_is_rejected(self):
        table=Table();self.budget(table)
        self.reserve(table,[asset(at=NOW+timedelta(days=1)),asset(at=NOW+timedelta(days=1,hours=-1))])
        with self.assertRaises(ValueError):h.stage_approved_reserve(table,"2026-12-16",NOW)
        self.assertNotIn(h.NATIVE_CAMPAIGN_KEY,table.rows)

class RollingNativeQueueTests(unittest.TestCase):
    reserve=ApprovedReserveStagingTests.reserve
    budget=ApprovedReserveStagingTests.budget
    def initial(self,table):
        self.budget(table)
        first=[asset(at=NOW+timedelta(days=1)),asset("Instagram",at=NOW+timedelta(days=1))]
        self.reserve(table,first)
        self.assertEqual(h.stage_approved_reserve(table,"2026-12-16",NOW)["count"],2)
        return first
    def test_append_six_more_days_without_rewriting_first_pair(self):
        table=Table(); first=self.initial(table)
        old=json.loads(table.rows[h.NATIVE_CAMPAIGN_KEY]["data"])
        rest=[asset(ch,NOW+timedelta(days=d),video=f"fixture-{d}".encode())
              for d in range(2,8) for ch in ("YouTube","Instagram")]
        self.reserve(table,first+rest)
        out=h.stage_approved_reserve(table,"2026-12-16",NOW)
        self.assertEqual((out["status"],out["count"],out["appended"]),("STAGED",14,12))
        self.assertFalse(out["publication_authorized"])
        new=json.loads(table.rows[h.NATIVE_CAMPAIGN_KEY]["data"])
        self.assertEqual(new["assets"][:2],old["assets"])
        self.assertEqual(new["staged_at"],old["staged_at"])
        self.assertEqual(new["assets_sha256"],h.digest(new["assets"]))
        before=table.rows[h.NATIVE_CAMPAIGN_KEY].copy()
        self.assertEqual(h.stage_approved_reserve(table,"2026-12-16",NOW)["status"],"ALREADY_STAGED")
        self.assertEqual(table.rows[h.NATIVE_CAMPAIGN_KEY],before)
    def test_append_from_reviewed_intake_keeps_ledger_and_receipt(self):
        table=Table(); first=self.initial(table)
        receipt={"pk":f'nickfury#autonomy#published-fp-v1#{first[0]["fingerprint"]}',
                 "channel":"YouTube","status":"PUBLISHED","provider_post_id":"fixture-id"}
        table.put_item(receipt)
        future=[asset(at=NOW+timedelta(days=2),video=b"second")]
        rows=h.validate_approved_assets(future,now=NOW)
        table.put_item({"pk":h.NATIVE_INTAKE_KEY,"data":json.dumps({"schema":1,"kind":"reviewed_native_intake","assets":rows,"assets_sha256":h.digest(rows)})})
        self.assertEqual(h.stage_approved_reserve(table,"2026-12-16",NOW)["appended"],1)
        self.assertEqual(table.rows[receipt["pk"]],receipt)
    def test_duplicate_media_slot_and_existing_review_change_fail_closed(self):
        for conflict in (asset(at=NOW+timedelta(days=2)),
                         asset(at=NOW+timedelta(days=1),video=b"other"),
                         asset(at=NOW+timedelta(days=1),thor_score=96)):
            table=Table(); first=self.initial(table)
            old=table.rows[h.NATIVE_CAMPAIGN_KEY].copy()
            self.reserve(table,[conflict])
            with self.assertRaises(ValueError):h.stage_approved_reserve(table,"2026-12-16",NOW)
            self.assertEqual(table.rows[h.NATIVE_CAMPAIGN_KEY],old)
    def test_stale_budget_and_uncertain_new_fingerprint_block(self):
        table=Table(); self.initial(table)
        next_asset=asset(at=NOW+timedelta(days=2),video=b"second")
        self.reserve(table,[next_asset])
        old=table.rows[h.NATIVE_CAMPAIGN_KEY].copy()
        self.budget(table,NOW-timedelta(hours=25))
        self.assertEqual(h.stage_approved_reserve(table,"2026-12-16",NOW)["status"],"BLOCKED")
        self.budget(table)
        table.put_item({"pk":f'nickfury#autonomy#published-fp-v1#{next_asset["fingerprint"]}',"status":"UNCERTAIN"})
        with self.assertRaises(ValueError):h.stage_approved_reserve(table,"2026-12-16",NOW)
        self.assertEqual(table.rows[h.NATIVE_CAMPAIGN_KEY],old)
    def test_compare_and_swap_conflict_is_not_overwritten(self):
        table=Table(); self.initial(table)
        self.reserve(table,[asset(at=NOW+timedelta(days=2),video=b"second")])
        old=table.rows[h.NATIVE_CAMPAIGN_KEY].copy()
        original=table.put_item
        def race(Item,**kw):
            if kw.get("ConditionExpression")=="#d = :previous":
                raise h.ClientError({"Error":{"Code":"ConditionalCheckFailedException"}},"PutItem")
            return original(Item,**kw)
        table.put_item=race
        self.assertEqual(h.stage_approved_reserve(table,"2026-12-16",NOW)["status"],"BLOCKED")
        self.assertEqual(table.rows[h.NATIVE_CAMPAIGN_KEY],old)
    def test_elapsed_new_slot_is_never_added(self):
        table=Table(); self.initial(table)
        self.reserve(table,[asset(at=NOW-timedelta(days=1),video=b"old")])
        old=table.rows[h.NATIVE_CAMPAIGN_KEY].copy()
        self.assertEqual(h.stage_approved_reserve(table,"2026-12-16",NOW)["status"],"ALREADY_STAGED")
        self.assertEqual(table.rows[h.NATIVE_CAMPAIGN_KEY],old)

class NativeIntakeTests(unittest.TestCase):
    def setup_media(self):
        s3=Mock()
        def get(**kw):
            raw=VIDEO if kw["Key"].endswith(".mp4") else COVER
            return {"Body":io.BytesIO(raw),"ContentLength":len(raw),"VersionId":kw["VersionId"]}
        s3.get_object.side_effect=get
        return s3
    def test_native_ingestion_then_autonomous_staging(self):
        table=Table();s3=self.setup_media()
        rows=[asset(at=NOW+timedelta(days=1)),asset("Instagram",at=NOW+timedelta(days=1))]
        r=h.ingest_reviewed_native(table,"2026-12-16",NOW,rows,h.digest(rows),s3)
        self.assertEqual(r["status"],"REGISTERED")
        self.assertEqual(r["verified_objects"],2)
        self.assertEqual(s3.get_object.call_count,2)
        self.assertFalse(r["publication_authorized"])
        self.assertNotIn(h.NATIVE_CAMPAIGN_KEY,table.rows)
        self.assertNotIn(h.APPROVED_ASSETS_KEY,table.rows)
        again=h.ingest_reviewed_native(table,"2026-12-16",NOW,rows,h.digest(rows),s3)
        self.assertEqual(again["status"],"ALREADY_REGISTERED")
        self.assertEqual(s3.get_object.call_count,2)
        ApprovedReserveStagingTests().budget(table)
        result=h.stage_approved_reserve(table,"2026-12-16",NOW)
        self.assertEqual(result["status"],"STAGED")
        self.assertEqual(result["count"],2)
    def test_unreviewed_expired_and_invalid_bytes_fail_closed(self):
        table=Table();s3=self.setup_media()
        a=asset(at=NOW+timedelta(days=1));a["thor_score"]=94
        with self.assertRaises(ValueError):h.ingest_reviewed_native(table,"2026-12-16",NOW,[a],h.digest([a]),s3)
        a=asset()
        with self.assertRaises(ValueError):h.ingest_reviewed_native(table,"2026-12-16",NOW,[a],h.digest([a]),s3)
        a=asset(at=NOW+timedelta(days=1))
        s3.get_object.side_effect=lambda **kw:{"Body":io.BytesIO(b"x"*len(VIDEO)),"ContentLength":len(VIDEO),"VersionId":kw["VersionId"]}
        with self.assertRaises(ValueError):h.ingest_reviewed_native(table,"2026-12-16",NOW,[a],h.digest([a]),s3)
        self.assertNotIn(h.NATIVE_INTAKE_KEY,table.rows)
    def test_different_slot_cannot_requeue_identical_video(self):
        table=Table();s3=self.setup_media()
        a=asset(at=NOW+timedelta(days=1))
        h.ingest_reviewed_native(table,"2026-12-16",NOW,[a],h.digest([a]),s3)
        b=asset(at=NOW+timedelta(days=2))
        with self.assertRaises(ValueError):h.ingest_reviewed_native(table,"2026-12-16",NOW,[b],h.digest([b]),s3)
    def test_legacy_queue_duplicate_cannot_be_reintroduced(self):
        table=Table();s3=self.setup_media()
        a=asset(at=NOW+timedelta(days=1))
        ApprovedReserveStagingTests().reserve(table,[a])
        b=asset(at=NOW+timedelta(days=2))
        with self.assertRaises(ValueError):h.ingest_reviewed_native(table,"2026-12-16",NOW,[b],h.digest([b]),s3)
        self.assertNotIn(h.NATIVE_INTAKE_KEY,table.rows)
    def test_generic_sync_cannot_delete_native_intake(self):
        table=Table();s3=self.setup_media()
        a=asset(at=NOW+timedelta(days=1))
        h.ingest_reviewed_native(table,"2026-12-16",NOW,[a],h.digest([a]),s3)
        native_before=dict(table.rows[h.NATIVE_INTAKE_KEY])
        h.sync_approved_assets(table,"2026-12-16",NOW,[],h.digest([]))
        self.assertEqual(table.rows[h.NATIVE_INTAKE_KEY],native_before)
        ApprovedReserveStagingTests().budget(table)
        self.assertEqual(h.stage_approved_reserve(table,"2026-12-16",NOW)["status"],"STAGED")
    def test_private_worker_registration_contract(self):
        import importlib.util
        from pathlib import Path
        path=Path(__file__).resolve().parents[1]/"bootstrap"/"hawkeye_campaign.py"
        spec=importlib.util.spec_from_file_location("campaign_register_test",path)
        worker=importlib.util.module_from_spec(spec);spec.loader.exec_module(worker)
        opener=Mock()
        opener.open.return_value=io.BytesIO(json.dumps({"status":"REGISTERED","count":1,"publication_authorized":False}).encode())
        a=asset(at=NOW+timedelta(days=1))
        r=worker.register_reviewed_native([a],"fixture-session",opener=opener)
        self.assertEqual(r["status"],"REGISTERED")
        req=opener.open.call_args.args[0]
        self.assertEqual(req.full_url,worker.NATIVE_INTAKE_ENDPOINT)
        self.assertEqual(json.loads(req.data),{"action":"nick_fury_ingest_reviewed_native","assets":[a],"confirm":True})
        with self.assertRaises(ValueError):worker.register_reviewed_native([a],"",opener=opener)
    def test_manager_exact_contract(self):
        client=Mock()
        a=asset(at=NOW+timedelta(days=1))
        response=io.BytesIO(json.dumps({"status":"REGISTERED","publication_authorized":False}).encode())
        client.invoke.return_value={"StatusCode":200,"Payload":response}
        with unittest.mock.patch.dict("os.environ",{"HAWKEYE_INTAKE_FUNCTION":"test-intake"}):
            res=m.ingest_reviewed_native_action(client,{"action":"nick_fury_ingest_reviewed_native","assets":[a],"confirm":True},NOW)
        self.assertEqual(res["statusCode"],200)
        sent=json.loads(client.invoke.call_args.kwargs["Payload"])
        self.assertEqual(sent["action"],"hawkeye_ingest_reviewed_native")
        self.assertEqual(sent["assets_sha256"],h.digest(sent["assets"]))
        client.reset_mock()
        res=m.ingest_reviewed_native_action(client,{"action":"nick_fury_ingest_reviewed_native","assets":[a],"confirm":False},NOW)
        self.assertEqual(res["statusCode"],400)
        client.invoke.assert_not_called()

class CryptographicApprovalRegressionTests(unittest.TestCase):
    def test_rejects_unsigned_legacy_record_across_all_paths(self):
        a=asset(at=NOW+timedelta(days=1))
        a["technical_review"]=a["fingerprint"]
        with self.assertRaises(ValueError):
            h.validate_approved_assets([a],now=NOW)
        with self.assertRaises(ValueError):
            h.ingest_reviewed_native(Table(),"2026-12-16",NOW,[a],h.digest([a]),Mock())
        with self.assertRaises(ValueError):
            h.stage_native_campaign(Table(),"2026-12-16",NOW,[a],h.digest([a]))
        ok,reason=h._asset_eligible(a,"YouTube",now=NOW)
        self.assertFalse(ok)
        self.assertEqual(reason,"missing_or_invalid_cryptographic_approval")

    def test_shared_key_alias_rejected(self):
        import copy
        keys=copy.deepcopy(h.TRUSTED_REVIEWER_KEYS)
        keys["owner_approval"]["alias"]=keys["technical_review"]["test-technical_review-k1"].upper()
        with self.assertRaisesRegex(ValueError,"role-distinct"):
            h.validate_approved_assets([asset()],trusted_keys=keys,now=NOW)

    def test_rejects_forged_signature(self):
        a=asset(at=NOW+timedelta(days=1))
        a["thor_final_review"]["signature"]="00"*64
        with self.assertRaises(ValueError):
            h.validate_approved_assets([a],now=NOW)

    def test_rejects_caller_supplied_trust_root(self):
        a=asset(at=NOW+timedelta(days=1))
        rogue=Ed25519PrivateKey.generate()
        a["owner_approval"]["public_key"]=rogue.public_key().public_bytes(Encoding.Raw,PublicFormat.Raw).hex()
        with self.assertRaises(ValueError):
            h.validate_approved_assets([a],now=NOW)

    def test_rejects_wrong_role_key_and_role_mismatch(self):
        a=asset(at=NOW+timedelta(days=1))
        raw={"channel":a["channel"],"kind":a["kind"],"native_payload":a["native_payload"]}
        a["thor_final_review"]=sign_proof(raw,a["fingerprint"],"thor_final_review",key_id="test-pepper_review-k1",signing_key=TEST_SIGNING_KEYS["pepper_review"])
        with self.assertRaises(ValueError):
            h.validate_approved_assets([a],now=NOW)

    def test_rejects_wrong_scope_and_stale_or_expired_proof(self):
        a=asset(at=NOW+timedelta(days=1))
        raw={"channel":a["channel"],"kind":a["kind"],"native_payload":a["native_payload"]}
        a["pepper_review"]=sign_proof(raw,a["fingerprint"],"pepper_review",scope="approved_assets")
        with self.assertRaises(ValueError):
            h.validate_approved_assets([a],expected_scope="native_campaign",now=NOW)
        a2=asset(at=NOW+timedelta(days=1))
        a2["owner_approval"]=sign_proof(raw,a2["fingerprint"],"owner_approval",expires_at=NOW-timedelta(seconds=1))
        with self.assertRaises(ValueError):
            h.validate_approved_assets([a2],now=NOW)

    def test_rejects_tampered_slot_version_and_incomplete_proofs(self):
        a=asset(at=NOW+timedelta(days=1))
        a["native_payload"]["video"]["version_id"]="tampered-version-2"
        a["fingerprint"]=h.digest({"channel":a["channel"],"kind":a["kind"],"native_payload":a["native_payload"]})
        with self.assertRaises(ValueError):
            h.validate_approved_assets([a],now=NOW)
        a2=asset(at=NOW+timedelta(days=1))
        del a2["owner_approval"]
        with self.assertRaises(ValueError):
            h.validate_approved_assets([a2],now=NOW)

    def test_restricted_intake_entrypoint_blocks_main_handler_bypass(self):
        today=datetime.now(h.IST).date().isoformat()
        a=asset(at=datetime.now(h.IST)+timedelta(days=1))
        res=h.handler({"action":"hawkeye_ingest_reviewed_native","day":today,"assets":[a],"assets_sha256":h.digest([a])},None)
        self.assertEqual(res["status"],"REJECTED")
        self.assertEqual(res["reason"],"restricted_to_intake_entrypoint")
        self.assertFalse(res["publication_authorized"])

class EndToEndSignerToHawkeyeTests(unittest.TestCase):
    def test_end_to_end_signed_intake_to_staging_and_eligibility(self):
        now=datetime.now(h.IST).replace(microsecond=0)
        today=now.date().isoformat()
        slot=(now+timedelta(days=1)).replace(hour=10,minute=0,second=0)
        p={"schema":1,"publish_at":slot.isoformat(),"video":ref(VIDEO),"cover":ref(COVER),
           "title":"Why is the website down?","copy":"Check DNS first.","tags":["DNS","DevOps"],
           "synthetic_disclosure":"AI illustrations; original narration."}
        base={"channel":"YouTube","kind":"video","native_payload":p}
        fp=h.digest(base)
        signed=dict(base,fingerprint=fp,rights_clear=True,
                    technical_review=sign_proof(base,fp,"technical_review",issued_at=now-timedelta(minutes=5),expires_at=now+timedelta(days=7)),
                    owner_approval=sign_proof(base,fp,"owner_approval",issued_at=now-timedelta(minutes=5),expires_at=now+timedelta(days=7)),
                    pepper_review=sign_proof(base,fp,"pepper_review",issued_at=now-timedelta(minutes=5),expires_at=now+timedelta(days=7)),
                    thor_final_review=sign_proof(base,fp,"thor_final_review",issued_at=now-timedelta(minutes=5),expires_at=now+timedelta(days=7)),
                    thor_score=95,thor_opening_review={"fingerprint":fp,"reviewer":"THOR",
                    "stage":"FINAL_MEDIA","critical_defects":False,"scores":{k:4 for k in h.OPENING_DIMS}})
        table=Table()
        table.put_item({"pk":h.BUDGET_CHECK_KEY,"data":json.dumps({"schema":1,"kind":"budget_check","budget_ok":True,"source":"AWS Budgets DescribeBudget","spend_note":"USD actual=0.1; limit=2.50; forecast=0.2","observed_at":now.isoformat()})})
        s3=Mock()
        def get_obj(**kw):
            raw=VIDEO if kw["Key"].endswith(".mp4") else COVER
            return {"Body":io.BytesIO(raw),"ContentLength":len(raw),"VersionId":"private-version-1"}
        s3.get_object.side_effect=get_obj
        fake_boto3=Mock()
        fake_boto3.resource.return_value.Table.return_value=table
        fake_boto3.client.return_value=s3
        with unittest.mock.patch.dict("sys.modules",{"boto3":fake_boto3}), unittest.mock.patch.dict("os.environ",{"WORKFLOW_TABLE":"test-table"}):
            res=h.intake_handler({"action":"hawkeye_ingest_reviewed_native","day":today,"assets":[signed],"assets_sha256":h.digest([signed])},None)
            self.assertEqual(res["status"],"REGISTERED")
            self.assertFalse(res["publication_authorized"])
            blocked=h.handler({"action":"hawkeye_ingest_reviewed_native","day":today,"assets":[signed],"assets_sha256":h.digest([signed])},None)
            self.assertEqual(blocked["status"],"REJECTED")
            self.assertEqual(blocked["reason"],"restricted_to_intake_entrypoint")
        staged=h.stage_approved_reserve(table,today,now)
        self.assertEqual(staged["status"],"STAGED")
        campaign_assets=h.native_campaign_assets(table,slot)
        self.assertEqual(len(campaign_assets),1)
        ok,reason=h._asset_eligible(campaign_assets[0],"YouTube",now=slot)
        self.assertTrue(ok,reason)

if __name__=="__main__":unittest.main()
