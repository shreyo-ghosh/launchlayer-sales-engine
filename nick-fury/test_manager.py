import copy
import json
import unittest
from datetime import datetime
from unittest.mock import MagicMock, patch
from botocore.exceptions import ClientError
import manager as m

DAY="2026-12-08"
HASH="a"*64

def at(hhmm):
    return datetime.fromisoformat(DAY+"T"+hhmm+":00+05:30")

def output(task,now,evidence):
    report={}
    if task["stage"]=="research":
        report={"observed_at":evidence["observed_at"],"discussions":[{"type":"discussion","url":u,"topic":evidence["topic"]} for u in evidence["source_urls"]]}
        evidence=dict(evidence,report_sha256=m.digest(report))
    return {"stage":task["stage"],"assignment_id":task["assignment_id"],"producer":task["owner"],
            "status":"COMPLETE","completed_at":now.isoformat(),"evidence":evidence,"evidence_sha256":m.digest(evidence),"report":report}

class ManagerTests(unittest.TestCase):
    def setUp(self):
        self.plan=m.make_plan(at("07:00"),{"status":"UNAVAILABLE"})
        self.results={}
    def step(self,when):
        m.advance(self.plan,at(when),lambda d,s:self.results.get(s))
    def task(self,stage):
        return next(t for t in self.plan["tasks"] if t["stage"]==stage)
    def complete(self,stage,when,e):
        result=output(self.task(stage),at(when),e)
        if stage=="strategy":
            research=self.task("research")["result"]
            selected=research["report"]["discussions"][0]
            brief=dict(e,cta="Would a focused review help?",strategy_mode="NOVA_HYBRID",model="apac.amazon.nova-micro-v1:0",research_sha256=research["evidence"]["report_sha256"],selected_signal=selected,source_urls=[selected["url"]],channels={ch:{} for ch in ("LinkedIn","Instagram","YouTube")})
            result.update(brief=brief,evidence=dict(e,research_sha256=brief["research_sha256"],brief_sha256=m.digest(brief)))
            result["evidence_sha256"]=m.digest(result["evidence"])
        if stage=="content":
            strategy=self.task("strategy")["result"]
            drafts=[{"channel":ch,"title":ch+" title","copy":"Practical draft.\n\n"+strategy["brief"]["cta"],"visual_brief":"Original illustration","cards":[] if ch=="LinkedIn" else ["Card"]*4,"narration":[] if ch=="LinkedIn" else ["Narration"]*4} for ch in ("LinkedIn","Instagram","YouTube")]
            result["drafts"]=drafts
            result["evidence"].update(model="gemini-3.1-flash-lite",draft_fingerprint=m.digest(drafts),strategy_sha256=strategy["evidence"]["brief_sha256"],research_sha256=strategy["evidence"]["research_sha256"])
            result["evidence_sha256"]=m.digest(result["evidence"])
        if stage=="quality":
            review={"model":"apac.amazon.nova-micro-v1:0","outcome":e["review_outcome"],"source_urls":e["source_urls"],"channels":[{"channel":ch,"outcome":"PASS","issues":[],"checks":[{"draft_quote":"Practical draft","source_quote":"Example supporting documentation","source_url":e["source_urls"][0]}]} for ch in ("LinkedIn","Instagram","YouTube")]}
            result["review"]=review
            result["evidence"]["review_sha256"]=m.digest(review)
            result["evidence_sha256"]=m.digest(result["evidence"])
        if stage=="engagement":
            report={"observed_at":e["observed_at"],"coverage":{"YouTube":{"state":"OBSERVED","scanned":0}},"candidates":[],"buyer_candidates":0,"qualified_leads":None,"replies_sent":0}
            result["report"]=report
            result["evidence"]["review_reference"]=m.digest(report)
            result["evidence_sha256"]=m.digest(result["evidence"])
        if stage=="attribution":
            report={"observed_at":e["observed_at"],"coverage":{"Calendly":{"state":"OBSERVED","active_events":0}},"metrics":[]}
            result["report"]=report
            result["evidence"].update(report_reference=m.digest(report),metrics=[])
            result["evidence_sha256"]=m.digest(result["evidence"])
        self.results[stage]=result
        self.step(when)
    def test_full_handoff(self):
        self.step("07:00");self.assertEqual(self.task("research")["status"],"WAITING")
        self.step("07:15");self.assertEqual(self.task("research")["status"],"ASSIGNED")
        self.complete("research","08:00",{"source_urls":["https://example.org/research"],"observed_at":at("07:30").isoformat(),"topic":"Terraform"})
        self.assertEqual(self.task("strategy")["status"],"ASSIGNED")
        self.complete("strategy","08:30",{"audience":"agency CTO","offer":"assessment","campaign_objective":"qualified inquiries"})
        self.complete("content","09:30",{"draft_fingerprint":HASH,"channels":["LinkedIn","Instagram","YouTube"],"provider":"Gemini"})
        fingerprint=self.task("content")["result"]["evidence"]["draft_fingerprint"]
        self.complete("quality","10:00",{"draft_fingerprint":fingerprint,"review_outcome":"PASS","source_urls":["https://example.org/docs"]})
        self.assertEqual(self.task("publication")["status"],"BLOCKED")
        self.complete("approval","10:30",{"draft_fingerprint":fingerprint,"decision":"APPROVE"})
        self.assertEqual(self.task("publication")["status"],"ASSIGNED")
        self.complete("publication","13:00",{"draft_fingerprint":fingerprint,"provider_post_ids":{"LinkedIn":"l","Instagram":"i","YouTube":"y"}})
        self.complete("engagement","17:00",{"observed_at":at("15:00").isoformat(),"review_reference":"thread-review"})
        self.complete("attribution","20:00",{"observed_at":at("19:00").isoformat(),"report_reference":"crm-report"})
        self.assertEqual(self.plan["summary"]["complete"],8)
        self.assertEqual(self.plan["summary"]["overdue"],0)
    def test_no_evidence_no_completion(self):
        self.step("07:15");assigned=self.task("research")["assigned_at"]
        self.step("09:00")
        self.assertEqual(self.task("research")["assigned_at"],assigned)
        self.assertEqual(self.task("research")["status"],"ASSIGNED")
        self.assertEqual(self.task("content")["status"],"BLOCKED")
        self.assertGreater(self.plan["summary"]["overdue"],0)
        self.assertEqual(self.plan["summary"]["complete"],0)
    def test_engagement_and_reporting_not_blocked_by_content(self):
        self.step("07:15")
        self.step("17:00")
        self.assertEqual(self.task("publication")["status"],"BLOCKED")
        self.assertEqual(self.task("engagement")["status"],"ASSIGNED")
        self.assertEqual(self.task("attribution")["status"],"ASSIGNED")
    def test_reject_stale_or_forged_research(self):
        self.step("07:15")
        e={"source_urls":["https://example.org/source"],"observed_at":at("07:00").isoformat(),"topic":"AWS"}
        self.complete("research","08:00",e)
        self.assertEqual(self.task("research")["status"],"EVIDENCE_REJECTED")
        self.results["research"]["evidence"]["observed_at"]=at("07:30").isoformat()
        self.step("08:15")
        self.assertEqual(self.task("research")["status"],"EVIDENCE_REJECTED")
        self.assertEqual(self.task("strategy")["status"],"BLOCKED")
    def test_review_exact_draft_and_gemini(self):
        self.step("07:15")
        self.complete("research","08:00",{"source_urls":["https://example.org"],"observed_at":at("07:30").isoformat(),"topic":"AWS"})
        self.complete("strategy","08:30",{"audience":"CTO","offer":"review","campaign_objective":"meetings"})
        e={"draft_fingerprint":HASH,"channels":["LinkedIn","Instagram","YouTube"],"provider":"Nova"}
        self.complete("content","09:00",e)
        self.assertEqual(self.task("content")["status"],"EVIDENCE_REJECTED")
        self.complete("content","09:30",{**e,"provider":"Gemini"})
        self.complete("quality","10:00",{"draft_fingerprint":"b"*64,"review_outcome":"PASS","source_urls":["https://example.org"]})
        self.assertEqual(self.task("quality")["status"],"EVIDENCE_REJECTED")
        self.assertEqual(self.task("approval")["status"],"BLOCKED")
    def test_cas_and_unavailable_baseline(self):
        table,legacy=MagicMock(),MagicMock()
        table.get_item.return_value={};legacy.get_item.return_value={}
        self.assertEqual(m.tick(table,legacy,at("07:15"))["status"],"MANAGED")
        item=table.put_item.call_args.kwargs["Item"]
        self.assertEqual(json.loads(item["data"])["baseline"]["sales"],None)
        self.assertEqual(table.put_item.call_args.kwargs["ConditionExpression"],"attribute_not_exists(pk)")
        table.get_item.side_effect=lambda **kwargs:{"Item":item} if kwargs["Key"]["pk"]==item["pk"] else {}
        m.tick(table,legacy,at("08:00"))
        self.assertEqual(table.put_item.call_args.kwargs["ConditionExpression"],"rev = :r")
        table.put_item.side_effect=ClientError({"Error":{"Code":"ConditionalCheckFailedException"}},"PutItem")
        self.assertEqual(m.tick(table,legacy,at("08:00"))["status"],"CONCURRENT_TICK")
    @patch.dict("os.environ",{"CLIENT_ID":"test","ISSUER":"https://test"})
    def test_auth(self):
        claims={"token_use":"id","email":"admin@launchlayer.in","email_verified":"true","aud":"test",
                "iss":"https://test","cognito:username":"Google_123","sub":"abc"}
        def event(c): return {"requestContext":{"authorizer":{"jwt":{"claims":c}}}}
        self.assertTrue(m.authorized(event(claims)))
        for k,v in [("email","wrong@example.org"),("token_use","access"),("email_verified","false"),("cognito:username","local"),("aud","wrong")]:
            self.assertFalse(m.authorized(event({**claims,k:v})))
        self.assertFalse(m.authorized({}))
    def test_http_cannot_dispatch(self):
        with patch.object(m,"authorized",return_value=True),patch.object(m,"tick") as tick:
            result=m.handler({"requestContext":{"http":{"method":"POST"}},"body":json.dumps({"action":"nick_fury_tick"})},None)
            self.assertEqual(result["statusCode"],400)
            tick.assert_not_called()

if __name__=="__main__":
    unittest.main()
