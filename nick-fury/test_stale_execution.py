import unittest
from datetime import datetime,timedelta
import manager as m
class StaleTests(unittest.TestCase):
    def test_hold_stale_execution_without_dispatch(self):
        now=datetime.fromisoformat("2026-12-08T09:00:00+05:30")
        plan=m.make_plan(now,{})
        task=plan["tasks"][0]
        result={"assignment_id":task["assignment_id"],"producer":task["owner"],"stage":task["stage"],"status":"RUNNING"}
        reader=lambda day,stage:result if stage==task["stage"] else None
        m.advance(plan,now,reader)
        self.assertEqual(task["status"],"RUNNING")
        m.advance(plan,now+timedelta(minutes=61),reader)
        self.assertEqual(task["status"],"STALE_HOLD")
        self.assertTrue(task["overdue"])
        self.assertTrue(any(x["stage"]==task["stage"] for x in plan["escalations"]))
        m.advance(plan,now+timedelta(minutes=62),reader)
        self.assertEqual(task["status"],"STALE_HOLD")
