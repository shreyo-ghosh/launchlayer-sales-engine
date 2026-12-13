import json
import unittest
from datetime import datetime,timedelta
from unittest.mock import patch
import chat

NOW=datetime(2026,12,14,7,30,tzinfo=chat.IST)
OWNER="user#test"

class Table:
    def __init__(self):self.items={}
    def get_item(self,Key,ConsistentRead=True):
        return {"Item":self.items[Key["pk"]]} if Key["pk"] in self.items else {}
    def put_item(self,Item,ConditionExpression=None):
        assert not ConditionExpression or Item["pk"] not in self.items
        self.items[Item["pk"]]=Item

def record(now,yt=100,ig=50,status="ok"):
    return {"sources":{"youtube":{"status":status,"data_fetched_at":now.isoformat(),"metrics":{"subscribers":yt}},
                       "instagram":{"status":"ok","data_fetched_at":now.isoformat(),"metrics":{"followers":ig}}}}

class GrowthTests(unittest.TestCase):
    def test_snapshot_is_immutable_and_comparable(self):
        t=Table()
        with patch.dict("os.environ",{"ANALYTICS_OWNER":OWNER}):
            chat.r12_daily_snapshot(t,OWNER,NOW,record(NOW))
            chat.r12_daily_snapshot(t,OWNER,NOW+timedelta(minutes=10),record(NOW,999))
            p=chat.r12_progress(t,OWNER,NOW)
            self.assertIsNone(p["channels"]["youtube"]["net_change"])
            tomorrow=NOW+timedelta(days=1)
            chat.r12_daily_snapshot(t,OWNER,tomorrow,record(tomorrow,104,49))
            p=chat.r12_progress(t,OWNER,tomorrow)
            self.assertEqual(p["channels"]["youtube"]["net_change"],4)
            self.assertEqual(p["channels"]["instagram"]["net_change"],-1)
            self.assertIsNone(p["channels"]["linkedin"]["net_change"])
            self.assertEqual(chat.r12_progress(t,"user#other",tomorrow)["state"],"NOT_CONFIGURED")
    def test_stale_unknown_not_zero(self):
        t=Table()
        r=chat.r12_daily_snapshot(t,OWNER,NOW,record(NOW-timedelta(days=1)))
        self.assertEqual(r["state"],"UNAVAILABLE")
        self.assertFalse(t.items)
    def test_sample_questions_ignores_identity_and_sensitive_text(self):
        v={"id":"abcdefghijk","url":"https://www.youtube.com/watch?v=abcdefghijk","comments":10,"published_at":NOW.isoformat()}
        def data(path,params):
            self.assertEqual(path,"commentThreads")
            self.assertEqual(params["maxResults"],15)
            def q(ident,text):
                return {"snippet":{"topLevelComment":{"id":ident,"snippet":{"publishedAt":NOW.isoformat(),"textOriginal":text,"authorDisplayName":"Do not store"}}}}
            return {"items":[q("abc","Why does Docker port mapping fail?"),q("def","What is my AWS secret key?"),q("ghi","Nice video!"),q("jkl","How is AWS? email me at test@example.com")]}
        r=chat.r12_learner_questions([{"videos":[v]}],data,NOW)
        self.assertEqual(r["state"],"OBSERVED")
        self.assertEqual(len(r["sources"][0]["questions"]),1)
        self.assertNotIn("Do not store",json.dumps(r))
        self.assertIn("&lc=abc",r["sources"][0]["questions"][0]["url"])
    def test_command_does_not_invent_execution(self):
        t=Table()
        with patch.dict("os.environ",{"ANALYTICS_OWNER":OWNER}):
            v=chat.r12_daily_command(t,OWNER,{},NOW)
            self.assertEqual(v["state"],"PILOT_ONLY")
            self.assertEqual(len(v["assignments"]),9)
            self.assertFalse(v["publish_authorized"])
            self.assertFalse(v["send_authorized"])
            self.assertTrue(v["pilot_path"])
            r={"creator_intelligence":{"observed_at":NOW.isoformat(),"editorial_advice":{"state":"PROPOSED","proposed_topic":"Kubernetes failure diagnosis"}}}
            v=chat.r12_daily_command(t,OWNER,r,NOW)
            self.assertEqual(v["state"],"EVIDENCE_LINKED")
            self.assertIsNone(v["pilot_path"])
            self.assertFalse(v["publish_authorized"])

    def test_feedback_missing_or_negative_deltas(self):
        self.assertEqual(chat.r12_feedback({}, "2026-12-15")["state"],"UNAVAILABLE")
        plan={"previous_day_social":{"day":"2026-12-14","channels":{"YouTube":{"state":"OBSERVED","comparison":{"hours":24,"matched_posts":[{"id":"abc","format":"VIDEO_UNCLASSIFIED","delta":{"views":-2}}]}}}}}
        r=chat.r12_feedback(plan,"2026-12-15")
        self.assertEqual(r["state"],"OBSERVED")
        self.assertIn("corrections",r["channels"]["YouTube"]["action"])
        self.assertEqual(r["channels"]["Instagram"]["state"],"NO_COMPARABLE_WINDOW")
