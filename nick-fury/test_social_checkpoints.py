import json
import unittest
from datetime import datetime,timedelta
from unittest.mock import Mock
import captain_america as c
import manager as m
import doctor_strange as d

DAY="2026-12-08"
NOW=datetime.fromisoformat(DAY+"T11:00:00+05:30")
class Table:
    def __init__(self):self.rows={}
    def put_item(self,Item,**kw):
        if kw.get("ConditionExpression")=="attribute_not_exists(pk)" and Item["pk"] in self.rows:
            from botocore.exceptions import ClientError
            raise ClientError({"Error":{"Code":"ConditionalCheckFailedException"}},"PutItem")
        self.rows[Item["pk"]]=Item
    def get_item(self,Key,**kw):return {"Item":self.rows[Key["pk"]]} if Key["pk"] in self.rows else {}
def source(n):
    return {"state":"OBSERVED","account":{"views":n},"posts":[{"id":"vid","format":"VIDEO_UNCLASSIFIED","published":"2026-12-01T00:00:00Z","metrics":{"views":n,"likes":3}}]}
class SocialTests(unittest.TestCase):
    def test_checkpoint_independent_and_dedup(self):
        t=Table();fn=Mock(return_value=source(20))
        self.assertEqual(c.analytics_run(t,DAY,"1100",NOW,{"YouTube":fn},lambda:NOW)["status"],"OBSERVED")
        self.assertEqual(c.analytics_run(t,DAY,"1100",NOW,{"YouTube":fn},lambda:NOW)["status"],"ALREADY_CLAIMED")
        self.assertEqual(c.analytics_run(t,DAY,"1500",NOW,{"YouTube":fn},lambda:NOW)["status"],"OUTSIDE_CHECKPOINT")
        fn.assert_called_once()
        self.assertEqual(m.social_day(t,DAY)["observed"],1)
        self.assertEqual(m.analytics_observation(t,DAY,"1100")["report"]["channels"]["LinkedIn"]["state"],"NOT_CONNECTED")
    def test_24h_and_previous_day_strategy(self):
        t=Table();yesterday=NOW-timedelta(days=1)
        c.analytics_run(t,yesterday.date().isoformat(),"1100",yesterday,{"YouTube":lambda n:source(10)},lambda:yesterday)
        c.analytics_run(t,DAY,"1100",NOW,{"YouTube":lambda n:source(20)},lambda:NOW)
        summary=m.social_day(t,DAY)
        self.assertEqual(summary["checkpoints"][1]["channels"]["YouTube"]["comparison"]["matched_posts"][0]["delta"]["views"],10)
        nextday=(NOW+timedelta(days=1)).date().isoformat()
        prev=m.social_strategy_evidence(t,nextday)
        obs=d.social_history({"previous_day_social":prev},NOW+timedelta(days=1))
        self.assertEqual(len(obs),1)
        self.assertEqual(obs[0]["comparison"]["account_delta"]["views"],10)
    def test_tampered_and_missing_are_not_zero(self):
        t=Table();c.analytics_run(t,DAY,"1100",NOW,{"YouTube":lambda n:source(20)},lambda:NOW)
        key=m.analytics_key(DAY,"1100")
        r=json.loads(t.rows[key]["data"]);r["report"]["channels"]["YouTube"]["account"]["views"]=999
        t.rows[key]["data"]=json.dumps(r)
        self.assertEqual(m.analytics_observation(t,DAY,"1100")["state"],"EVIDENCE_REJECTED")
        self.assertEqual(m.social_day(t,DAY)["observed"],0)
    def test_signed_counter_changes_and_missing(self):
        self.assertEqual(m.social_delta({"likes":10,"views":None},{"likes":9,"views":5}),{"likes":-1})
