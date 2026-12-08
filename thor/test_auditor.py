import copy
import json
import unittest
from pathlib import Path
import auditor

class ThorTests(unittest.TestCase):
    def setUp(self):
        self.root=auditor.ROOT
        self.register=json.loads((self.root/"thor/findings.json").read_text())
    def test_gate_does_not_grant_operational_approval(self):
        result=auditor.evaluate(self.root,"a"*40)
        self.assertEqual(result["engineering_gate"],"PASS")
        self.assertEqual(result["operational_approval"],"WITHHELD")
        self.assertEqual(result["critical_open"],10)
        self.assertEqual(result["findings_open"],34)
    def test_missing_or_closed_finding_rejected(self):
        for edit in ("remove","close","downgrade"):
            d=copy.deepcopy(self.register)
            if edit=="remove":d["findings"].pop()
            elif edit=="close":d["findings"][0]["state"]="CLOSED"
            else:d["findings"][0]["severity"]="high"
            with self.assertRaises(ValueError):auditor.validate_register(d)
    def test_release_binding(self):
        with self.assertRaises(ValueError):auditor.evaluate(self.root,"main")
