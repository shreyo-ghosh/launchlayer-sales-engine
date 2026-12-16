import unittest
from test_hawkeye_native_campaign import Table, asset, NOW
import hawkeye as h


class ObservationTests(unittest.TestCase):
    def test_safe_daily_projection(self):
        t=Table()
        out=h.record_native_observation(t,NOW,{"status":"OBSERVED","counts":{"RECEIPT_RECORDED":1},
             "budget_fresh":True,"slots":[{"fingerprint":asset()["fingerprint"],"secret":"never exported"}]},True)
        self.assertEqual(len(t.rows),1)
        self.assertFalse(out["provider_readback_verified"])
        self.assertNotIn("slots",out)
        self.assertNotIn("secret",str(t.rows))
        self.assertTrue(out["legacy_disabled"])
