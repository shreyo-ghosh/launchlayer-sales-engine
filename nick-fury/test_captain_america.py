import json
import unittest
from datetime import datetime
from unittest.mock import Mock
import captain_america as c
import manager as m
from test_black_widow import Table,DAY

NOW=datetime.fromisoformat(DAY+"T13:00:00+05:30")
DONE=datetime.fromisoformat(DAY+"T13:01:00+05:30")

def fixture():
    table=Table()
    plan=json.loads(table.rows[m.key_for(DAY)]["data"])
    m.advance(plan,NOW,lambda *a:None)
    table.rows[m.key_for(DAY)]["data"]=json.dumps(plan)
    return table,plan

def observed(now):
    post=c.candidate("YouTube","abcdefghijk","comment123","Can I book a call?",NOW.isoformat())
    return {"state":"OBSERVED","scanned":1,"truncated":False,"candidates":[post]}

def unavailable(now):
    raise PermissionError()

class CaptainTests(unittest.TestCase):
    def test_independent_review_and_idempotency(self):
        table,plan=fixture()
        fn=Mock(side_effect=observed)
        result=c.run(table,DAY,NOW,{"YouTube":fn,"Instagram":unavailable},lambda:DONE)
        self.assertEqual(result["status"],"COMPLETE")
        self.assertEqual(result["buyer_candidates"],1)
        self.assertEqual(c.run(table,DAY,NOW,{"YouTube":fn},lambda:DONE)["status"],"ALREADY_CLAIMED")
        fn.assert_called_once()
        m.advance(plan,DONE,lambda day,stage:m.read_result(table,day,stage))
        self.assertEqual(plan["tasks"][6]["status"],"COMPLETE")
        self.assertIsNone(plan["tasks"][6]["result"]["report"]["qualified_leads"])
        self.assertEqual(plan["tasks"][5]["status"],"BLOCKED")
    def test_all_unavailable_no_false_zero(self):
        table,plan=fixture()
        result=c.run(table,DAY,NOW,{"YouTube":unavailable,"Instagram":unavailable},lambda:DONE)
        self.assertEqual(result["status"],"BLOCKED")
        self.assertIsNone(result["coverage"]["YouTube"]["scanned"])
    def test_intent_and_privacy(self):
        self.assertEqual(c.classify("Thanks for the tutorial")[0],"GENERAL_ENGAGEMENT")
        self.assertEqual(c.classify("What is Kubernetes?")[0],"TECHNICAL_REVIEW")
        self.assertEqual(c.classify("Need a DevOps consultant")[0],"BUYER_CANDIDATE")
        self.assertEqual(c.classify("Visit https://example.org")[0],"SKIP")
        self.assertNotIn("test@example.org",c.candidate("YouTube","abcdefghijk","comment123","Contact you at test@example.org?",NOW.isoformat())["excerpt"])
    def test_duplicate_candidates_and_tamper(self):
        table,plan=fixture()
        c.run(table,DAY,NOW,{"YouTube":observed,"Instagram":observed},lambda:DONE)
        key="nickfury#result#"+DAY+"#engagement"
        r=json.loads(table.rows[key]["data"])
        self.assertEqual(len(r["report"]["candidates"]),1)
        r["report"]["buyer_candidates"]=5
        table.rows[key]["data"]=json.dumps(r)
        m.advance(plan,DONE,lambda day,stage:m.read_result(table,day,stage))
        self.assertEqual(plan["tasks"][6]["status"],"EVIDENCE_REJECTED")
    def test_youtube_owned_unanswered_only(self):
        ssm=Mock()
        ssm.get_parameter.return_value={"Parameter":{"Type":"SecureString","Value":json.dumps(dict(client_id="x",client_secret="x",refresh_token="x"))}}
        def thread(ident,author="other",replies=0,channel=c.CHANNEL,posted=NOW.isoformat()):
            return {"snippet":{"channelId":channel,"videoId":"abcdefghijk","canReply":True,"totalReplyCount":replies,"topLevelComment":{"id":ident,"snippet":{"authorChannelId":{"value":author},"videoId":"abcdefghijk","publishedAt":posted,"textDisplay":"Can I book a call?"}}}}
        def read(url,token=None,form=None):
            if "oauth2.googleapis.com" in url:return {"access_token":"fake"}
            if "channels?" in url:return {"items":[{"id":c.CHANNEL}]}
            return {"items":[thread("comment123"),thread("comment234",author=c.CHANNEL),thread("comment345",replies=1),thread("comment456",channel="wrong"),thread("comment567",posted="2025-01-01T00:00:00Z")]}
        result=c.youtube(ssm,NOW,read)
        self.assertEqual(result["scanned"],5)
        self.assertEqual(len(result["candidates"]),1)

if __name__=="__main__":
    unittest.main()
