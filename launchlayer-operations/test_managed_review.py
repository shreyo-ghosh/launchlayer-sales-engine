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
