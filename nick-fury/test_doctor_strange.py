import json
import unittest
from datetime import datetime
from unittest.mock import patch,Mock
import manager as m
import black_widow as b
import doctor_strange as d
from test_black_widow import Table,search,NOW,DONE,DAY

START=datetime.fromisoformat(DAY+"T08:00:00+05:30")
END=datetime.fromisoformat(DAY+"T08:01:00+05:30")

def reasoner(signals,history):
    return {"signal_index":0,"rationale":"Relevant to infrastructure delivery","problem_hypothesis":"State management may slow delivery","creative_direction":"Explain a reversible state review","cta":"Would a scoped assessment help?",
            "channel_directions":{"LinkedIn":"Explain the delivery problem","Instagram":"Show the diagnostic step","YouTube":"Demonstrate a safe check"},
            "experiment_variable":"Opening hook","experiment_hypothesis":"Problem-led hooks may attract inquiries","history_indices":[]}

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
        self.assertEqual(d.run(table,DAY,START,lambda:END,reasoner)["status"],"COMPLETE")
        self.assertEqual(d.run(table,DAY,START,lambda:END,reasoner)["status"],"ALREADY_CLAIMED")
        m.advance(plan,END,lambda day,stage:m.read_result(table,day,stage))
        self.assertEqual(plan["tasks"][1]["status"],"COMPLETE")
        brief=plan["tasks"][1]["result"]["brief"]
        self.assertEqual(brief["selected_signal"]["topic"],"Terraform")
        self.assertEqual(brief["measurement"]["baseline"],None)
        self.assertIn("Infrastructure-as-code",brief["offer"])
        self.assertEqual(set(brief["channels"]),{"LinkedIn","Instagram","YouTube"})
        m.advance(plan,datetime.fromisoformat(DAY+"T08:30:00+05:30"),lambda day,stage:m.read_result(table,day,stage))
        self.assertEqual(plan["tasks"][2]["status"],"ASSIGNED")
    def test_single_model_attempt(self):
        table,plan=setup()
        model=Mock(side_effect=reasoner)
        self.assertEqual(d.run(table,DAY,START,lambda:END,model)["status"],"COMPLETE")
        self.assertEqual(d.run(table,DAY,START,lambda:END,model)["status"],"ALREADY_CLAIMED")
        model.assert_called_once()
    def test_rejected_attempt_is_metered_and_blocker_is_safe(self):
        for model,expected in [
            (lambda s,h:dict(reasoner(s,h),cta="x"*160+"?"),"Strategy blocked: invalid strategy text"),
            (Mock(side_effect=ValueError("private text")),"Strategy blocked: invalid input or output"),
            (Mock(side_effect=PermissionError("private text")),"Strategy permission denied")]:
            table,_=setup()
            self.assertEqual(d.run(table,DAY,START,lambda:END,model)["status"],"BLOCKED")
            row=json.loads(table.rows["nickfury#result#"+DAY+"#strategy"]["data"])
            self.assertEqual(row["reason"],expected)
            meter=json.loads(table.rows["nickfury#autonomy#spend-v1#"+DAY[:7]]["data"])
            self.assertEqual(meter["bedrock_calls"],1)

    def test_invalid_model_output_blocks(self):
        for update in ({"signal_index":999},{"history_indices":[0]},{"cta":"We guarantee 50% savings?"},{"channel_directions":{}}):
            table,plan=setup()
            model=lambda signals,history:dict(reasoner(signals,history),**update)
            self.assertEqual(d.run(table,DAY,START,lambda:END,model)["status"],"BLOCKED")
    def test_vision_history_and_dynamic_selection(self):
        table,plan=setup()
        day="2026-12-07"
        evidence={"metrics":[{"channel":"LinkedIn","window_hours":24,"qualified":2,"bookings":0,"reference":"observed-review"}]}
        result={"producer":"Vision","assignment_id":day+":attribution","evidence":evidence,"evidence_sha256":m.digest(evidence)}
        table.rows[m.key_for(day)]={"data":json.dumps({"day":day,"tasks":[{"stage":"attribution","status":"COMPLETE","result":result}]})}
        history=d.performance_history(table,START)
        self.assertEqual(len(history),1)
        self.assertEqual(history[0]["qualified"],2)
        self.assertIsNone(history[0]["wins"])
        def choose(signals,history):
            return dict(reasoner(signals,history),signal_index=1,history_indices=[0])
        brief=d.brief_from(plan["tasks"][0]["result"],START,choose,history)
        self.assertEqual(brief["selected_signal"]["topic"],"AWS")
        self.assertEqual(brief["measurement"]["used_observations"],history)
    def test_bedrock_call_and_parse(self):
        client=Mock()
        client.converse.return_value={"stopReason":"end_turn","output":{"message":{"content":[{"text":json.dumps(reasoner([],[]))}]}}}
        self.assertEqual(d.model_strategy(client,[],[]),reasoner([],[]))
        self.assertEqual(client.converse.call_args.kwargs["modelId"],d.MODEL)
        self.assertEqual(client.converse.call_args.kwargs["inferenceConfig"]["maxTokens"],1600)
    def test_missing_assignment(self):
        table=Table()
        self.assertEqual(d.run(table,DAY,NOW)["status"],"NO_ASSIGNMENT")
    def test_research_tampering_blocks(self):
        table,plan=setup()
        plan["tasks"][0]["result"]["report"]["discussions"][0]["title"]="tampered"
        table.rows[m.key_for(DAY)]["data"]=json.dumps(plan)
        self.assertEqual(d.run(table,DAY,START,lambda:END,reasoner)["status"],"BLOCKED")
    def test_strategy_tampering_rejected(self):
        table,plan=setup()
        d.run(table,DAY,START,lambda:END,reasoner)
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
            d.brief_from(plan["tasks"][0]["result"],datetime.fromisoformat("2026-12-10T08:00:00+05:30"),reasoner)

if __name__=="__main__":
    unittest.main()
