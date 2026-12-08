import json
import unittest
from datetime import datetime
from unittest.mock import Mock
from botocore.exceptions import ClientError
import manager as m
import spiderman as s
import iron_man as i
from test_iron_man import setup,reviewer,SOURCE,START,END,DAY
from test_spiderman import raw

class RevisionTests(unittest.TestCase):
    def test_revision_request_generation_and_fresh_review(self):
        table,plan=setup()
        def partial(b,d,s):
            out=reviewer(b,d,s);out["channels"][0].update(outcome="REVISE",issues=["Clarify technical advice"],checks=[])
            return out
        i.run(table,DAY,START,partial,lambda _:SOURCE,lambda:END)
        m.advance(plan,END,lambda day,stage:m.read_result(table,day,stage))
        table.rows[m.key_for(DAY)]["data"]=json.dumps(plan)
        body={"action":"nick_fury_editorial_revision","day":DAY,"review_sha256":plan["tasks"][3]["quality_feedback"]["review_sha256"],"confirm_free_tier":True}
        self.assertEqual(m.revision_request(table,body,END)["statusCode"],202)
        self.assertEqual(m.revision_request(table,body,END)["statusCode"],409)
        original=table.put_item
        def cas(Item,ConditionExpression=None,**kw):
            vals=kw.get("ExpressionAttributeValues",{})
            if ConditionExpression in ("#s=:complete AND #d=:prior","#s=:blocked AND #d=:prior","#s=:running AND #d=:claimed"):
                old=table.rows.get(Item["pk"],{})
                status,data=(vals.get(":complete",vals.get(":blocked")),vals[":prior"]) if ":prior" in vals else (vals[":running"],vals[":claimed"])
                if old.get("status")!=status or old.get("data")!=data:raise ClientError({"Error":{"Code":"ConditionalCheckFailedException"}},"PutItem")
            return original(Item,ConditionExpression,**kw)
        table.put_item=cas
        model=Mock(return_value=raw())
        now=datetime.fromisoformat(DAY+"T09:32:00+05:30")
        self.assertEqual(s.run(table,DAY,now,model,True,lambda:now,editorial_hash=body["review_sha256"])["status"],"COMPLETE")
        self.assertEqual(s.run(table,DAY,now,model,True,lambda:now,editorial_hash=body["review_sha256"])["status"],"ALREADY_CLAIMED")
        model.assert_called_once()
        self.assertIn("Clarify technical advice",model.call_args.args[0])
        m.tick(table,table,now)
        plan=json.loads(table.rows[m.key_for(DAY)]["data"])
        self.assertEqual(plan["editorial_revision"]["state"],"REVIEWING")
        self.assertEqual(plan["tasks"][3]["status"],"ASSIGNED")
        review=Mock(side_effect=reviewer)
        later=datetime.fromisoformat(DAY+"T09:33:00+05:30")
        self.assertEqual(i.run(table,DAY,later,review,lambda _:SOURCE,lambda:later,editorial_hash=body["review_sha256"])["status"],"COMPLETE")
        m.tick(table,table,later)
        plan=json.loads(table.rows[m.key_for(DAY)]["data"])
        self.assertEqual(plan["editorial_revision"]["state"],"REVIEWED")
        self.assertFalse(plan.get("channel_approvals"))
        review.assert_called_once()

    def test_revision_cannot_enter_old_source_retry(self):
        value={"assignment_id":DAY+":quality","stage":"quality","producer":"Iron Man","status":"BLOCKED","coverage":{"official":"UNAVAILABLE"},"failure_stage":"source_retrieval","editorial_revision":{"attempt":1}}
        self.assertFalse(m.quality_source_retryable(value,DAY))
        self.assertFalse(i.quality_source_retryable(value,DAY))
