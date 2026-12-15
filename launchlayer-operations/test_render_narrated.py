import json
import shutil
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
import render_narrated as r

D={"channel":"YouTube","cards":["Review deployment settings","Check workload ownership","Compare recent changes","Document safe next steps"],"narration":["Review the deployment settings before making changes.","Check who owns the workload and its configuration.","Compare the recent changes with the previous release.","Document the safe next steps for your team."]}
class NarrationTests(unittest.TestCase):
    def test_failed_technical_review_blocks_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            source=Path(tmp)/"draft.json"
            source.write_text(json.dumps(D))
            with patch.object(r.sys,"argv",["render",str(source),tmp]), \
                 patch.object(r,"render",return_value={"state":"REVISE"}), \
                 patch("builtins.print"), self.assertRaises(SystemExit) as error:
                r.main()
            self.assertEqual(error.exception.code,2)

    def test_invalid_scenes(self):
        for d in ({**D,"channel":"LinkedIn"},{**D,"cards":["one"]},{**D,"narration":["short"]*4}):
            with self.assertRaises(ValueError):r.validate(d)
    @unittest.skipUnless(all(shutil.which(x) for x in ("ffmpeg","ffprobe","espeak-ng")),"offline media tools required")
    def test_actual_narrated_mp4(self):
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp)/"private"
            result=r.render(D,out)
            self.assertEqual(result["state"],"RENDERED_REVIEW_REQUIRED")
            self.assertFalse(result["publication_authorized"])
            self.assertEqual(result["draft_sha256"],r.digest(D))
            self.assertEqual(result["media_sha256"],r.sha(out/"video.mp4"))
            packet=result["technical_review"]
            self.assertEqual(packet["media_sha256"],result["media_sha256"])
            self.assertEqual(packet["profile"],"short")
            self.assertTrue(packet["machine_pass"],packet)
            self.assertFalse(packet["publication_authorized"])
            self.assertEqual(packet["state"],"HUMAN_REVIEW_REQUIRED")
            self.assertEqual(r.probe(out/"video.mp4")["audio"],"aac")
            self.assertTrue(result["format"]["decode_verified"])
            self.assertGreaterEqual(result["format"]["mean_audio_db"],-50)
            self.assertEqual(set(p.name for p in out.iterdir()),{"video.mp4","manifest.json"})
