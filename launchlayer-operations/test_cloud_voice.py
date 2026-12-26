import json
import unittest
from unittest.mock import Mock

import cloud_voice as worker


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
                      "thor/x": {}, "pepper/x": {}, "owner/x": {}}
        for ch in worker.CHANNELS:
            fp = worker.digest(dict(channel=ch, kind="video", native_payload=candidates[ch]))
            self.files["thor/x"][ch] = dict(fingerprint=fp, review=review)
            self.files["pepper/x"][ch] = dict(fingerprint=fp, approved=True)
            self.files["owner/x"][ch] = dict(fingerprint=fp, approved=True, rights_clear=True,
                                              speaker_verified=True, captions_verified=True, script_verified=True)
        self.store = Mock()
        self.store.ballot.side_effect = lambda role, slot, data: json.loads(data)
        self.store.read.side_effect = lambda k: json.dumps(self.files[k]).encode() if k in self.files else None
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
