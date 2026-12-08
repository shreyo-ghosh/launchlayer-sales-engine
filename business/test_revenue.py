import unittest
from revenue import receipts
class RevenueTest(unittest.TestCase):
    def test_receipts(self):
        r=dict(receipt_id="synthetic-1",verified=True,evidence_sha256="a"*64,received_at="2026-12-08T10:00:00Z",currency="INR",amount="1000")
        self.assertEqual(receipts([r,r],True)["cash_by_currency"],{"INR":"1000"})
        self.assertIsNone(receipts([],False)["cash_by_currency"])
        with self.assertRaises(ValueError): receipts([r,dict(r,amount="2000")],True)
