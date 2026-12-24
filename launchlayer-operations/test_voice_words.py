"""Regression: a real subprocess must keep native diagnostics off JSON stdout."""
import json
import subprocess
import sys
import unittest
from pathlib import Path


class VoiceProtocolTests(unittest.TestCase):
    def run_child(self, source):
        return subprocess.run([sys.executable, "-B", "-c", source],
                              cwd=Path(__file__).resolve().parent,
                              capture_output=True, text=True, check=False)

    def test_native_and_python_logs_go_to_stderr(self):
        child = self.run_child(
            "import os, voice_words\n"
            "def fake():\n"
            " os.write(1,b'native log\\n')\n"
            " print('python log',flush=True)\n"
            " return [[0.0,0.5,' fixture']]\n"
            "voice_words.emit_words(fake)\n"
            "os.write(1,b'late native log\\n')\n"
        )
        self.assertEqual(child.returncode, 0, child.stderr)
        self.assertEqual(json.loads(child.stdout), [[0.0, 0.5, " fixture"]])
        for text in ("native log", "python log", "late native log"):
            self.assertIn(text, child.stderr)
            self.assertNotIn(text, child.stdout)

    def test_failed_recognition_does_not_emit_valid_json(self):
        child = self.run_child(
            "import voice_words\n"
            "def bad():\n"
            " raise ValueError('fixture failure')\n"
            "voice_words.emit_words(bad)\n"
        )
        self.assertNotEqual(child.returncode, 0)
        self.assertEqual(child.stdout, "")
        self.assertIn("ValueError", child.stderr)


if __name__ == "__main__":
    unittest.main()
