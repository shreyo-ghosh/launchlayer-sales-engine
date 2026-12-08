import unittest
from sales_review import review_precheck
class ReviewTest(unittest.TestCase):
    def test_never_authorizes(self):
        r=dict(permission="EXPLICIT_EMAIL_PERMISSION",suppression_clear=True,mailbox_complete=True,recipient_lock_clear=True,approved_hash="a"*64,authorized_hash="a"*64,payload_hash="a"*64,authorized_at="2026-12-08T10:00:00Z")
        self.assertEqual(review_precheck(r,"2026-12-08T11:00:00Z")["state"],"REQUIRES_LIVE_GATE")
        self.assertFalse(review_precheck(r,"2026-12-08T11:00:00Z")["send_authorized"])
        self.assertEqual(review_precheck(dict(r,suppression_clear=False),"2026-12-08T11:00:00Z")["state"],"HELD")
