import base64
import io
import json
import subprocess
import unittest
from unittest.mock import Mock, patch

import managed_review as m
import test_cloud_voice as fixtures

w, review = m.worker, m.review


class ManagedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pairs = json.loads(subprocess.check_output(["node", "-e", """
        const {generateKeyPairSync}=require('node:crypto');
        console.log(JSON.stringify(Array.from({length:4},()=>generateKeyPairSync('ed25519',{
          privateKeyEncoding:{type:'pkcs8',format:'pem'},
          publicKeyEncoding:{type:'spki',format:'pem'}}))))"""]))

    def setUp(self):
        fixtures.ReviewerTests.setUp(self)
        self.keys = {r:p["publicKey"] for r,p in zip(w.ROLES,self.pairs)}
        self.signers = {}
        for role, pair in zip(w.ROLES, self.pairs):
            key = self.root / role
            key.write_text(pair["privateKey"])
            def sign(data, path=key):
                return base64.b64decode(json.loads(subprocess.check_output(
                    ["node", "-e", review.SIGN_JS, str(path)], input=data))["signature"])
            self.signers[role] = Mock(side_effect=sign)
        self.s3 = Mock()
        self.s3.meta.config.retries = {"total_max_attempts": 1}
        self.s3.get_bucket_versioning.return_value = {"Status":"Enabled"}
        self.s3.get_public_access_block.return_value = {
            "PublicAccessBlockConfiguration":dict.fromkeys("abcd", True)}
        self.objects = {}
        for ch, candidate in self.bundle["candidates"].items():
            candidate.update(synthetic_disclosure="Synthetic fixture only")
            self.bundle["fingerprints"][ch] = w.digest(dict(channel=ch, kind="video", native_payload=candidate))
        for kind, path in (("video", self.video), ("cover", self.cover)):
            self.objects["hawkeye-campaign/"+candidate[kind]["sha256"]+path.suffix] = (
                "fixture-version", path.read_bytes())
        self.bundle_key = w.ROOT+"review/test"
        self.objects[self.bundle_key] = ("pin", m.encode(self.bundle))

        def get(Key, VersionId, **kwargs):
            pin, raw = self.objects[Key]
            return dict(VersionId=pin, Body=io.BytesIO(raw), ContentLength=len(raw))

        def put(Key, Body, IfNoneMatch, **kwargs):
            self.assertEqual(IfNoneMatch, "*")
            if Key in self.objects:
                raise FileExistsError()
            self.objects[Key] = ("v1", Body)
            return {"VersionId":"v1"}

        self.s3.get_object.side_effect = get
        self.s3.put_object.side_effect = put
        self.proofs = {}
        self.versions = {}

    def votes(self, role):
        votes = review.blank_votes(role, self.bundle)
        thor = w.queue.render.thor
        for entry in votes.values():
            if role == "thor":
                entry["review"].update(full_playback_reviewed=True,
                    critical_defects=dict.fromkeys(thor.CRITICAL, False),
                    scores=dict(thor.RUBRIC), opening_scores=dict.fromkeys(thor.OPENING, 4),
                    evidence={k:[dict(at_seconds=1,note="Fixture evidence only")] for k in thor.RUBRIC})
            elif role == "iron_man":
                entry.update(approved=True,technical_claims_verified=True,evidence="Fixture technical evidence only")
            elif role == "owner":
                entry.update(dict.fromkeys(review.OWNER_FLAGS, True))
                entry["review_ballots_sha256"] = {r:m.sha(p) for r,p in self.proofs.items()}
            else:
                entry["approved"] = True
        return votes

    def submit(self, role, votes=None, disclosure=True):
        submit = m.signer(role, self.keys, self.signers[role])
        args = dict(proofs=self.proofs, disclosure_verified=disclosure) if role=="owner" else {}
        self.versions[role] = submit(self.s3, "test", "pin", votes or self.votes(role), **args)
        self.proofs[role] = json.loads(self.objects[m.ROOT+role+"/test"][1])

    def seal(self):
        return m.seal(self.s3, "test", "pin", self.versions, self.keys)

    @patch.object(m.time, "time", return_value=1798345800)
    def test_native_boundary_rechecks_exact_managed_pair(self, clock):
        import sys
        from pathlib import Path
        from datetime import datetime, timedelta
        with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1]/"nick-fury"), *sys.path]):
            import hawkeye as h
            from test_hawkeye_native_campaign import Table, ApprovedReserveStagingTests
        now = datetime.fromtimestamp(clock.return_value,h.IST).replace(hour=10,minute=0,second=0)
        clock.return_value=now.timestamp()
        for ch, n in self.bundle["candidates"].items():
            n.update(publish_at=(now+timedelta(minutes=30)).isoformat(), copy="Private fixture", tags=["test"])
            self.bundle["fingerprints"][ch] = h.digest(dict(channel=ch,kind="video",native_payload=n))
        self.objects[self.bundle_key] = ("pin", m.encode(self.bundle))
        for role in w.ROLES:
            self.submit(role)
        self.seal()
        import managed_handoff
        record = managed_handoff.collect(self.s3,"test","pin","v1",self.keys)
        self.assertEqual(record,dict(bundle=self.bundle, proofs=self.proofs, slot="test", version="pin"))
        with self.assertRaises(ValueError):
            managed_handoff.collect(self.s3,"test","pin","wrong",self.keys)
        pin = dict(version="pin", bundle=m.sha(self.bundle), proofs=m.sha(self.proofs), keys=self.keys)
        with self.assertRaises(ValueError):
            h.managed_pair(record, now)
        with patch.dict(h.MANAGED_ENROLLMENT, test=pin), patch.dict("os.environ", {
                "HAWKEYE_MANAGED_ONLY": "true", "HAWKEYE_MEDIA_SHA256": self.bundle["packet"]["media_sha256"]}):
            rows = h.managed_pair(record, now)
            self.assertEqual(h.validate_approved_assets(rows,now=now), rows)
            table = Table()
            ApprovedReserveStagingTests().budget(table,now)
            with patch.dict("os.environ", HAWKEYE_MEDIA_SHA256="0"*64), self.assertRaises(ValueError):
                h.ingest_reviewed_native(table,"test",now,rows,h.digest(rows),self.s3)
            self.assertFalse(h.NATIVE_INTAKE_KEY in table.rows)
            result = h.ingest_reviewed_native(table,"test",now,rows,h.digest(rows),self.s3)
            self.assertEqual((result["count"],result["verified_objects"]),(2,2))
            self.assertEqual(h.stage_approved_reserve(table,"test",now)["status"],"STAGED")
            self.assertEqual(h.native_campaign_assets(table,now+timedelta(minutes=30)),rows)
            self.check_native_delivery(h, table, now, now+timedelta(minutes=30))
            later = now+timedelta(hours=2)
            self.assertEqual(len(h.native_campaign_status(table,later)["slots"]),2)
            self.assertFalse(any(h.native_due(row,later) for row in rows))
            with self.assertRaises(ValueError):
                h.managed_pair(record,now+timedelta(hours=1))
            rows[0]["thor_score"] = 99
            with self.assertRaises(ValueError):
                h.validate_approved_assets(rows,now=now)
            record["proofs"]["owner"]["message"]["votes"]["Instagram"]["rights_clear"] = False
            pin["proofs"]=m.sha(record["proofs"])
            with self.assertRaises(ValueError):
                h.managed_pair(record,now)

    def check_native_delivery(self, h, table, now, due):
        ssm = Mock()
        oauth = dict(client_id="fixture",client_secret="fixture",refresh_token="fixture",
                     scope="https://www.googleapis.com/auth/youtube.upload")
        ssm.get_parameter.side_effect = lambda Name, **kw: {"Parameter": {
            "Type":"SecureString", "Value":"fixture" if "instagram" in Name else json.dumps(oauth)}}
        self.s3.generate_presigned_url.return_value = "https://example.invalid/fixture"
        calls = []

        def offline(url, *args, **kw):
            calls.append(url)
            if "oauth2" in url: return {"access_token":"fixture"}
            if "channels?" in url: return {"items":[{"id":h.YT_CHANNEL_ID}]}
            if url == h.YT_UPLOAD_URL: return {"id":"abcdefghijk"}
            if url.startswith(h.YT_VIDEO_LIST):
                return {"items":[{"id":"abcdefghijk","snippet":{"channelId":h.YT_CHANNEL_ID},
                                  "status":{"privacyStatus":"public","uploadStatus":"processed"}}]}
            if "/me?" in url: return {"user_id":h.IG_ACTOR_ID,"username":"launchlayer.tech"}
            if url.endswith("/media"): return {"id":"fixture_container"}
            if "status_code" in url: return {"status_code":"FINISHED"}
            if url.endswith("/media_publish"): return {"id":"fixture_post"}
            raise AssertionError(url)

        config = {"global_enabled":True,"social":{"auto_publish_enabled":True,
                  "channels":{ch:{"enabled":True} for ch in h.PEPPER_CHANNELS}}}
        legacy = Mock(side_effect=AssertionError("legacy fallback"))
        def run(at):
            return h.auto_publish(table,ssm,at.date().isoformat(),at,legacy_disabled=True,
                                  publora_api=legacy,http_request=offline,s3=self.s3,config=config)
        with patch.dict("os.environ", AUTONOMY_ENABLED="true", AUTO_PUBLISH_ENABLED="true"):
            self.assertEqual(run(now)["published"],0)
            self.assertEqual(calls,[])
            self.assertEqual(run(due)["published"],2)
            self.assertEqual(run(due)["published"],0)
            claims = {k:v for k,v in table.rows.items() if "#native-media-v1#" in k}
            self.assertEqual(len(claims),2)
            self.assertTrue(all("expires" not in row for row in claims.values()))
            # Simulate loss of all transient locks and delivery records.
            table.rows = {k:v for k,v in table.rows.items() if k in claims or k in (
                h.NATIVE_CAMPAIGN_KEY,h.NATIVE_INTAKE_KEY,h.BUDGET_CHECK_KEY)}
            self.assertEqual(run(due)["published"],0)
        legacy.assert_not_called()
        self.assertEqual(calls.count(h.YT_UPLOAD_URL),1)
        self.assertEqual(sum(u.endswith("/media_publish") for u in calls),1)

    def test_hold_overwrite_tamper_and_expiry(self):
        for role in w.ROLES:
            self.submit(role)
        self.assertEqual(self.seal(), "v1")
        with self.assertRaises(FileExistsError):
            self.seal()
        with self.assertRaises(FileExistsError):
            self.submit("pepper")
        with patch.object(m.time, "time", return_value=self.proofs["owner"]["message"]["issued"]+m.TTL):
            with self.assertRaises(ValueError):
                self.seal()
        self.proofs["iron_man"]["message"]["votes"]["Instagram"]["evidence"] += " edited"
        self.objects[m.ROOT+"iron_man/test"] = ("v1",m.encode(self.proofs["iron_man"]))
        with self.assertRaises(ValueError):
            self.seal()
        # Even a correctly signed message repacked as a legacy envelope must fail.
        owner = self.proofs["owner"]
        wrapped = dict(payload=base64.b64encode(m.encode(owner["message"])).decode(),
                       signature=owner["signature"])
        with self.assertRaises(subprocess.CalledProcessError):
            review.authenticated_votes("owner","test",wrapped,self.keys)

    def test_owner_bypass(self):
        for r in w.REVIEWERS:
            self.submit(r)
        votes = self.votes("owner")
        with self.assertRaises(ValueError):
            self.submit("owner", disclosure=False)
        votes["Instagram"]["rights_clear"] = False
        with self.assertRaises(ValueError):
            self.submit("owner", votes)
        votes = self.votes("owner")
        self.proofs.pop("thor")
        with self.assertRaises(ValueError):
            self.submit("owner", votes)
        self.signers["owner"].assert_not_called()

    def test_cross_role_and_fingerprint(self):
        votes = self.votes("pepper")
        votes["YouTube"]["fingerprint"] = "0"*64
        with self.assertRaises(ValueError):
            self.submit("pepper", votes)
        self.signers["pepper"] = self.signers["iron_man"]
        with self.assertRaises(ValueError):
            self.submit("pepper")
        self.s3.put_object.assert_not_called()

    def test_low_score_and_wrong_pin(self):
        votes = self.votes("thor")
        votes["Instagram"]["review"]["scores"]["technical_accuracy"] -= 6
        with self.assertRaises(ValueError):
            self.submit("thor", votes)
        with self.assertRaises(ValueError):
            m.load(self.s3,"test","wrong")
        self.signers["thor"].assert_not_called()

    def test_uncertain_write(self):
        self.s3.put_object.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            self.submit("pepper")
        self.s3.put_object.assert_called_once()

    def test_retry_and_disclosure_bypass(self):
        self.s3.meta.config.retries["total_max_attempts"] = 2
        with self.assertRaises(ValueError):
            self.submit("pepper")
        self.s3.meta.config.retries["total_max_attempts"] = 1
        candidate = self.bundle["candidates"]["Instagram"]
        candidate["synthetic_disclosure"] = " " * 20
        self.bundle["fingerprints"]["Instagram"] = w.digest(
            dict(channel="Instagram", kind="video", native_payload=candidate))
        self.objects[self.bundle_key] = ("pin", m.encode(self.bundle))
        with self.assertRaises(ValueError):
            self.submit("pepper")
        self.signers["pepper"].assert_not_called()
