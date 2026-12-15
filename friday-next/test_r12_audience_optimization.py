import json
import unittest
from datetime import datetime,timedelta
from unittest.mock import patch
from urllib.parse import urlsplit,parse_qs
import chat

NOW=datetime(2026,12,17,8,tzinfo=chat.IST)
OWNER="user#test"
PUB=NOW-timedelta(hours=24)

class Table:
    def __init__(self):self.items={}
    def get_item(self,Key,ConsistentRead=True):
        return {"Item":self.items[Key["pk"]]} if Key["pk"] in self.items else {}
    def put_item(self,Item,ConditionExpression=None,**kwargs):
        if ConditionExpression=="attribute_not_exists(pk)":assert Item["pk"] not in self.items
        self.items[Item["pk"]]=Item

def post(i="abcdefghijk",variant="FAILURE_FIRST"):
    return {"channel":"YouTube","post_id":i,"format":"SHORT","episode":"ep01","variant":variant,"published_at":PUB.isoformat()}

def plan(posts,at=NOW):
    obs=[{"id":p["post_id"],"metrics":{"views":v},"growth":{"published_at":p["published_at"],"format":"VIDEO_UNCLASSIFIED","source":"native_social_metrics_v1"}} for p,v in posts]
    return {"previous_day_social":{"day":at.astimezone(chat.IST).date().isoformat(),"channels":{"YouTube":{"state":"OBSERVED","trajectory":[{"observed_at":at.isoformat(),"posts":obs}]}}}}

