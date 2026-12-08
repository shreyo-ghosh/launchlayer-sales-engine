import unittest
from revenue_report import pipeline
class PipelineTest(unittest.TestCase):
    def test_missing_and_mixed_currency(self):
        rows=[{"stage":"WON","amount":"10.50","currency":"USD"},{"stage":"WON","amount":None,"currency":"INR"},{"stage":"QUALIFIED","amount":"1000","currency":"INR"}]
        r=pipeline({"deals":dict(enumerate(rows))})
        self.assertEqual(r["WON"],{"count":2,"known_value":{"USD":"10.50"},"missing_value":1})
        self.assertEqual(r["QUALIFIED"]["known_value"],{"INR":"1000"})
