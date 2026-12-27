import json
import unittest
from datetime import timedelta
import manager as m
import hawkeye as h
from test_hawkeye_native_campaign import Table, asset, NOW


class ScheduleTests(unittest.TestCase):
    def test_existing_cadence_and_grace(self):
        start=NOW.replace(hour=6,minute=30)
        first=m.schedule_observation(None,start)
        self.assertEqual(first["expected_count"],29)
        self.assertEqual(list(first["observed"]),["06:30"])
        second=m.schedule_observation(first,start+timedelta(minutes=35))
        self.assertEqual(second["missed_or_unobserved"],["07:00"])
        self.assertEqual(second["recovery"],"RECONCILE_ONLY")
        self.assertFalse(second["completion_verified"])

    def test_research_tick_and_day_reset(self):
        start=NOW.replace(hour=7,minute=15)
        first=m.schedule_observation(None,start)
        self.assertIn("07:15",first["observed"])
        second=m.schedule_observation(first,start+timedelta(days=1))
        self.assertNotEqual(first["day"],second["day"])
        self.assertEqual(len(second["observed"]),1)


class CampaignObservationTests(unittest.TestCase):
    def staged(self):
        t=Table(); a=asset()
        h.stage_native_campaign(t,NOW.date().isoformat(),NOW-timedelta(minutes=30),[a],h.digest([a]))
        return t,a

    def test_not_staged_and_elapsed_do_not_write(self):
        self.assertEqual(h.native_campaign_status(Table(),NOW)["status"],"NOT_STAGED")
        t,a=self.staged(); before=json.dumps(t.rows,sort_keys=True)
        for offset,state in [(-1,"FUTURE"),(0,"DUE_UNCONFIRMED"),(30,"MISSED_OR_UNCONFIRMED")]:
            out=h.native_campaign_status(t,NOW+timedelta(minutes=offset))
            self.assertEqual(out["slots"][0]["state"],state)
            self.assertFalse(out["publication_authorized"])
        self.assertEqual(before,json.dumps(t.rows,sort_keys=True))

    def test_recorded_receipt_not_fresh_readback(self):
        t,a=self.staged()
        pk="nickfury#autonomy#published-fp-v1#"+a["fingerprint"]
        t.put_item({"pk":pk,"channel":"YouTube","status":"PUBLISHED","provider_post_id":"example1234"})
        out=h.native_campaign_status(t,NOW+timedelta(days=1))["slots"][0]
        self.assertEqual(out["state"],"RECEIPT_RECORDED")
        self.assertFalse(out["provider_readback_verified"])
        t.rows[pk]["status"]="UNCERTAIN"
        self.assertEqual(h.native_campaign_status(t,NOW)["slots"][0]["state"],"RECONCILIATION_REQUIRED")

    def test_corrupt_campaign_rejected(self):
        t,a=self.staged()
        data=json.loads(t.rows[h.NATIVE_CAMPAIGN_KEY]["data"])
        data["assets_sha256"]="0"*64
        t.rows[h.NATIVE_CAMPAIGN_KEY]["data"]=json.dumps(data)
        with self.assertRaises(ValueError):
            h.native_campaign_status(t,NOW)


if __name__=="__main__":
    unittest.main()
