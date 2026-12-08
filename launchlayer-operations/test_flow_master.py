import unittest
import tempfile
from pathlib import Path
import flow_master as f

class FlowMasterTests(unittest.TestCase):
    def test_gate(self):
        info={"width":1080,"height":1920,"fps":"30/1","video_codec":"h264","audio_codec":"aac","sample_rate":48000,"channels":2,"pixel_format":"yuv420p"}
        audio={"input_i":-14,"input_tp":-1.5}
        self.assertTrue(f.valid(info,audio))
        for change in ({"width":720},{"fps":"24/1"},{"channels":1}):
            self.assertFalse(f.valid(dict(info,**change),audio))
        self.assertFalse(f.valid(info,dict(audio,input_tp=0)))
        self.assertFalse(f.valid(info,dict(audio,input_i=-18)))

    def test_no_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"existing.mp4"
            p.write_bytes(b"keep")
            with self.assertRaises(ValueError):
                f.finish(p,p)
            self.assertEqual(p.read_bytes(),b"keep")

if __name__=="__main__":
    unittest.main()
