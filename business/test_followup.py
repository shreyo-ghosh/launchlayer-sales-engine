import unittest
from followup import next_review
class FollowupTest(unittest.TestCase):
    def test_stop_and_due(self):
        args=dict(thread_verified=True,mailbox_complete=True,reply_seen=False,opted_out=False,permission_current=True)
        r=next_review("2026-12-01T10:00:00Z","2026-12-08T10:00:00Z",0,**args)
        self.assertEqual(r["state"],"REVIEW_DUE")
        self.assertFalse(r["send_authorized"])
        self.assertEqual(next_review("2026-12-01T10:00:00Z","2026-12-08T10:00:00Z",0,**dict(args,reply_seen=True))["state"],"STOP_OR_HOLD")
