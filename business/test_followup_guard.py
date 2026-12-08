import unittest
from types import SimpleNamespace
from followup_guard import suppression_clear
class FollowupGuardTest(unittest.TestCase):
    def test_suppression(self):
        clear=SimpleNamespace(get_item=lambda **kw:{})
        held=SimpleNamespace(get_item=lambda **kw:{"Item":{"state":"STOP"}})
        self.assertTrue(suppression_clear(clear,clear,"user#synthetic","buyer@example.com"))
        self.assertFalse(suppression_clear(held,clear,"user#synthetic","buyer@example.com"))
        self.assertFalse(suppression_clear(clear,held,"user#synthetic","buyer@example.com"))
