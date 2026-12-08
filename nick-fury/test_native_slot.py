import unittest
from datetime import datetime
import manager as m
class NativeSlotTests(unittest.TestCase):
    def test_slot_tolerance(self):
        for t,expected in (("08:00:00","08:00"),("08:04:59","08:00"),("08:05:01",None),("07:59:59",None),("19:02:00","19:00")):
            self.assertEqual(m.native_sales_slot(datetime.fromisoformat("2026-12-08T"+t+"+05:30")),expected)
