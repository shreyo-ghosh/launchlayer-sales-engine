"""Run R5 offline tests via the existing repository CI test discovery."""
import pathlib
import subprocess
import sys
import unittest

class R5BusinessTests(unittest.TestCase):
    def test_business_contracts_and_workstreams(self):
        root=pathlib.Path(__file__).resolve().parents[1]
        result=subprocess.run([sys.executable,"-m","unittest","discover","-s","business","-v"],cwd=root,capture_output=True,text=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
