import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "docs/friday-next/index.html"


class FridayDashboardTest(unittest.TestCase):
    def test_static_contract(self):
        html = PAGE.read_text()
        scripts = re.findall(r"<script>(.*?)</script>", html, re.S)
        self.assertEqual(len(scripts), 1)
        self.assertEqual(len(re.findall(r"<script\b", html)), 1)
        ids = re.findall(r'\bid="([^"]+)"', html)
        self.assertEqual(len(ids), len(set(ids)))
        for text in ("Meet the Avengers", "Mission control", "nickFuryPanel", "nick_fury_status", "executive_status", "executivePanel", "Sign in with Google"):
            self.assertIn(text, html)
        self.assertNotRegex(scripts[0], r"\.innerHTML\b|\.outerHTML\b|insertAdjacentHTML|document\.write|\beval\(")
        self.assertNotRegex(html, r"<script[^>]+src=|<link[^>]+href=\"https?:")
        config = json.loads((ROOT / "docs/friday-next/config.json").read_text())
        self.assertEqual(set(config), {"domain", "client_id", "endpoint", "redirect"})

    @unittest.skipUnless(shutil.which("node"), "node is required for the dashboard click-through")
    def test_click_through(self):
        result = subprocess.run(["node", str(ROOT / "tests/friday_dashboard.cjs")], cwd=ROOT, capture_output=True, text=True, timeout=300)
        self.assertEqual(result.returncode, 0, result.stdout[-6000:] + result.stderr[-2000:])
        self.assertRegex(result.stdout, r"\n(\d+)/\1 passed")


if __name__ == "__main__":
    unittest.main()
