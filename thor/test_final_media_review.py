import copy
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import final_media_review as m


def review(packet):
    return {"media_sha256":packet["media_sha256"],"profile":packet["profile"],"reviewer":"THOR",
            "full_playback_reviewed":True,"critical_defects":{k:False for k in m.CRITICAL},
            "scores":dict(m.RUBRIC),"opening_scores":{k:4 for k in m.OPENING},
            "evidence":{k:[{"at_seconds":1,"note":"Fixture evidence for rubric validation only."}] for k in m.RUBRIC}}


class MediaReviewTests(unittest.TestCase):
    def setUp(self):
        self.packet={"media_sha256":"a"*64,"profile":"short","machine_pass":True,
                     "facts":{"duration_seconds":22}}

    def test_complete_checklist_is_never_publication_authority(self):
        r=m.assess(self.packet,review(self.packet))
        self.assertEqual(r["state"],"REVIEW_PACKET_READY")
        self.assertEqual(r["score"],100)
        self.assertFalse(r["publication_authorized"])
        self.assertFalse(r["reviewer_identity_verified"])

    def test_critical_defect_and_machine_failure_block(self):
        r=review(self.packet);r["critical_defects"]["fabricated_evidence"]=True
        self.assertEqual(m.assess(self.packet,r)["state"],"REVISE")
        p={**self.packet,"machine_pass":False}
        self.assertEqual(m.assess(p,review(p))["state"],"REVISE")

    def test_below_threshold_and_opening(self):
        r=review(self.packet);r["scores"]["visual_quality"]=9
        self.assertEqual(m.assess(self.packet,r)["score"],94)
        self.assertEqual(m.assess(self.packet,r)["state"],"REVISE")
        r=review(self.packet);r["opening_scores"]["specificity"]=1;r["scores"]["opening"]=17
        self.assertEqual(m.assess(self.packet,r)["score"],97)
        self.assertEqual(m.assess(self.packet,r)["state"],"REVISE")

    def test_high_aggregate_cannot_hide_weak_thumbnail_or_visuals(self):
        for dimension,value in (("title_thumbnail_alignment",8),("visual_quality",13)):
            r=review(self.packet);r["scores"][dimension]=value
            result=m.assess(self.packet,r)
            self.assertGreaterEqual(result["score"],95)
            self.assertEqual(result["state"],"REVISE")
            self.assertEqual(result["creative_floor_unmet"],[dimension])
            self.assertFalse(result["publication_authorized"])

    def test_mismatched_file_and_missing_evidence_rejected(self):
        for edit in (lambda r:r.update(media_sha256="b"*64),
                     lambda r:r.update(full_playback_reviewed=False),
                     lambda r:r["evidence"].pop("technical_accuracy"),
                     lambda r:r["evidence"]["opening"][0].update(at_seconds=4),
                     lambda r:r["scores"].update(opening=19),
                     lambda r:r["critical_defects"].update(fabricated_evidence="false")):
            r=review(self.packet);edit(r)
            with self.assertRaises(ValueError):m.assess(self.packet,r)

    def test_reel_profile_supports_up_to_90s_and_rejects_out_of_bounds(self):
        self.assertEqual(m.PROFILES["reel"],{"size":(1080,1920),"seconds":(15,90)})
        reel_packet={"media_sha256":"c"*64,"profile":"reel","machine_pass":True,"facts":{"duration_seconds":79.08}}
        res=m.assess(reel_packet,review(reel_packet))
        self.assertEqual(res["state"],"REVIEW_PACKET_READY")
        self.assertEqual(res["score"],100)
        self.assertFalse(res["publication_authorized"])

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),"offline media tools required")
    def test_actual_mp4_decode_and_machine_rejection(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"fixture.mp4"
            subprocess.run(["ffmpeg","-nostdin","-v","error","-f","lavfi","-i","color=c=black:s=320x240:r=25",
                            "-f","lavfi","-i","sine=frequency=440:sample_rate=48000","-t","3",
                            "-c:v","libx264","-threads","2","-c:a","aac","-ac","2",str(path)],
                           check=True,timeout=60,capture_output=True)
            p=m.inspect(path,"short")
            self.assertEqual(p["media_sha256"],m.sha(path))
            self.assertTrue(p["facts"]["decode_verified"])
            self.assertIsNotNone(p["facts"]["integrated_lufs"])
            self.assertIsNotNone(p["facts"]["true_peak_dbtp"])
            self.assertFalse(p["checks"]["resolution"])
            self.assertFalse(p["checks"]["duration"])
            self.assertFalse(p["machine_pass"])
            self.assertFalse(p["publication_authorized"])
            self.assertEqual(m.assess(p,review(p))["state"],"REVISE")
