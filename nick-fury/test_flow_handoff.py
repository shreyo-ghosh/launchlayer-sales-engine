import json
import unittest
from datetime import timedelta
from unittest.mock import Mock
import spiderman as s
import manager as m
from test_spiderman import fixture, BEGIN, DAY

class FlowHandoffTests(unittest.TestCase):
    def test_handoff_without_gemini_or_writes(self):
        table,plan=fixture()
        before=json.dumps(table.rows,sort_keys=True)
        packet=s.flow_handoff(table,DAY,BEGIN)
        self.assertEqual(packet["status"],"AWAITING_FLOW_OPERATOR")
        self.assertEqual(packet["project_name"],"Launch layer")
        self.assertEqual(packet["quality_threshold"],95)
        self.assertEqual(packet["creative_standard"],"launchlayer-engineering-dialogue-v1")
        contract=packet["production_contract"]
        self.assertEqual([x["id"] for x in contract["shots"]],["hook","diagnosis","mechanism","action","close"])
        self.assertEqual(contract["target_seconds"],[15,25])
        experiment=contract["experiment"]
        self.assertEqual(experiment["candidate_count"],5)
        self.assertEqual(experiment["research_examples"],3)
        self.assertEqual(experiment["minimum"],18)
        self.assertEqual(experiment["demo_by_second"],3)
        self.assertEqual(experiment["outro_max_seconds"],1)
        self.assertTrue(experiment["independent_final_opening_review"])
        self.assertFalse(experiment["critical_defects_allowed"])
        shots=contract["shots"]
        self.assertEqual(shots[0]["seconds"],[0,1])
        self.assertEqual(shots[-1]["seconds"][1]-shots[-1]["seconds"][0],1)
        for left,right in zip(shots,shots[1:]):
            self.assertEqual(left["seconds"][1],right["seconds"][0])
        self.assertIn("five distinct truthful hooks",packet["prompt"])
        self.assertIn("1/24/48/72 hour",packet["prompt"])
        self.assertEqual(contract["generation_budget"]["proposed_daily_cap"],50)
        self.assertTrue(contract["generation_budget"]["stop_if_balance_or_cost_unknown"])
        self.assertTrue(contract["generation_budget"]["monthly_reserve_requires_owner_approval"])
        self.assertEqual(contract["postproduction"]["width"],1080)
        self.assertEqual(contract["postproduction"]["true_peak_max_dbtp"],-1)
        self.assertEqual(len(contract["destinations"]),3)
        self.assertTrue(contract["quality"]["exact_asset_review"])
        for requirement in ("two recurring original engineering specialists","speaker-specific name labels","AI that ships. Spend that drops.","launchlayer.in","1080x1920","-1 dBTP","score >=95"):
            self.assertIn(requirement,packet["prompt"])
        self.assertFalse(packet["paid_api_allowed"])
        self.assertFalse(packet["purchase_allowed"])
        self.assertFalse(packet["publication_authorized"])
        self.assertIn("No PowerPoint slides",packet["prompt"])
        self.assertIn("existing included Flow credits only",packet["prompt"])
        self.assertEqual(packet["packet_sha256"],s.digest({k:v for k,v in packet.items() if k!="packet_sha256"}))
        self.assertEqual(before,json.dumps(table.rows,sort_keys=True))
        self.assertEqual(packet,s.flow_handoff(table,DAY,BEGIN))

    def test_missing_tampered_or_wrong_day_fails_closed(self):
        table,plan=fixture()
        plan["tasks"][1]["result"]["brief"]["creative_direction"]="tampered"
        table.rows[m.key_for(DAY)]["data"]=json.dumps(plan)
        self.assertEqual(s.flow_handoff(table,DAY,BEGIN)["status"],"FLOW_BRIEF_BLOCKED")
        self.assertEqual(s.flow_handoff(table,DAY,BEGIN+timedelta(days=1))["status"],"REJECTED")
        empty=Mock()
        empty.get_item.return_value={}
        self.assertEqual(s.flow_handoff(empty,DAY,BEGIN)["status"],"FLOW_BRIEF_BLOCKED")
        empty.put_item.assert_not_called()

if __name__=="__main__":
    unittest.main()
