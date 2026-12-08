import unittest
from contracts import aware, money, observed_count, lead_score, evidence_hash
class ContractsTest(unittest.TestCase):
    def test_unknown(self):
        self.assertIsNone(observed_count("UNAVAILABLE",None))
        self.assertEqual(observed_count("OBSERVED",0),0)
        with self.assertRaises(ValueError): observed_count("PARTIAL",0)
    def test_bounds(self):
        self.assertEqual(lead_score(30,30,15,15,10),100)
        for v in (31,True,-1):
            with self.assertRaises(ValueError): lead_score(v,0,0,0,0)
    def test_money(self):
        self.assertIsNone(money(None))
        self.assertEqual(str(money("120.50")),"120.50")
        for v in (float("nan"),"NaN","-1","1e3"):
            with self.assertRaises(ValueError): money(v)
    def test_evidence(self):
        self.assertEqual(evidence_hash("a"*64),"a"*64)
        with self.assertRaises(ValueError): aware("2026-12-08T10:00:00")
        aware("2026-12-08T10:00:00+05:30")
