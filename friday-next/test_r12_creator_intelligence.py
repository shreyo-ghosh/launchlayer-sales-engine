import json
import unittest
from datetime import datetime
from urllib.parse import urlsplit, parse_qs
from unittest.mock import patch
import chat

NOW=datetime(2026,12,14,12,tzinfo=chat.IST)
OWNER="user#test"
CREDENTIAL=json.dumps({"client_id":"cid","client_secret":"secret","refresh_token":"refresh"})

class Table:
    def __init__(self):self.items={}
    def get_item(self,Key,ConsistentRead=True):return {"Item":self.items[Key["pk"]]} if Key["pk"] in self.items else {}
    def put_item(self,Item,ConditionExpression=None):
        assert not ConditionExpression or Item["pk"] not in self.items
        self.items[Item["pk"]]=Item

class CreatorTests(unittest.TestCase):
    def router(self,url,headers=None,form=None):
        if url=="https://oauth2.googleapis.com/token":return {"access_token":"token"}
        q=parse_qs(urlsplit(url).query)
        endpoint=urlsplit(url).path.split("/")[-1]
        if endpoint=="channels" and q.get("mine")==["true"]:return {"items":[{"id":chat.YT_CHANNEL}]}
        if endpoint=="channels":
            self.assertEqual(q["id"][0].split(","),list(chat.R12_CREATOR_IDS))
            return {"items":[{"id":cid,"snippet":{"title":"Peer "+str(i)},"statistics":{"subscriberCount":"200"},
                "contentDetails":{"relatedPlaylists":{"uploads":"uploads"+str(i)}}} for i,cid in enumerate(chat.R12_CREATOR_IDS)]}
        if endpoint=="playlistItems":
            i=int(q["playlistId"][0][-1]);self.assertEqual(q["maxResults"],["6"])
            return {"items":[{"contentDetails":{"videoId":"abcdefghij"+str(i)}}]}
        if endpoint=="videos":
            return {"items":[{"id":"abcdefghij"+str(i),"snippet":{"channelId":cid,"title":"Lab","publishedAt":"2026-12-10T00:00:00Z"},
                "status":{"privacyStatus":"private" if i==1 else "public"},"statistics":{"viewCount":"0","likeCount":"4"},
                "contentDetails":{"duration":"PT2M"}} for i,cid in enumerate(chat.R12_CREATOR_IDS)]}
        raise AssertionError("Unexpected endpoint")
    def test_public_only_and_missing_counts(self):
        r=chat.r12_creator_collect(lambda _:CREDENTIAL,self.router,NOW)
        self.assertEqual(r["state"],"PARTIAL")
        self.assertEqual(len(r["peers"]),5)
        self.assertEqual(r["peers"][1]["videos"],[])
        v=r["peers"][0]["videos"][0]
        self.assertEqual(v["views"],0)
        self.assertIsNone(v["comments"])
        self.assertFalse(r["publish_authorized"])
        self.assertFalse(r["send_authorized"])
        self.assertEqual(r["coverage"]["instagram"],"NOT_CONNECTED")
    def test_daily_owner_cache_and_no_repeat_calls(self):
        table=Table()
        with patch.object(chat,"r12_creator_collect",return_value={"state":"OBSERVED"}) as f:
            run=lambda:chat.r12_creator_operation(table,OWNER,NOW,lambda:(True,None,None))
            self.assertEqual(run(),run());f.assert_called_once()
    def test_disabled_and_inactive_never_call_provider(self):
        t=Table()
        self.assertEqual(chat.r12_creator_operation(t,OWNER,NOW,lambda:(False,None,None))["state"],"DISABLED")
        past=datetime(2026,12,13,12,tzinfo=chat.IST)
        self.assertEqual(chat.r12_creator_operation(t,OWNER,past,lambda:self.fail("no runtime call"))["state"],"INACTIVE")
        self.assertFalse(t.items)
    def test_exact_action(self):
        with self.assertRaises(ValueError):chat.r5_business_operation(Table(),OWNER,{"action":"r12_creator_refresh","channel":"arbitrary"},NOW)

    def test_scheduled_owner_scope_and_no_metrics_in_return(self):
        table=Table()
        with patch.dict("os.environ",{"ANALYTICS_LIVE_ENABLED":"true","ANALYTICS_OWNER":OWNER}):
            with patch.object(chat,"r12_creator_collect",return_value={"state":"OBSERVED","peers":[{"videos":[{"title":"private dashboard evidence"}]}]}) as f:
                run=lambda:chat.r12_creator_scheduled(table,NOW,lambda:(True,None,None))
                self.assertEqual(run(),{"status":"OBSERVED","peer_count":1,"video_count":1})
                self.assertEqual(run()["status"],"OBSERVED")
                f.assert_called_once()
            self.assertEqual(chat.r12_creator_cached(table,OWNER,NOW)["state"],"OBSERVED")
            self.assertEqual(chat.r12_creator_cached(table,"user#other",NOW)["state"],"NOT_CONFIGURED")
            self.assertEqual(chat.r5_business_operation(table,"user#other",{"action":"r12_creator_refresh"},NOW)["statusCode"],403)

    def test_editorial_recommendation_needs_two_distinct_recent_peers(self):
        v={"id":"abcdefghijk","url":"https://www.youtube.com/watch?v=abcdefghijk","title":"Docker troubleshooting","published_at":"2026-12-10T00:00:00Z","views":0}
        peers=[{"channel_id":"peer1","videos":[v]}]
        self.assertEqual(chat.r12_editorial_advice(peers,NOW)["state"],"INSUFFICIENT_EVIDENCE")
        peers.append({"channel_id":"peer2","videos":[dict(v,id="abcdefghijl",url="https://www.youtube.com/watch?v=abcdefghijl")]})
        r=chat.r12_editorial_advice(peers,NOW)
        self.assertEqual(r["state"],"PROPOSED")
        self.assertIn("Docker",r["proposed_topic"])
        self.assertFalse(r["publish_authorized"])
        peers[1]["videos"][0]["published_at"]="2026-10-01T00:00:00Z"
        self.assertEqual(chat.r12_editorial_advice(peers,NOW)["state"],"INSUFFICIENT_EVIDENCE")
