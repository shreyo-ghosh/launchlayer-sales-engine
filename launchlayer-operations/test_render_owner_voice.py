import json
import shutil
import tempfile
import unittest
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch
import render_owner_voice as r

class OwnerVoiceTests(unittest.TestCase):
    def fixture(self,tmp):
        inbox=Path(tmp)/"in";out=Path(tmp)/"out";inbox.mkdir();out.mkdir()
        voice=inbox/"owner.wav";footage=inbox/"lab.mp4"
        voice.write_bytes(b"test voice");footage.write_bytes(b"test footage")
        d={"schema":1,"profile":"short","script_sha256":"a"*64,
           "voiceover":{"file":voice.name,"sha256":r.thor.sha(voice)},
           "footage":{"file":footage.name,"sha256":r.thor.sha(footage)}}
        (inbox/"ready.json").write_text(json.dumps(d))
        return inbox,out,d

    def caption_fixture(self,inbox,d,content="1\n00:00:01,000 --> 00:00:03,000\nCheck the service endpoint.\n"):
        p=inbox/"owner.srt";p.write_text(content,encoding="utf-8")
        d.update(schema=2,captions={"file":p.name,"sha256":r.thor.sha(p)})
        (inbox/"ready.json").write_text(json.dumps(d))
        return p

    def test_two_pass_audio_filter_preserves_target_and_uses_measurements(self):
        measured={"input_i":"-21.88","input_tp":"-0.58","input_lra":"2.20",
                  "input_thresh":"-32.49","target_offset":"3.18"}
        with patch.object(r.thor,"run",return_value=SimpleNamespace(stderr=json.dumps(measured))) as ff:
            af=r.audio_filter(Path("owner.wav"))
        self.assertIn("loudnorm=I=-14:TP=-2.5:LRA=11",af)
        self.assertIn("measured_I=-21.88",af)
        self.assertIn("offset=3.18:linear=true",af)
        self.assertIn("owner.wav",ff.call_args.args[0])

    def test_two_pass_audio_filter_rejects_nonfinite_or_missing_values(self):
        for stderr in ("",json.dumps({"input_i":"-inf","input_tp":"-inf","input_lra":"0","input_thresh":"-70","target_offset":"inf"})):
            with patch.object(r.thor,"run",return_value=SimpleNamespace(stderr=stderr)):
                with self.assertRaises(ValueError):
                    r.audio_filter(Path("owner.wav"))

    def test_caption_layout_reserves_space_without_cropping_source(self):
        short = r.video_filter("short", captioned=True)
        self.assertIn("scale=1080:1520:", short)
        self.assertIn("pad=1080:1920:(ow-iw)/2:(1520-ih)/2:color=0x0B1119", short)
        self.assertIn("FontSize=7,Alignment=2,MarginV=28", short)
        long = r.video_filter("flagship", captioned=True)
        self.assertIn("scale=1920:860:", long)
        self.assertIn("FontSize=10", long)
        self.assertNotIn("subtitles=", r.video_filter("short", captioned=False))
        self.assertNotIn("crop=", short)

    def test_invalid_caption_cues_rejected_before_claim(self):
        for content in ("1\n00:00:03,000 --> 00:00:01,000\nReversed",
                        "1\n00:00:01,000 --> 00:00:03,000\n"+"X"*43,
                        "1\n00:00:01,000 --> 00:00:03,000\n{bad markup}"):
            with tempfile.TemporaryDirectory() as tmp:
                inbox,out,d=self.fixture(tmp);self.caption_fixture(inbox,d,content)
                with self.assertRaises(ValueError):r.process_once(inbox,out)
                self.assertEqual(list(out.iterdir()),[])

    def test_caption_past_narration_fails_without_render(self):
        with tempfile.TemporaryDirectory() as tmp:
            inbox,out,d=self.fixture(tmp)
            self.caption_fixture(inbox,d,"1\n00:00:01,000 --> 00:00:21,000\nCheck the endpoint.")
            with patch.object(r,"probe",side_effect=[20,22]),patch.object(r,"render_captioned") as ff:
                result=r.process_once(inbox,out)
                self.assertEqual(result["state"],"FAILED_REVIEW_REQUIRED")
                ff.assert_not_called()

    def test_wait_and_bad_digest_no_claim(self):
        with tempfile.TemporaryDirectory() as tmp:
            inbox,out,d=self.fixture(tmp)
            (inbox/"ready.json").unlink()
            self.assertEqual(r.process_once(inbox,out)["state"],"WAITING_VOICEOVER")
            d["voiceover"]["sha256"]="b"*64
            (inbox/"ready.json").write_text(json.dumps(d))
            with self.assertRaises(ValueError):r.process_once(inbox,out)
            self.assertEqual(list(out.iterdir()),[])

    def test_reject_path_escape(self):
        with tempfile.TemporaryDirectory() as tmp:
            inbox,out,d=self.fixture(tmp);d["voiceover"]["file"]="../owner.wav"
            (inbox/"ready.json").write_text(json.dumps(d))
            with self.assertRaises(ValueError):r.process_once(inbox,out)

    def test_failed_or_uncertain_claim_not_replayed(self):
        with tempfile.TemporaryDirectory() as tmp:
            inbox,out,d=self.fixture(tmp)
            with patch.object(r,"probe",side_effect=[20,10]) as p:
                first=r.process_once(inbox,out)
                self.assertEqual(first["state"],"FAILED_REVIEW_REQUIRED")
                self.assertEqual(r.process_once(inbox,out)["state"],"ALREADY_CLAIMED")
                self.assertEqual(p.call_count,2)
            self.assertFalse(first["publication_authorized"])

    def test_mapping_uses_recorded_audio_not_tts(self):
        with tempfile.TemporaryDirectory() as tmp:
            inbox,out,d=self.fixture(tmp)
            with patch.object(r,"probe",side_effect=[20,21]),patch.object(r,"audio_filter",return_value="loudnorm=I=-14:TP=-2.5:LRA=11"),patch.object(r.thor,"run") as ff,patch.object(r.thor,"inspect",return_value={"machine_pass":True,"media_sha256":"b"*64}) as inspect:
                first=r.process_once(inbox,out)
                args=ff.call_args.args[0]
                self.assertIn(str(inbox/"owner.wav"),args)
                self.assertIn("1:a:0",args)
                self.assertNotIn("espeak-ng",args)
                self.assertEqual(first["state"],"RENDERED_REVIEW_REQUIRED")
                self.assertFalse(first["publication_authorized"])
                self.assertFalse(first["speaker_identity_verified"])
                self.assertFalse(first["captions_verified"])
                inspect.assert_called_once()

    @unittest.skipUnless(all(shutil.which(x) for x in ("ffmpeg","ffprobe")),"offline tools required")
    def test_actual_mp4_from_test_audio_and_footage(self):
        # Synthetic fixtures are explicitly not owner narration or publishable footage.
        with tempfile.TemporaryDirectory() as tmp:
            inbox,out,d=self.fixture(tmp)
            voice=inbox/"owner.wav";visual=inbox/"lab.mp4"
            r.thor.run(["ffmpeg","-y","-v","error","-f","lavfi","-i","sine=frequency=440:sample_rate=48000","-t","16",str(voice)])
            r.thor.run(["ffmpeg","-y","-v","error","-f","lavfi","-i","color=c=blue:s=360x640:r=25","-t","16.5","-c:v","libx264","-threads","2",str(visual)])
            d["voiceover"]["sha256"]=r.thor.sha(voice);d["footage"]["sha256"]=r.thor.sha(visual)
            (inbox/"ready.json").write_text(json.dumps(d))
            self.caption_fixture(inbox,d)
            result=r.process_once(inbox,out)
            self.assertIn(result["state"],("RENDERED_REVIEW_REQUIRED","REVISE"),result)
            self.assertTrue(result["captions_burned_in"])
            self.assertFalse(result["captions_verified"])
            self.assertEqual(result["caption_input_sha256"],d["captions"]["sha256"])
            self.assertEqual(result["media_sha256"],r.thor.sha(out/result["job_id"]/"video.mp4"))
            self.assertTrue(result["technical_review"]["facts"]["decode_verified"])
            self.assertFalse(result["publication_authorized"])

