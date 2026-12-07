import json
import unittest
from datetime import datetime
from unittest.mock import patch
import manager as m
import black_widow as b
import doctor_strange as d
from test_black_widow import Table,search,NOW,DONE,DAY

START=datetime.fromisoformat(DAY+"T08:00:00+05:30")
END=datetime.fromisoformat(DAY+"T08:01:00+05:30")

def setup():
    table=Table()
    b.run(table,DAY,NOW,lambda now:b.research(now,search,lambda *a:[],lambda *a:[]),lambda:DONE)
    plan=json.loads(table.rows[m.key_for(DAY)]["data"])
    m.advance(plan,START,lambda day,stage:m.read_result(table,day,stage))
    table.rows[m.key_for(DAY)]["data"]=json.dumps(plan)
    return table,plan

class StrategyTests(unittest.TestCase):
    def test_real_contract_handoff(self):
        table,plan=setup()
        self.assertEqual(d.run(table,DAY,START,lambda:END)["status"],"COMPLETE")
        self.assertEqual(d.run(table,DAY,START,lambda:END)["status"],"ALREADY_CLAIMED")
        m.advance(plan,END,lambda day,stage:m.read_result(table,day,stage))
        self.assertEqual(plan["tasks"][1]["status"],"COMPLETE")
        brief=plan["tasks"][1]["result"]["brief"]
        self.assertEqual(brief["selected_signal"]["topic"],"Terraform")
        self.assertEqual(brief["measurement"]["baseline"],None)
        self.assertIn("Infrastructure-as-code",brief["offer"])
        self.assertEqual(set(brief["channels"]),{"LinkedIn","Instagram","YouTube"})
        m.advance(plan,datetime.fromisoformat(DAY+"T08:30:00+05:30"),lambda day,stage:m.read_result(table,day,stage))
        self.assertEqual(plan["tasks"][2]["status"],"ASSIGNED")
    def test_missing_assignment(self):
        table=Table()
        self.assertEqual(d.run(table,DAY,NOW)["status"],"NO_ASSIGNMENT")
    def test_research_tampering_blocks(self):
        table,plan=setup()
        plan["tasks"][0]["result"]["report"]["discussions"][0]["title"]="tampered"
        table.rows[m.key_for(DAY)]["data"]=json.dumps(plan)
        self.assertEqual(d.run(table,DAY,START,lambda:END)["status"],"BLOCKED")
    def test_strategy_tampering_rejected(self):
        table,plan=setup()
        d.run(table,DAY,START,lambda:END)
        key="nickfury#result#"+DAY+"#strategy"
        result=json.loads(table.rows[key]["data"])
        result["brief"]["selected_signal"]["title"]="invented"
        # Even recomputing the fingerprints cannot substitute research evidence.
        result["evidence"]["brief_sha256"]=m.digest(result["brief"])
        result["evidence_sha256"]=m.digest(result["evidence"])
        table.rows[key]["data"]=json.dumps(result)
        m.advance(plan,END,lambda day,stage:m.read_result(table,day,stage))
        self.assertEqual(plan["tasks"][1]["status"],"EVIDENCE_REJECTED")
    def test_stale_research(self):
        table,plan=setup()
        with self.assertRaises(ValueError):
            d.brief_from(plan["tasks"][0]["result"],datetime.fromisoformat("2026-12-10T08:00:00+05:30"))

if __name__=="__main__":
    unittest.main()