class OptimizationTests(unittest.TestCase):
    def test_screening_needs_comparable_sample_and_never_claims_format(self):
        def video(i,views,duration="PT45S",age=48):
            return {"id":"id"+str(i),"url":"https://www.youtube.com/watch?v=id"+str(i),"published_at":(NOW-timedelta(hours=age)).isoformat(),"duration":duration,"views":views}
        peers=[{"channel_id":"peer","videos":[video(1,100),video(2,100),video(3,120),video(4,300),video(5,999,"PT10M"),video(6,999,age=1)]}]
        r=chat.r12_peer_signals(peers,NOW)
        self.assertEqual(len(r["candidates"]),1)
        self.assertEqual(r["candidates"][0]["ratio"],3)
        self.assertEqual(r["candidates"][0]["format"],"UNCONFIRMED")
        self.assertEqual(chat.r12_peer_signals([{"channel_id":"peer","videos":peers[0]["videos"][:3]}],NOW)["state"],"INSUFFICIENT_COMPARABLE_SAMPLE")
        self.assertIsNone(chat.r12_duration_seconds("PT0S"))

    def test_smaller_discovery_bounded_and_public(self):
        cid="UC"+"a"*22
        calls=[]
        def read(url,headers=None,form=None):
            if form:return {"access_token":"token"}
            q=parse_qs(urlsplit(url).query);endpoint=urlsplit(url).path.split("/")[-1];calls.append(endpoint)
            if endpoint=="channels" and q.get("mine")==["true"]:return {"items":[{"id":chat.YT_CHANNEL}]}
            if endpoint=="search":return {"items":[{"id":{"channelId":cid}}]}
            if endpoint=="channels":return {"items":[{"id":cid,"statistics":{"subscriberCount":"500"},"snippet":{"title":"Test peer"},"contentDetails":{"relatedPlaylists":{"uploads":"UUdemo"}}}]}
            if endpoint=="playlistItems":return {"items":[{"contentDetails":{"videoId":"abcdefghijk"}}]}
            if endpoint=="videos":return {"items":[{"id":"abcdefghijk","snippet":{"channelId":cid,"title":"Docker troubleshooting","publishedAt":PUB.isoformat()},"status":{"privacyStatus":"public"},"statistics":{"viewCount":"5"},"contentDetails":{"duration":"PT30S"}}]}
            raise AssertionError(endpoint)
        r=chat.r12_small_peers_collect(lambda _:json.dumps({"client_id":"c","client_secret":"s","refresh_token":"r"}),read,NOW)
        self.assertEqual(r["state"],"OBSERVED")
        self.assertEqual(len(r["peers"]),1)
        self.assertEqual(calls.count("search"),1)
        self.assertFalse(r["publish_authorized"])

    def test_registration_owner_confirmation_and_immutable_identity(self):
        t=Table()
        with patch.dict("os.environ",{"ANALYTICS_OWNER":OWNER}):
            body={"action":"r12_post_register","post":post(),"confirm":True}
            self.assertEqual(chat.r12_post_register(t,"user#other",body,NOW)["statusCode"],403)
            self.assertEqual(json.loads(chat.r12_post_register(t,OWNER,body,NOW)["body"])["state"],"RECORDED")
            self.assertEqual(json.loads(chat.r12_post_register(t,OWNER,body,NOW)["body"])["state"],"ALREADY_RECORDED")
            self.assertEqual(chat.r12_post_register(t,OWNER,{**body,"post":post(variant="EXPLANATION_FIRST")},NOW)["statusCode"],409)
            with self.assertRaises(ValueError):chat.r12_post_register(t,OWNER,{**body,"confirm":False},NOW)

    def test_native_matched_checkpoint_and_missing_unknown(self):
        p=post();other=post("abcdefghijl");mismatch=post("abcdefghijm")
        wrong={**mismatch,"published_at":(PUB-timedelta(hours=2)).isoformat()}
        r=chat.r12_campaign_report({"a":p,"b":other,"c":mismatch},[plan([(p,0),(wrong,99)])],NOW)
        self.assertEqual(r["posts"][0]["checkpoints"]["24"]["metrics"]["views"],0)
        self.assertEqual(r["posts"][1]["checkpoints"],{})
        self.assertEqual(r["posts"][2]["checkpoints"],{})
        self.assertEqual(r["short_reel_views_by_age"]["24"]["observed_views"],0)
        self.assertFalse(r["short_reel_views_by_age"]["24"]["complete"])
        self.assertIsNone(r["short_reel_views_by_age"]["72"]["observed_views"])
        self.assertFalse(r["publish_authorized"])
        self.assertEqual(r["comparisons"],[])

    def test_descriptive_comparison_minimum_three_each(self):
        ps=[post("abcdefghij"+str(i),"FAILURE_FIRST" if i<3 else "EXPLANATION_FIRST") for i in range(6)]
        a=plan([(p,i*10) for i,p in enumerate(ps[:3])])
        b=plan([(p,i*10+50) for i,p in enumerate(ps[3:])])
        r=chat.r12_campaign_report({p["post_id"]:p for p in ps},[a,b],NOW)
        self.assertEqual(len(r["comparisons"]),1)
        self.assertEqual(r["comparisons"][0]["state"],"DESCRIPTIVE_ONLY")
        self.assertEqual(r["comparisons"][0]["sample_counts"],{"FAILURE_FIRST":3,"EXPLANATION_FIRST":3})
        self.assertEqual(r["hook_review"],[])

    def test_paired_hook_review_requires_consistent_direction_and_same_posts(self):
        ps=[post("abcdefghij"+str(i),"FAILURE_FIRST" if i<4 else "EXPLANATION_FIRST") for i in range(8)]
        later=NOW+timedelta(hours=48)
        def report(late_first,offset=0):
            samples=[plan([(p,10) for p in ps[:3]]),plan([(p,20) for p in ps[4:7]]),
                     plan([(p,late_first) for p in ps[offset:offset+3]],later),
                     plan([(p,50) for p in ps[4:7]],later)]
            return chat.r12_campaign_report({p["post_id"]:p for p in ps},samples,later)
        review=report(30)["hook_review"][0]
        self.assertEqual(review["candidate_for_retest"],"EXPLANATION_FIRST")
        self.assertFalse(review["publish_authorized"])
        for value in (50,60):
            self.assertIsNone(report(value)["hook_review"][0]["candidate_for_retest"])
        shifted=report(30,1)
        self.assertEqual(len(shifted["comparisons"]),2)
        self.assertEqual(shifted["hook_review"],[])
