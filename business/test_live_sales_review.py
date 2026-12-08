import unittest
from unittest.mock import patch
import live_sales_review as r
class LiveSalesReviewTest(unittest.TestCase):
    def test_approval_failure_holds(self):
        with patch.object(r.d,"approved_review",side_effect=PermissionError):
            result=r.check(None,None,None,None,"synthetic","a"*64)
        self.assertEqual(result["state"],"HELD")
        self.assertFalse(result["send_authorized"])
        self.assertEqual(result["writes"],0)
