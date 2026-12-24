import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import owner_voice_queue as q


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.incoming = self.root / "incoming"
        self.claims = self.root / "claims"
        self.job = self.incoming / "2026-12-25"
        self.job.mkdir(parents=True)
        self.claims.mkdir()
        self.model = self.root / "fixture.pt"
        self.model.write_bytes(b"fixture only")
        (self.job / "script.md").write_text("Verified fixture script.")
        (self.job / "lab.mp4").write_bytes(b"fixture footage")
        q.prepare(self.job, "short", "script.md", "lab.mp4", "recording.m4a")

    def voice(self):
        v = self.job / "recording.m4a"
        v.write_bytes(b"fixture recording")
        os.utime(v, (1, 1))
        return v

    def captions(self, voice, model, out, language):
        self.assertEqual(model, self.model)
        out.mkdir()
        s = out / "captions.srt"
        s.write_text("1\n00:00:01,000 --> 00:00:02,000\nTest fixture.\n", encoding="utf-8")
        d = {"schema": 1, "voiceover": q.entry(voice), "captions": q.entry(s),
             "duration_seconds": 20, "captions_verified": False, "publication_authorized": False}
        (out / "captions.json").write_text(json.dumps(d))

    def renderer(self, inbox, out):
        d, voice, footage, captions = q.render.load_ready(inbox)
        self.assertEqual(d["schema"], 2)
        self.assertEqual(d["script_sha256"], q.entry(self.job / "script.md")["sha256"])
        self.assertEqual(q.entry(voice), q.entry(self.job / "recording.m4a"))
        self.assertTrue(captions.is_file())
        return {"state": "RENDERED_REVIEW_REQUIRED", "job_id": "c" * 64,
                "media_sha256": "a" * 64, "publication_authorized": False}

    def run_job(self, caption_worker=None, renderer=None):
        with patch.object(q.render, "probe", return_value=20):
            return q.process(self.job, self.claims, self.model, "en",
                             now=lambda: 100, caption_worker=caption_worker or self.captions,
                             renderer=renderer or self.renderer)

    def test_waiting_no_claim(self):
        self.assertEqual(self.run_job()["state"], "WAITING_VOICEOVER")
        self.voice()
        self.model.unlink()
        self.assertEqual(self.run_job()["state"], "WAITING_LOCAL_WHISPER_MODEL")
        self.assertEqual(list(self.claims.iterdir()), [])

    def test_recent_audio_held(self):
        v = self.voice()
        os.utime(v, (95, 95))
        self.assertEqual(self.run_job()["state"], "WAITING_STABLE_VOICEOVER")
        self.assertEqual(list(self.claims.iterdir()), [])

    def test_exact_chain_and_no_replay(self):
        self.voice()
        r = self.run_job()
        self.assertEqual(r["state"], "RENDERED_REVIEW_REQUIRED")
        self.assertFalse(r["publication_authorized"])
        self.assertEqual(r["media_sha256"], "a" * 64)
        status = json.loads((self.claims / r["job_id"] / "status.json").read_text())
        self.assertTrue(status["independent_review_required"])
        self.assertFalse(status["captions_verified"])
        self.assertEqual(self.run_job()["state"], "ALREADY_CLAIMED")
        self.assertEqual(len(list(self.claims.iterdir())), 1)

    def test_wrong_caption_fingerprint_blocks_renderer(self):
        self.voice()
        def bad(voice, model, out, language):
            self.captions(voice, model, out, language)
            p = out / "captions.json"
            d = json.loads(p.read_text())
            d["voiceover"]["sha256"] = "0" * 64
            p.write_text(json.dumps(d))
        def forbidden(*args):
            self.fail("renderer invoked on mismatched captions")
        self.assertEqual(self.run_job(bad, forbidden)["state"], "FAILED_REVIEW_REQUIRED")
        self.assertEqual(self.run_job()["state"], "ALREADY_CLAIMED")

    def test_changed_footage_rejected_before_claim(self):
        self.voice()
        (self.job / "lab.mp4").write_bytes(b"changed")
        with self.assertRaises(ValueError):
            self.run_job()
        self.assertEqual(list(self.claims.iterdir()), [])

    def test_changed_voice_requires_new_claim(self):
        v = self.voice()
        one = self.run_job()
        v.write_bytes(b"new test recording")
        os.utime(v, (1, 1))
        two = self.run_job()
        self.assertNotEqual(one["job_id"], two["job_id"])
        self.assertEqual(two["state"], "RENDERED_REVIEW_REQUIRED")

    def test_producer_cannot_overwrite_existing_request(self):
        with self.assertRaises(ValueError):
            q.prepare(self.job, "short", "script.md", "lab.mp4", "recording.m4a")

    def test_queue_bound_and_nested_directory_fail_closed(self):
        for i in range(7):
            (self.incoming / str(i)).mkdir()
        self.assertEqual(q.tick(self.incoming, self.claims, self.model)["state"], "QUEUE_LIMIT_EXCEEDED")
        with self.assertRaises(ValueError):
            q.tick(self.incoming, self.job, self.model)


if __name__ == "__main__":
    unittest.main()
