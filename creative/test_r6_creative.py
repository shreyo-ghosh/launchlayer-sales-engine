import unittest
from unittest.mock import patch
from pathlib import Path
from tempfile import TemporaryDirectory
from hashlib import sha256
from r6_preview import lab,scenes,frame
from r6_gate import assess,WEIGHTS,HARD
class CreativeTest(unittest.TestCase):
    def test_real_local_lab(self):
        e=lab();self.assertEqual([e[k]["status"] for k in ("health","failed","recovered")],[200,503,200])
        for i,s in enumerate(scenes(e)):
            self.assertNotEqual(frame(s,i,False).tobytes(),frame(s,i,True).tobytes())
    def test_quality_blocks(self):
        with TemporaryDirectory() as d:
            p=Path(d)/"video.mp4";p.write_bytes(b"preview");h=sha256(p.read_bytes()).hexdigest()
            facts={"duration_seconds":30,"mean_audio_db":-18}
            m={"video_sha256":h,"voice_mode":"SYNTHETIC_PREVIEW","format":facts}
            with patch("r6_gate.probe",return_value=facts):
                self.assertEqual(assess(p,m,{"video_sha256":h})["state"],"HOLD_SYNTHETIC_PREVIEW")
                with self.assertRaises(ValueError):assess(p,m,{"video_sha256":"wrong"})
                m["voice_mode"]="OWNER_SUPPLIED_UNVERIFIED"
                r={"video_sha256":h,**{k:True for k in HARD},"scores":WEIGHTS,"reviewer":"synthetic reviewer","notes":"Synthetic review fixture, not a real approval."}
                self.assertFalse(assess(p,m,r)["publication_authorized"])
                self.assertEqual(assess(p,m,dict(r,watched_exact_video=False))["state"],"HOLD_HARD_GATE")
