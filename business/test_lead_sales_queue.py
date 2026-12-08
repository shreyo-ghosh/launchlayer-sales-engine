import unittest
from datetime import datetime,timezone
from lead_sales_queue import queue
class LeadSalesQueueTest(unittest.TestCase):
    def test_never_infers_permission(self):
        r={"a":{"domain":"example.com","score":99,"observed_at":"2026-12-08T10:00:00Z","permission":"UNKNOWN","state":"REVIEW_REQUIRED","next_action":"REVIEW_EVIDENCE"}}
        result=queue(r,datetime(2026,12,8,12,tzinfo=timezone.utc))
        self.assertFalse(result[0]["send_authorized"])
