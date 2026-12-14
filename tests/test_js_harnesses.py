import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class JsHarnessTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "node runtime unavailable")
    def test_behavioral_js_harnesses(self):
        for rel in ("tests/voice.cjs", "tests/hands-free.cjs", "tests/device-session.cjs", "tests/friday-release.cjs"):
            with self.subTest(harness=rel):
                res = subprocess.run(
                    ["node", str(ROOT / rel)],
                    cwd=str(ROOT),
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(res.returncode, 0, msg=f"{rel} failed:\n{res.stdout}\n{res.stderr}")


if __name__ == "__main__":
    unittest.main()
