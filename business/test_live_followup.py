import unittest
from types import SimpleNamespace
from live_followup import thread_evidence
class ThreadReviewTest(unittest.TestCase):
    def test_reply_or_alias_holds(self):
        m=SimpleNamespace(identity=lambda:None,headers={},request=lambda *a:{"id":"t","messages":[{},{}]})
        self.assertFalse(thread_evidence(m,"t","m","buyer@example.com"))
