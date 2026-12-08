import json
import os
import unittest
from datetime import datetime
from unittest.mock import Mock,patch
from urllib.error import HTTPError
from botocore.exceptions import ClientError
import spiderman as s
import manager as m
from test_spiderman import fixture,raw,BEGIN,DONE,DAY

LATER=datetime.fromisoformat(DAY+"T14:00:00+05:30")
KEY="nickfury#result#"+DAY+"#content"

class RecoveryTests(unittest.TestCase):
    def setup_failed(self):
        table,plan=fixture()
        def fail(_):raise HTTPError("https://example.invalid",403,"denied",{},None)
        s.run(table,DAY,BEGIN,fail,True,lambda:DONE)
        m.advance(plan,LATER,lambda day,stage:m.read_result(table,day,stage))
        table.rows[m.key_for(DAY)]["data"]=json.dumps(plan)
        original=table.put_item
        def cas(Item,ConditionExpression=None,**kw):
            vals=kw.get("ExpressionAttributeValues",{})
            if ConditionExpression in ("#s=:blocked AND #d=:prior","#s=:running AND #d=:claimed"):
                old=table.rows.get(Item["pk"],{})
                status,data=(vals[":blocked"],vals[":prior"]) if ":blocked" in vals else (vals[":running"],vals[":claimed"])
                if old.get("status")!=status or old.get("data")!=data:
                    raise ClientError({"Error":{"Code":"ConditionalCheckFailedException"}},"PutItem")
            return original(Item,ConditionExpression,**kw)
        table.put_item=cas
        return table,plan
    def test_recovery_once_and_handoff(self):
        table,plan=self.setup_failed();prior=table.rows[KEY]["data"];model=Mock(return_value=raw())
        self.assertEqual(s.run(table,DAY,LATER,model,True,lambda:LATER,prior_failure=prior)["status"],"COMPLETE")
        self.assertEqual(s.run(table,DAY,LATER,model,True,lambda:LATER,prior_failure=prior)["status"],"ALREADY_CLAIMED")
        model.assert_called_once()
        result=json.loads(table.rows[KEY]["data"])
        self.assertEqual(result["recovery"]["previous_failure"]["http_status"],403)
        self.assertEqual(m.content_recovery_state(table,plan,DAY)[0]["state"],"ATTEMPT_USED")
        m.advance(plan,LATER,lambda day,stage:m.read_result(table,day,stage))
        self.assertEqual(plan["tasks"][2]["status"],"COMPLETE")
        self.assertEqual(plan["tasks"][3]["status"],"ASSIGNED")
    def test_failed_retry_cannot_recur(self):
        table,plan=self.setup_failed();prior=table.rows[KEY]["data"]
        def fail(_):raise HTTPError("https://example.invalid",503,"unavailable",{},None)
        self.assertEqual(s.run(table,DAY,LATER,fail,True,lambda:LATER,prior_failure=prior)["status"],"BLOCKED")
        model=Mock()
        self.assertEqual(s.run(table,DAY,LATER,model,True,lambda:LATER,prior_failure=table.rows[KEY]["data"])["status"],"RECOVERY_REJECTED")
        model.assert_not_called()
    def test_guard_and_changed_failure(self):
        table,plan=self.setup_failed();prior=table.rows[KEY]["data"];model=Mock()
        self.assertEqual(s.run(table,DAY,LATER,model,False,lambda:LATER,prior_failure=prior)["status"],"RECOVERY_REJECTED")
        self.assertEqual(s.run(table,DAY,LATER,model,True,lambda:LATER,prior_failure=prior+" ")["status"],"ALREADY_CLAIMED")
        model.assert_not_called()
    def test_exact_owner_route_and_downstream_guard(self):
        table,plan=self.setup_failed();state,_=m.content_recovery_state(table,plan,DAY)
        client=Mock();client.invoke.return_value={"StatusCode":202}
        body={"action":"nick_fury_recover_content","day":DAY,"confirm_free_tier":True,"failure_sha256":state["failure_sha256"]}
        with patch.dict(os.environ,{"SPIDERMAN_FUNCTION":"test"}):
            self.assertEqual(m.request_content_recovery(table,client,{**body,"confirm_free_tier":False},LATER)["statusCode"],400)
            self.assertEqual(m.request_content_recovery(table,client,{**body,"failure_sha256":"a"*64},LATER)["statusCode"],409)
            self.assertEqual(m.request_content_recovery(table,client,body,LATER)["statusCode"],202)
            self.assertEqual(json.loads(client.invoke.call_args.kwargs["Payload"])["prior_failure"],table.rows[KEY]["data"])
            table.rows["nickfury#result#"+DAY+"#quality"]={"data":"{}"}
            self.assertEqual(m.request_content_recovery(table,client,body,LATER)["statusCode"],409)
        client.invoke.assert_called_once()

    def test_validation_repair_once_with_preserved_history(self):
        table,plan=self.setup_failed()
        prior=table.rows[KEY]["data"]
        self.assertEqual(s.run(table,DAY,LATER,lambda _:"[]",True,lambda:LATER,prior_failure=prior)["status"],"BLOCKED")
        failed=table.rows[KEY]["data"]
        self.assertIn("exactly three drafts",json.loads(failed)["reason"])
        self.assertEqual(m.content_recovery_state(table,plan,DAY)[0]["state"],"REPAIR_AVAILABLE")
        model=Mock(return_value=raw())
        self.assertEqual(s.run(table,DAY,LATER,model,True,lambda:LATER,prior_failure=failed)["status"],"COMPLETE")
        self.assertEqual(s.run(table,DAY,LATER,model,True,lambda:LATER,prior_failure=failed)["status"],"ALREADY_CLAIMED")
        model.assert_called_once()
        result=json.loads(table.rows[KEY]["data"])
        self.assertEqual(result["validation_repair"]["previous_failure"]["failure_stage"],"draft_validation")
        self.assertEqual(result["recovery"]["previous_failure"]["http_status"],403)
    def test_validation_diagnostics_and_safe_normalization(self):
        items=json.loads(raw())
        cta="Would a review help?"
        items[0]["copy"]+="\n\n"+cta
        drafts=s.validate(json.dumps(items),cta)
        self.assertEqual(drafts[0]["copy"].count(cta),1)
        items[1]["cards"]=[]
        with self.assertRaisesRegex(s.DraftValidationError,"Instagram: incorrect card count"):
            s.validate(json.dumps(items),cta)
        items=json.loads(raw())
        items[0]["copy"]="We guarantee 90% savings."
        with self.assertRaisesRegex(s.DraftValidationError,"LinkedIn copy"):
            s.validate(json.dumps(items),cta)
