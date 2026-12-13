"""R12 offline end-to-end acceptance; provider and DynamoDB boundaries simulated."""
import copy
import json
import unittest
from datetime import datetime,timedelta
from unittest.mock import patch
from botocore.exceptions import ClientError
import chat

NOW=datetime(2026,12,14,8,tzinfo=chat.IST)
OWNER="user#acceptance"
DAY="2026-12-14"

class Table:
    def __init__(self):self.items={}
    def get_item(self,Key,ConsistentRead=True):
        return {"Item":copy.deepcopy(self.items[Key["pk"]])} if Key["pk"] in self.items else {}
    def put_item(self,Item,ConditionExpression=None,**kwargs):
        old=self.items.get(Item["pk"])
        values=kwargs.get("ExpressionAttributeValues",{})
        rejected=(ConditionExpression=="attribute_not_exists(pk)" and old is not None
                  or ConditionExpression=="#s=:s" and (not old or old["status"]!=values[":s"])
                  or ConditionExpression=="rev=:rev" and (not old or old["rev"]!=values[":rev"]))
        if rejected:raise ClientError({"Error":{"Code":"ConditionalCheckFailedException"}},"PutItem")
        self.items[Item["pk"]]=copy.deepcopy(Item)

def peer(cid,i,topic):
    v={"id":"abcdefghij"+str(i),"url":"https://www.youtube.com/watch?v=abcdefghij"+str(i),
       "title":topic+" troubleshooting","published_at":(NOW-timedelta(days=3)).isoformat(),
       "duration":"PT30S","views":50}
    return {"channel_id":cid,"videos":[v]}

class R12Acceptance(unittest.TestCase):
    def test_daily_research_to_verified_draft_and_campaign_feedback(self):
        t=Table()
        fixed=[peer("peer1",1,"Docker"),peer("peer2",2,"Docker")]
        small=[peer("peer3",3,"Docker")]
        research={"state":"OBSERVED","observed_at":NOW.isoformat(),"peers":fixed,
                  "editorial_advice":chat.r12_editorial_advice(fixed,NOW),"publish_authorized":False}
        discovery={"state":"OBSERVED","observed_at":NOW.isoformat(),"peers":small,
                   "signals":chat.r12_peer_signals(small,NOW),"publish_authorized":False}
        provider=lambda:(True,None,None)
        with patch.dict("os.environ",{"ANALYTICS_OWNER":OWNER,"ANALYTICS_LIVE_ENABLED":"true"}):
            first={"sources":{"youtube":{"status":"ok","data_fetched_at":NOW.isoformat(),"metrics":{"subscribers":100}}}}
            self.assertEqual(chat.r12_daily_snapshot(t,OWNER,NOW,first)["state"],"OBSERVED")
            with patch.object(chat,"r12_creator_collect",return_value=research) as collect,patch.object(chat,"r12_small_peers_collect",return_value=discovery) as discover:
                for _ in range(2):
                    self.assertEqual(chat.r12_creator_scheduled(t,NOW,provider)["status"],"OBSERVED")
                    self.assertEqual(chat.r12_small_peers_scheduled(t,NOW,provider)["status"],"OBSERVED")
                collect.assert_called_once();discover.assert_called_once()
            result=chat.r12_lane_scheduled(t,NOW)
            self.assertEqual(result["status"],"DRAFTS_READY")
            self.assertEqual(result["stages"]["technical"],"REVIEW_REQUIRED")
            r=chat.r12_lane_cached(t,OWNER,NOW)
            self.assertTrue(chat.r12_lane_valid(r,DAY))
            self.assertEqual(r["stages"][3]["evidence"]["output"]["episode"],"ep01")
            self.assertEqual(r["stages"][0]["evidence"]["output"]["topic_evidence"]["distinct_channels"],3)
            self.assertEqual(chat.r12_lane_scheduled(t,NOW),result)
            self.assertFalse(r["publication_authorized"]);self.assertFalse(r["send_authorized"])
            self.assertEqual(chat.r12_lane_cached(t,"user#other",NOW)["state"],"NOT_CONFIGURED")
            post={"channel":"YouTube","post_id":"abcdefghijk","format":"SHORT","episode":"ep01","variant":"FAILURE_FIRST","published_at":NOW.isoformat()}
            self.assertEqual(chat.r12_post_register(t,OWNER,{"action":"r12_post_register","post":post,"confirm":True},NOW)["statusCode"],200)
            observed=NOW+timedelta(hours=24);later=NOW+timedelta(days=2)
            summary={"previous_day_social":{"day":"2026-12-15","channels":{"YouTube":{"state":"OBSERVED",
                "trajectory":[{"observed_at":observed.isoformat(),"posts":[{"id":post["post_id"],"metrics":{"views":42},
                "growth":{"published_at":NOW.isoformat(),"format":"VIDEO_UNCLASSIFIED","source":"native_social_metrics_v1"}}]}]}}}}
            with patch.object(chat,"plan_read",side_effect=lambda table,day:summary if day=="2026-12-16" else None):
                report=chat.r12_campaign_view(t,OWNER,later)
            self.assertEqual(report["short_reel_views_by_age"]["24"]["observed_views"],42)
            self.assertIsNone(report["short_reel_views_by_age"]["72"]["observed_views"])
            self.assertFalse(report["publication_authorized"])
            self.assertEqual(report["comparisons"],[])
            self.assertTrue(all(k.startswith(OWNER+"#") for k in t.items))
            self.assertFalse(any(k.startswith("nickfury#") for k in t.items))
