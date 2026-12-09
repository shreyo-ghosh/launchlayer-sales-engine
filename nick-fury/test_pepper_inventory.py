import unittest
import json
from datetime import datetime,timedelta
import hawkeye
import manager

NOW=datetime(2026,12,9,12,tzinfo=manager.IST)

def post(n,ch,state="scheduled",due=None,group_state=None):
    return {"postGroupId":f"{n:024x}","status":group_state or state,
            "scheduledTime":(due or NOW+timedelta(days=2)).isoformat(),
            "platforms":[{"platformId":hawkeye.PAGES[ch],"platform":ch.lower(),"status":state}]}

def snapshot(posts,**pagination):
    return {"posts":posts,"pagination":{"page":1,"hasNextPage":False,"totalItems":len(posts),**pagination}}

class Table:
    def __init__(self,report):self.report=report
    def get_item(self,**kw):return {"Item":{"data":json.dumps(self.report)}}

class InventoryTests(unittest.TestCase):
    def read(self,posts,**kwargs):return hawkeye.queue_inventory(lambda path:snapshot(posts,**kwargs),NOW)
    def test_future_slots_and_drafts_separate(self):
        r=self.read([post(1,"LinkedIn"),post(2,"YouTube","draft"),post(3,"Instagram","failed")])["channels"]
        self.assertEqual(r["LinkedIn"]["scheduled_7d"],1)
        self.assertEqual(r["YouTube"]["drafts"],1)
        self.assertEqual(r["YouTube"]["scheduled_7d"],0)
        self.assertEqual(r["Instagram"]["failed"],1)
    def test_overdue_and_processing_uncertain(self):
        r=self.read([post(1,"LinkedIn",due=NOW-timedelta(minutes=1)),
                     post(2,"Instagram","processing",group_state="scheduled")])["channels"]
        self.assertEqual(r["LinkedIn"]["uncertain"],1)
        self.assertEqual(r["Instagram"]["uncertain"],1)
    def test_pagination_fails_closed(self):
        with self.assertRaises(ValueError):self.read([],hasNextPage=True)
        with self.assertRaises(ValueError):self.read([],totalItems=1)
    def test_duplicate_group_rejected(self):
        with self.assertRaises(ValueError):self.read([post(1,"LinkedIn"),post(1,"YouTube")])
    def test_foreign_profile_excluded(self):
        p=post(1,"LinkedIn");p["platforms"][0]["platformId"]="linkedin-other"
        self.assertEqual(self.read([p])["channels"]["LinkedIn"]["scheduled_7d"],0)
    def test_wrong_platform_rejected(self):
        p=post(1,"LinkedIn");p["platforms"][0]["platform"]="youtube"
        with self.assertRaises(ValueError):self.read([p])
    def test_beyond_horizon_not_counted(self):
        r=self.read([post(1,"YouTube",due=NOW+timedelta(days=8))])["channels"]["YouTube"]
        self.assertEqual(r["scheduled_7d"],0)
        self.assertIsNotNone(r["next_scheduled"])
    def test_manager_refill_and_unknown_reserve(self):
        report={"day":NOW.date().isoformat(),"status":"CHECKED","observed_at":NOW.isoformat(),
                "channels":{},"queue":self.read([post(1,"LinkedIn")])}
        r=manager.pepper_runtime_report(Table(report),{"tasks":[]},NOW)
        self.assertTrue(r["provider_queue_observed"])
        self.assertFalse(r["inventory_complete"])
        self.assertFalse(r["publication_authorized"])
        self.assertEqual(r["channels"]["LinkedIn"]["scheduled_7d"],1)
        self.assertIsNone(r["channels"]["LinkedIn"]["approved_buffer_days"])
        self.assertIn("REFILL_EMPTY_PROVIDER_QUEUE",r["channels"]["YouTube"]["work_requests"])
        self.assertNotIn("REFILL_EMPTY_PROVIDER_QUEUE",r["channels"]["LinkedIn"]["work_requests"])
    def test_stale_queue_unknown_not_zero(self):
        report={"day":NOW.date().isoformat(),"status":"CHECKED","observed_at":NOW.isoformat(),
                "channels":{},"queue":self.read([])}
        report["queue"]["observed_at"]=(NOW-timedelta(hours=7)).isoformat()
        r=manager.pepper_runtime_report(Table(report),{"tasks":[]},NOW)
        self.assertFalse(r["provider_queue_observed"])
        self.assertIsNone(r["channels"]["LinkedIn"]["scheduled_7d"])
    def test_uncertain_independent(self):
        report={"day":NOW.date().isoformat(),"status":"CHECKED","observed_at":NOW.isoformat(),
                "channels":{},"queue":self.read([post(1,"Instagram","processing",group_state="scheduled")])}
        r=manager.pepper_runtime_report(Table(report),{"tasks":[]},NOW)["channels"]
        self.assertIn("RECONCILE_UNCERTAIN_DELIVERY",r["Instagram"]["work_requests"])
        self.assertNotIn("RECONCILE_UNCERTAIN_DELIVERY",r["YouTube"]["work_requests"])

if __name__=="__main__":unittest.main()
