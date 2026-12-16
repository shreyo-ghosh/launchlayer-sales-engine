import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock
import local_content_worker as w

def fixture():
    job={"schema":1,"day":"2026-12-22","task":"DRAFT_RECORDING_PACK",
         "source_stage_sha256":"a"*64,"cue_sha256":"b"*64,"publication_authorized":False,
         "template":{"episode":"ep02","title":"Listener failure","thumbnail":"PORT","hook":"What failed?","diagram":"loopback","shots":[],"narration":[],"acceptance":[],"lab_kind":"LOCAL_LISTENER"}}
    return {"state":"DRAFT_AVAILABLE","job":job,"job_sha256":w.digest(job),"publication_authorized":False}

def draft():
    return {"sections":[{"heading":"section "+str(i),"narration":" ".join(["explanation"]*180),"visual_cue":"Actual disposable lab capture"} for i in range(6)],
            "youtube_title":"Debug a local listener failure","youtube_description":"x"*150,"instagram_caption":"x"*60,"thumbnail_text":"PORT FAILED",
            "shorts":[{"hook":"Check the listener","narration":" ".join(["explain"]*35)} for _ in range(3)]}

class WorkerTests(unittest.TestCase):
    def test_no_token_no_network(self):
        call=Mock()
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(w.run_once(tmp,"",call)["state"],"AUTH_REQUIRED")
        call.assert_not_called()

    def test_integrity_tamper(self):
        f=fixture();f["job"]["template"]["episode"]="ep01"
        with self.assertRaises(ValueError):w.validate_job(f)

    def test_full_draft_and_duplicate_claim(self):
        import json
        call=Mock(side_effect=[fixture(),{"done":True,"message":{"content":json.dumps(draft())}},fixture()])
        with tempfile.TemporaryDirectory() as tmp:
            r=w.run_once(tmp,"test-token",call)
            self.assertEqual(r["state"],"DRAFT_REVIEW_REQUIRED")
            self.assertFalse(r["recording_authorized"])
            self.assertFalse(r["publication_authorized"])
            self.assertEqual(w.run_once(tmp,"test-token",call)["state"],"ALREADY_CLAIMED")
            self.assertTrue((Path(tmp)/r["job_sha256"]/"draft.json").is_file())
        self.assertEqual(call.call_count,3)
        self.assertEqual(call.call_args_list[1].args[0],w.OLLAMA)
        self.assertNotIn("test-token",str(call.call_args_list[1]))

    def test_invalid_draft_fails_closed(self):
        d=draft();d["sections"][0]["narration"]="short"
        with self.assertRaises(ValueError):w.validate_draft(d)
        call=Mock(side_effect=[fixture(),{"done":False},fixture()])
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(w.run_once(tmp,"test-token",call)["state"],"FAILED_REVIEW_REQUIRED")
            self.assertEqual(w.run_once(tmp,"test-token",call)["state"],"ALREADY_CLAIMED")
