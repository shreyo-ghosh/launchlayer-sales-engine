import hashlib
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import cloud_voice as worker
import review_voice as reviewer
import reviewer_policy


class HostedTests(unittest.TestCase):
    def setUp(self):
        thor = worker.queue.render.thor
        packet = dict(profile="short", machine_pass=True, media_sha256="a"*64,
                      facts={"duration_seconds": 40})
        review = dict(profile="short", media_sha256="a"*64, reviewer="THOR",
                      full_playback_reviewed=True, critical_defects=dict.fromkeys(thor.CRITICAL, False),
                      scores=dict(thor.RUBRIC), opening_scores=dict.fromkeys(thor.OPENING, 4),
                      evidence={k: [dict(at_seconds=1, note="Fixture only for regression")] for k in thor.RUBRIC})
        candidates = {ch: dict(video=dict(sha256="a"*64)) for ch in worker.CHANNELS}
        self.files = {"review/x": dict(packet=packet, candidates=candidates),
                      "thor/x": {}, "pepper/x": {}, "iron_man/x": {}, "owner/x": {}}
        for ch in worker.CHANNELS:
            fp = worker.digest(dict(channel=ch, kind="video", native_payload=candidates[ch]))
            self.files["thor/x"][ch] = dict(fingerprint=fp, review=review)
            self.files["pepper/x"][ch] = dict(fingerprint=fp, approved=True)
            self.files["iron_man/x"][ch] = dict(fingerprint=fp, approved=True, technical_claims_verified=True, evidence="Fixture technical evidence only")
            self.files["owner/x"][ch] = dict(fingerprint=fp, approved=True, rights_clear=True,
                                              speaker_verified=True, captions_verified=True, script_verified=True)
        for ch in worker.CHANNELS:
            self.files["owner/x"][ch]["review_ballots_sha256"] = {role: worker.digest(self.files[role+"/x"]) for role in worker.REVIEWERS}
        self.store = Mock()
        self.store.ballot.side_effect = lambda role, slot, data: json.loads(data)
        self.store.read.side_effect = lambda k, *_: json.dumps(self.files[k]).encode() if k in self.files else None
        self.status = dict(status="NOT_STAGED", budget_fresh=True)
        self.invoke = Mock(side_effect=[self.status, dict(status="ALREADY_REGISTERED")])

    def run_tick(self):
        return worker.tick(self.store, self.invoke, "x", "2026-12-27")

    def test_reconcile(self):
        self.assertEqual(self.run_tick(), "REGISTERED")
        event = self.invoke.call_args.args[0]
        self.assertEqual(event["action"], "hawkeye_ingest_reviewed_native")
        self.assertEqual(event["assets_sha256"], worker.digest(event["assets"]))
        self.assertEqual(len(event["assets"]), 2)
        self.store.put.assert_called_once()

    def test_stale(self):
        self.status["budget_fresh"] = False
        with self.assertRaises(ValueError):
            self.run_tick()
        self.invoke.assert_called_once()

    def test_missing_review(self):
        del self.files["pepper/x"]
        self.assertEqual(self.run_tick(), "WAITING_REVIEW")
        self.invoke.assert_called_once()

    def test_missing_iron_man(self):
        del self.files["iron_man/x"]
        self.assertEqual(self.run_tick(), "WAITING_REVIEW")
        self.invoke.assert_called_once()

    def test_failed_iron_man(self):
        self.files["iron_man/x"]["Instagram"]["technical_claims_verified"] = False
        with self.assertRaises(ValueError):
            self.run_tick()
        self.invoke.assert_called_once()

    def test_owner_cannot_approve_different_ballots(self):
        self.files["iron_man/x"]["Instagram"]["evidence"] = "Different evidence after owner approval"
        with self.assertRaises(ValueError):
            self.run_tick()
        self.invoke.assert_called_once()

    def test_changed_metadata(self):
        self.files["review/x"]["candidates"]["Instagram"]["title"] = "Changed"
        with self.assertRaises(ValueError):
            self.run_tick()
        self.invoke.assert_called_once()

    def test_94(self):
        self.files["thor/x"]["Instagram"]["review"]["scores"]["technical_accuracy"] -= 6
        with self.assertRaises(ValueError):
            self.run_tick()
        self.invoke.assert_called_once()

    def test_no_replay(self):
        del self.files["review/x"]
        self.files["claims/x"] = True
        self.assertEqual(self.run_tick(), "UNCERTAIN")
        self.store.put.assert_not_called()


class ReviewerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.video = self.root / "video.mp4"
        self.cover = self.root / "cover.jpg"
        self.video.write_bytes(b"fixture only")
        self.cover.write_bytes(b"\xff\xd8fixture")
        refs = {kind: dict(sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                           bytes=path.stat().st_size, version_id="fixture-version")
                for kind, path in (("video", self.video), ("cover", self.cover))}
        packet = dict(profile="short", machine_pass=True, media_sha256=refs["video"]["sha256"],
                      facts={"duration_seconds": 40})
        candidates = {ch: dict(schema=1, **refs, title="fixture") for ch in worker.CHANNELS}
        fps = {ch: worker.digest(dict(channel=ch, kind="video", native_payload=candidates[ch]))
               for ch in worker.CHANNELS}
        self.bundle = dict(packet=packet, candidates=candidates, fingerprints=fps, job_id="test")

    def test_bundle_checks_exact_files(self):
        self.assertEqual(reviewer.validate_bundle(self.bundle, self.video, self.cover),
                         self.bundle["fingerprints"])
        self.video.write_bytes(b"tampered byte")
        with self.assertRaises(ValueError):
            reviewer.validate_bundle(self.bundle, self.video, self.cover)

    def test_metadata_change_rejected(self):
        self.bundle["candidates"]["YouTube"]["title"] = "tampered"
        with self.assertRaises(ValueError):
            reviewer.validate_bundle(self.bundle, self.video, self.cover)

    def test_templates_not_approved(self):
        for role in reviewer.ROLES:
            votes = reviewer.blank_votes(role, self.bundle)
            with self.assertRaises(ValueError):
                reviewer.validate_votes(role, self.bundle, votes)

    def test_94_rejected(self):
        thor = worker.queue.render.thor
        votes = reviewer.blank_votes("thor", self.bundle)
        for entry in votes.values():
            entry["review"].update(full_playback_reviewed=True,
                critical_defects=dict.fromkeys(thor.CRITICAL, False),
                scores=dict(thor.RUBRIC), opening_scores=dict.fromkeys(thor.OPENING, 4),
                evidence={k: [dict(at_seconds=1, note="Regression fixture only")] for k in thor.RUBRIC})
            entry["review"]["scores"]["technical_accuracy"] -= 6
        with self.assertRaises(ValueError):
            reviewer.validate_votes("thor", self.bundle, votes)

    def test_signature_exact_role_and_distinct_keys(self):
        # Ephemeral test-only signers; never production identities or approvals.
        keys = {}
        for role in reviewer.ROLES:
            key = self.root / (role + ".pem")
            js = """const {generateKeyPairSync}=require('node:crypto');
            const {writeFileSync}=require('node:fs');
            const k=generateKeyPairSync('ed25519');
            writeFileSync(process.argv[1], k.privateKey.export({format:'pem',type:'pkcs8'}), {mode:0o600});
            process.stdout.write(k.publicKey.export({format:'pem',type:'spki'}));"""
            keys[role] = subprocess.check_output(["node", "-e", js, str(key)], text=True)
        votes = reviewer.blank_votes("pepper", self.bundle)
        for vote in votes.values():
            vote["approved"] = True
        envelope = reviewer.signed_ballot("pepper", "fixture-slot", self.bundle, votes,
                                         self.root / "pepper.pem", keys)
        self.assertEqual(set(envelope), {"payload", "signature"})
        with self.assertRaises(subprocess.CalledProcessError):
            reviewer.signed_ballot("pepper", "fixture-slot", self.bundle, votes, self.root / "thor.pem", keys)
        keys["owner"] = keys["pepper"]
        with self.assertRaises(subprocess.CalledProcessError):
            reviewer.signed_ballot("pepper", "fixture-slot", self.bundle, votes, self.root / "pepper.pem", keys)

    def test_owner_requires_actual_signed_independent_proofs(self):
        # Test-only keys and review assertions, never real production custody.
        keys = {}
        for role in reviewer.ROLES:
            key = self.root / (role + ".pem")
            js = """const {generateKeyPairSync}=require('node:crypto');
            const {writeFileSync}=require('node:fs');
            const k=generateKeyPairSync('ed25519');
            writeFileSync(process.argv[1], k.privateKey.export({format:'pem',type:'pkcs8'}), {mode:0o600});
            process.stdout.write(k.publicKey.export({format:'pem',type:'spki'}));"""
            keys[role] = subprocess.check_output(["node","-e",js,str(key)],text=True)
        thor = worker.queue.render.thor
        proofs = {}
        for role in worker.REVIEWERS:
            votes = reviewer.blank_votes(role,self.bundle)
            for entry in votes.values():
                if role == "thor":
                    entry["review"].update(full_playback_reviewed=True,
                        critical_defects=dict.fromkeys(thor.CRITICAL,False),
                        scores=dict(thor.RUBRIC),opening_scores=dict.fromkeys(thor.OPENING,4),
                        evidence={k:[dict(at_seconds=1,note="Fixture evidence only")] for k in thor.RUBRIC})
                elif role == "iron_man":
                    entry.update(approved=True,technical_claims_verified=True,evidence="Fixture technical evidence only")
                else:
                    entry["approved"] = True
            proofs[role] = reviewer.signed_ballot(role,"fixture-slot",self.bundle,votes,self.root/(role+".pem"),keys)
        owner = reviewer.blank_votes("owner",self.bundle)
        for entry in owner.values():
            entry.update(dict.fromkeys(reviewer.OWNER_FLAGS,True))
            entry["review_ballots_sha256"] = {r:worker.digest(p) for r,p in proofs.items()}
        with self.assertRaises(ValueError):
            reviewer.signed_ballot("owner","fixture-slot",self.bundle,owner,self.root/"owner.pem",keys)
        ballot = reviewer.signed_ballot("owner","fixture-slot",self.bundle,owner,self.root/"owner.pem",keys,proofs)
        self.assertEqual(reviewer.authenticated_votes("owner","fixture-slot",ballot,keys), owner)
        tampered = dict(proofs,iron_man=proofs["pepper"])
        with self.assertRaises(subprocess.CalledProcessError):
            reviewer.signed_ballot("owner","fixture-slot",self.bundle,owner,self.root/"owner.pem",keys,tampered)

    def test_slot_policy_only_own_ballot_and_exact_versions(self):
        for role in worker.ROLES:
            p = reviewer_policy.policy(role,"fixture-slot",self.bundle,self.video,self.cover)
            allowed = p["Statement"]
            put = next(s for s in allowed if s["Action"] == "s3:PutObject")
            self.assertTrue(put["Resource"].endswith("/"+role+"/fixture-slot"))
            self.assertEqual(put["Condition"],{"StringEquals":{"s3:if-none-match":"*"}})
            for rule in allowed:
                self.assertNotIn("*", str(rule["Resource"]))
                self.assertNotIn("lambda:",str(rule["Action"]))
                self.assertNotIn("ssm:",str(rule["Action"]))
            self.assertEqual(len([s for s in allowed if s["Action"] == "s3:GetObjectVersion"]),2)
            for rule in allowed:
                if rule["Action"] == "s3:GetObjectVersion":
                    self.assertEqual(rule["Condition"],{"StringEquals":{"s3:VersionId":"fixture-version"}})
        with self.assertRaises(ValueError):
            reviewer_policy.policy("pepper","*/*",self.bundle,self.video,self.cover)

    def test_managed_policy_only_pinned_reads_and_single_role_write(self):
        for role in worker.ROLES:
            rules = reviewer_policy.policy(role, "test", self.bundle, self.video, self.cover,
                                           managed_version="review-version")["Statement"]
            self.assertEqual([s["Action"] for s in rules[1:]], [
                "s3:GetObjectVersion","s3:PutObject","s3:GetObjectVersion","s3:GetObjectVersion"])
            self.assertEqual(rules[1]["Condition"]["StringEquals"]["s3:VersionId"],"review-version")
            self.assertTrue(rules[2]["Resource"].endswith("/avengers-managed/v1/"+role+"/test"))
            self.assertEqual(rules[2]["Condition"]["StringEquals"],{"s3:if-none-match":"*"})
        for bad in ("null","","${aws:username}"):
            with self.assertRaises(ValueError):
                reviewer_policy.policy("owner","test",self.bundle,self.video,self.cover,managed_version=bad)

    def test_output_exclusive(self):
        path = self.root / "ballot.json"
        reviewer.write_new(path, {"fixture": True})
        with self.assertRaises(FileExistsError):
            reviewer.write_new(path, {"replacement": True})


class FinishedMediaTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.slot = "fixture-slot"
        self.prefix = "incoming/" + self.slot + "/"
        self.files = {"video.mp4": b"test video", "cover.jpg": b"\xff\xd8fixture",
            "metadata.json": json.dumps({ch: dict(publish_at="2026-12-27T19:00:00+05:30",
                title="Fixture", copy="Fixture description", tags=["fixture"],
                synthetic_disclosure="Synthetic fixture") for ch in worker.CHANNELS}).encode()}
        self.manifest = dict(schema=1, profile="short", **{
            field: hashlib.sha256(self.files[name]).hexdigest() for name, field in
            (("video.mp4","video_sha256"), ("cover.jpg","cover_sha256"), ("metadata.json","metadata_sha256"))})
        self.store = Mock()
        self.store.read.side_effect = lambda key, *_: self.files.get(key.removeprefix(self.prefix))
        self.store.media.side_effect = lambda p, _: dict(sha256=hashlib.sha256(p.read_bytes()).hexdigest(),
                                                       bytes=p.stat().st_size, version_id="fixture")
        self.packet = dict(machine_pass=True, media_sha256=self.manifest["video_sha256"])

    def run_finished(self):
        with patch.object(worker.queue.render.thor, "inspect", return_value=self.packet):
            return worker.render_finished(self.store, self.slot, self.root, json.dumps(self.manifest).encode())

    def test_finished_claim_then_review_no_publication(self):
        self.assertEqual(self.run_finished(), "WAITING_REVIEW")
        calls = self.store.put.call_args_list
        self.assertEqual(calls[0].args[0], worker.ROOT + "claims/" + self.slot)
        self.assertEqual(calls[1].args[0], worker.ROOT + "review/" + self.slot)
        bundle = json.loads(calls[1].args[1])
        self.assertEqual(set(bundle["fingerprints"]), set(worker.CHANNELS))
        for ch in worker.CHANNELS:
            self.assertEqual(bundle["fingerprints"][ch], worker.digest(
                dict(channel=ch, kind="video", native_payload=bundle["candidates"][ch])))

    def test_tampered_input_fails_before_claim(self):
        self.files["video.mp4"] = b"changed"
        with self.assertRaises(ValueError):
            self.run_finished()
        self.store.put.assert_not_called()

    def test_machine_failure_before_claim(self):
        self.packet["machine_pass"] = False
        with self.assertRaises(ValueError):
            self.run_finished()
        self.store.put.assert_not_called()

    def test_missing_input_waits(self):
        del self.files["video.mp4"]
        self.assertEqual(self.run_finished(), "WAITING_INPUT")
        self.store.put.assert_not_called()

    def test_conflicting_modes_fail_closed(self):
        self.files["production.json"] = b"{}"
        self.files["finished.json"] = json.dumps(self.manifest).encode()
        with self.assertRaises(ValueError):
            worker.render(self.store, self.slot, self.root)
        self.store.put.assert_not_called()


    def test_interrupted_finished_staging_resumes_without_provider_call(self):
        raw = json.dumps(self.manifest).encode()
        claim = json.dumps({"kind": "finished-v1",
            "manifest_sha256": hashlib.sha256(raw).hexdigest()}, sort_keys=True).encode()
        self.files["finished.json"] = raw
        self.files["claims/" + self.slot] = claim
        invoke = Mock(return_value=dict(status="NOT_STAGED", budget_fresh=True))
        with patch.object(worker.queue.render.thor, "inspect", return_value=self.packet):
            self.assertEqual(worker.tick(self.store, invoke, self.slot, "2026-12-27"),
                             "WAITING_REVIEW")
        invoke.assert_called_once_with(dict(action="hawkeye_native_campaign_status", day="2026-12-27"))
        self.store.put.assert_called_once()
        self.assertEqual(self.store.put.call_args.args[0], worker.ROOT + "review/" + self.slot)

    def test_interrupted_finished_changed_manifest_held(self):
        self.files["finished.json"] = json.dumps(self.manifest).encode()
        self.files["claims/" + self.slot] = b'{"kind":"finished-v1","manifest_sha256":"changed"}'
        invoke = Mock(return_value=dict(status="NOT_STAGED", budget_fresh=True))
        self.assertEqual(worker.tick(self.store, invoke, self.slot, "2026-12-27"), "UNCERTAIN")
        self.store.put.assert_not_called()
        invoke.assert_called_once()

