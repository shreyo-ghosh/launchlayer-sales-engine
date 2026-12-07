import json
import unittest
from datetime import datetime
from unittest.mock import Mock
import doctor_strange as d
import spiderman as s
import manager as m
from test_doctor_strange import setup,reasoner,START,END,DAY

BEGIN=datetime.fromisoformat(DAY+"T08:30:00+05:30")
DONE=datetime.fromisoformat(DAY+"T08:31:00+05:30")

def fixture():
    table,plan=setup()
    d.run(table,DAY,START,lambda:END,reasoner)
    m.advance(plan,BEGIN,lambda day,stage:m.read_result(table,day,stage))
    table.rows[m.key_for(DAY)]["data"]=json.dumps(plan)
    return table,plan

def raw():
    return json.dumps([{"channel":ch,"title":ch+" test hook","copy":("Review workload ownership before making changes. "*12 if ch=="LinkedIn" else "Review workload ownership and compare the current resource settings before making changes."),"cards":[] if ch=="LinkedIn" else ["Check workload ownership"]*4,"narration":[] if ch=="LinkedIn" else ["Review the workload owner before making any changes."]*4,"visual_brief":"Original cloud infrastructure illustration with a simple workflow diagram."} for ch in s.CHANNELS])

class ContentTests(unittest.TestCase):
    def test_handoff_and_single_call(self):
        table,plan=fixture()
        model=Mock(return_value=raw())
        self.assertEqual(s.run(table,DAY,BEGIN,model,True,lambda:DONE)["status"],"COMPLETE")
        self.assertEqual(s.run(table,DAY,BEGIN,model,True,lambda:DONE)["status"],"ALREADY_CLAIMED")
        model.assert_called_once()
        m.advance(plan,DONE,lambda day,stage:m.read_result(table,day,stage))
        self.assertEqual(plan["tasks"][2]["status"],"COMPLETE")
        result=plan["tasks"][2]["result"]
        self.assertEqual(result["evidence"]["draft_fingerprint"],m.digest(result["drafts"]))
        self.assertTrue(all(x["copy"].endswith(plan["tasks"][1]["result"]["brief"]["cta"]) for x in result["drafts"]))
        m.advance(plan,datetime.fromisoformat(DAY+"T09:30:00+05:30"),lambda day,stage:m.read_result(table,day,stage))
        self.assertEqual(plan["tasks"][3]["status"],"ASSIGNED")
    def test_cost_guard_and_bad_strategy(self):
        for confirmed,tampered in [(False,False),(True,True)]:
            table,plan=fixture();model=Mock(return_value=raw())
            if tampered:
                plan["tasks"][1]["result"]["brief"]["offer"]="invented"
                table.rows[m.key_for(DAY)]["data"]=json.dumps(plan)
            self.assertEqual(s.run(table,DAY,BEGIN,model,confirmed,lambda:DONE)["status"],"BLOCKED")
            model.assert_not_called()
    def test_invalid_content_blocks(self):
        for invalid in ("[]","not JSON"):
            table,plan=fixture()
            self.assertEqual(s.run(table,DAY,BEGIN,lambda _:invalid,True,lambda:DONE)["status"],"BLOCKED")
    def test_tampered_drafts_rejected(self):
        table,plan=fixture()
        s.run(table,DAY,BEGIN,lambda _:raw(),True,lambda:DONE)
        key="nickfury#result#"+DAY+"#content"
        result=json.loads(table.rows[key]["data"]);result["drafts"][0]["copy"]="tampered"
        table.rows[key]["data"]=json.dumps(result)
        m.advance(plan,DONE,lambda day,stage:m.read_result(table,day,stage))
        self.assertEqual(plan["tasks"][2]["status"],"EVIDENCE_REJECTED")
    def test_unsafe_claim_rejected(self):
        items=json.loads(raw());items[0]["copy"]="We guarantee 90% savings."
        with self.assertRaises(ValueError):
            s.validate(json.dumps(items),"Would a review help?")

if __name__=="__main__":
    unittest.main()
