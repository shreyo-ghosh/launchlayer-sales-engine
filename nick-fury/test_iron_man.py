import json
import unittest
from datetime import datetime,timedelta
from unittest.mock import Mock
from urllib.request import Request
from urllib.error import HTTPError
from botocore.exceptions import ClientError
import manager as m
import spiderman as s
import iron_man as i
from test_spiderman import fixture,raw,BEGIN,DONE,DAY

START=datetime.fromisoformat(DAY+"T09:30:00+05:30")
END=datetime.fromisoformat(DAY+"T09:31:00+05:30")
SOURCE="Review workload ownership and compare resource settings before changing infrastructure."

def setup():
    table,plan=fixture()
    s.run(table,DAY,BEGIN,lambda _:raw(),True,lambda:DONE)
    m.advance(plan,START,lambda day,stage:m.read_result(table,day,stage))
    table.rows[m.key_for(DAY)]["data"]=json.dumps(plan)
    return table,plan

def reviewer(brief,drafts,sources):
    return {"channels":[{"channel":d["channel"],"outcome":"PASS","issues":[],"checks":[{"draft_quote":"Review workload ownership","source_index":0,"source_quote":SOURCE}]} for d in drafts]}

class IronManTests(unittest.TestCase):
    def test_review_and_handoff(self):
        table,plan=setup();model=Mock(side_effect=reviewer)
        self.assertEqual(i.run(table,DAY,START,model,lambda _:SOURCE,lambda:END)["status"],"COMPLETE")
        self.assertEqual(i.run(table,DAY,START,model,lambda _:SOURCE,lambda:END)["status"],"ALREADY_CLAIMED")
        model.assert_called_once()
        m.advance(plan,END,lambda day,stage:m.read_result(table,day,stage))
        self.assertEqual(plan["tasks"][3]["status"],"COMPLETE")
        m.advance(plan,datetime.fromisoformat(DAY+"T10:00:00+05:30"),lambda day,stage:m.read_result(table,day,stage))
        self.assertEqual(plan["tasks"][4]["status"],"ASSIGNED")
        self.assertEqual(plan["tasks"][5]["status"],"BLOCKED")
    def test_revision_blocks(self):
        table,plan=setup()
        def revise(b,d,s):
            out=reviewer(b,d,s)
            out["channels"][0].update(outcome="REVISE",issues=["Clarify technical advice"],checks=[])
            return out
        self.assertEqual(i.run(table,DAY,START,revise,lambda _:SOURCE,lambda:END)["status"],"BLOCKED")
        m.advance(plan,END,lambda day,stage:m.read_result(table,day,stage))
        self.assertEqual(plan["tasks"][3]["quality_review"]["outcome"],"REVISE")
        next_day=(START+timedelta(days=1)).date().isoformat()
        table.rows[m.key_for(DAY)]["data"]=json.dumps(plan)
        topic=plan["tasks"][1]["result"]["brief"]["selected_signal"]["topic"]
        feedback=s.editorial_feedback(table,next_day,topic)
        self.assertEqual(feedback[0]["issues"],["Clarify technical advice"])
        self.assertIn("prior_editorial_findings",s.prompt_for(plan["tasks"][1]["result"]["brief"],feedback))
        self.assertEqual(s.editorial_feedback(table,next_day,"unrelated"),[])
        plan["tasks"][3]["quality_review"]["channels"][0]["issues"]=["Tampered finding"]
        table.rows[m.key_for(DAY)]["data"]=json.dumps(plan)
        self.assertEqual(s.editorial_feedback(table,next_day,topic),[])
    def test_calendar_and_diagnostics(self):
        calendar=m.editorial_calendar(START)
        self.assertEqual(len(calendar["days"]),7)
        self.assertEqual(calendar["state"],"PROPOSED")
        self.assertEqual(sum(len(x["formats"]) for x in calendar["days"]),7)
        self.assertEqual(sum(any("Reel" in f or "Short" in f for f in x["formats"]) for x in calendar["days"]),3)
        self.assertTrue(all(len(x["formats"])==1 for x in calendar["days"]))
        table,plan=setup()
        rows=m.diagnostics(table,START)
        self.assertTrue(any(x["agent"]=="Iron Man" and x["day"]==DAY for x in rows))
        self.assertTrue(any(x["agent"]=="Black Widow" and x["day"]==DAY for x in rows))
    def test_fake_quote_rejected(self):
        table,plan=setup()
        def fake(b,d,s):
            out=reviewer(b,d,s);out["channels"][0]["checks"][0]["source_quote"]="Invented documentation passage"
            return out
        self.assertEqual(i.run(table,DAY,START,fake,lambda _:SOURCE,lambda:END)["status"],"BLOCKED")
    def test_no_source_no_model(self):
        table,plan=setup();model=Mock()
        def unavailable(url): raise OSError()
        self.assertEqual(i.run(table,DAY,START,model,unavailable,lambda:END)["status"],"BLOCKED")
        model.assert_not_called()
    def test_redirects_and_diagnostics(self):
        handler=i.ApprovedRedirect()
        request=Request(i.AWS[0])
        self.assertEqual(handler.redirect_request(request,None,302,"",{},i.AWS[1]).full_url,i.AWS[1])
        for unsafe in ("http://docs.aws.amazon.com/wellarchitected/a","https://example.org/wellarchitected/a","https://docs.aws.amazon.com/other"):
            self.assertIsNone(handler.redirect_request(request,None,302,"",{},unsafe))
        def fail(url):raise HTTPError(url,302,"redirect",{},None)
        self.assertTrue(all(r["error"]["http_status"]==302 for r in i.collect("AWS",fail)))
    def test_source_only_recovery_once(self):
        table,plan=setup();model=Mock(side_effect=reviewer)
        def unavailable(url):raise OSError()
        i.run(table,DAY,START,model,unavailable,lambda:END)
        model.assert_not_called()
        key="nickfury#result#"+DAY+"#quality"
        previous=json.loads(table.rows[key]["data"])
        previous.pop("failure_stage");previous.pop("source_errors")
        previous["reason"]="Review blocked: ValueError"
        prior=json.dumps(previous);table.rows[key]["data"]=prior
        m.advance(plan,END,lambda day,stage:m.read_result(table,day,stage))
        table.rows[m.key_for(DAY)]["data"]=json.dumps(plan)
        self.assertEqual(m.quality_source_recovery_payload(table,DAY)["prior_failure"],prior)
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
        self.assertEqual(i.run(table,DAY,END,model,lambda _:SOURCE,lambda:END,prior_failure=prior)["status"],"COMPLETE")
        self.assertEqual(i.run(table,DAY,END,model,lambda _:SOURCE,lambda:END,prior_failure=prior)["status"],"ALREADY_CLAIMED")
        model.assert_called_once()
        self.assertEqual(json.loads(table.rows[key]["data"])["recovery"]["previous_failure"],previous)
        self.assertIsNone(m.quality_source_recovery_payload(table,DAY))
    def test_tampered_draft_no_model(self):
        table,plan=setup();model=Mock()
        plan["tasks"][2]["result"]["drafts"][0]["copy"]="Changed draft"
        table.rows[m.key_for(DAY)]["data"]=json.dumps(plan)
        self.assertEqual(i.run(table,DAY,START,model,lambda _:SOURCE,lambda:END)["status"],"BLOCKED")
        model.assert_not_called()

if __name__=="__main__":
    unittest.main()
