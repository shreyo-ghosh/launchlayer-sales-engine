import json
import unittest
from datetime import datetime
from unittest.mock import Mock, patch
from botocore.exceptions import ClientError
import black_widow as b
import manager as m

NOW=datetime.fromisoformat("2026-12-08T07:20:00+05:30")
DONE=datetime.fromisoformat("2026-12-08T07:21:00+05:30")
DAY="2026-12-08"

def hit(ident,title,age=3600,points=20,comments=5):
    return {"objectID":str(ident),"title":title,"created_at_i":int(NOW.timestamp())-age,
            "points":points,"num_comments":comments}

class Table:
    def __init__(self):
        plan=m.make_plan(NOW,{})
        m.advance(plan,NOW,lambda d,s:None)
        self.rows={m.key_for(DAY):{"pk":m.key_for(DAY),"data":json.dumps(plan),"rev":1}}
    def get_item(self,Key,**kwargs):
        return {"Item":self.rows[Key["pk"]]} if Key["pk"] in self.rows else {}
    def put_item(self,Item,ConditionExpression=None,**kwargs):
        k=Item["pk"]
        if ConditionExpression=="attribute_not_exists(pk)" and k in self.rows:
            raise ClientError({"Error":{"Code":"ConditionalCheckFailedException"}},"PutItem")
        if ConditionExpression=="#s = :s" and self.rows[k]["status"]!=kwargs["ExpressionAttributeValues"][":s"]:
            raise ClientError({"Error":{"Code":"ConditionalCheckFailedException"}},"PutItem")
        self.rows[k]=Item

def search(topic,now,buyer=False):
    if buyer:
        return [hit(7,"Ask HN: looking for an AWS consultant"),hit(8,"Ask HN: learning Terraform")]
    return [hit(1,"AWS cost monitoring lessons"),hit(2,"Terraform state practices",points=40),
            hit(3,"Kubernetes changes",age=8*86400),hit(4,"Unrelated discussion"),hit(5,"DevOps notes",points=2)]

class ResearchTests(unittest.TestCase):
    def test_publisher_isolated_from_trends_news_and_buyers(self):
        def item(host,day="07"):
            return (f"<item><title>Looking for an AWS consultant</title><link>https://{host}/blog/article/</link>"
                    f"<pubDate>{day} Dec 2026 11:00:00 GMT</pubDate></item>")
        host="www.lastweekinaws.com"
        xml=("<rss><channel>"+item(host)*2+item("other.example")+item("user@"+host)
             +item(host,"09")+item(host,"01")+"</channel></rss>").encode()
        empty=lambda *args:[]
        with patch.object(b,"get",side_effect=lambda url:xml if url in b.PUBLISHERS.values() else b"<rss/>"):
            report=b.research(NOW,empty,dev=empty)
        self.assertEqual(report["coverage"]["publisher:Last Week in AWS"],"OK")
        row,=report["publisher_commentary"]
        self.assertEqual(row["type"],"publisher_commentary")
        self.assertEqual(row["source"],"Last Week in AWS")
        for key in ("discussions","buyer_candidates","official_updates"):
            self.assertEqual(report[key],[])
        self.assertEqual(b.run(Table(),DAY,NOW,lambda now:report,lambda:DONE)["status"],"BLOCKED")

    def test_bad_publisher_does_not_block_discussions(self):
        with patch.object(b,"get",return_value=b"<html/>"):
            report=b.research(NOW,search,dev=lambda *args:[])
        self.assertEqual(report["coverage"]["publisher:Last Week in AWS"],"UNAVAILABLE")
        self.assertEqual(report["publisher_commentary"],[])
        self.assertTrue(report["discussions"])

    def test_rank_dedup_freshness_buyer_separation(self):
        result=b.research(NOW,search,lambda *args:[],lambda *args:[])
        self.assertEqual([x["title"] for x in result["discussions"]],["Terraform state practices","AWS cost monitoring lessons"])
        self.assertEqual(len(result["buyer_candidates"]),1)
        self.assertEqual(result["buyer_candidates"][0]["type"],"buyer_candidate")
        self.assertEqual(result["competitor_analysis"],"NOT_CONNECTED")
    def test_dev_is_separate_and_dated(self):
        def dev(tag,now):
            return [{"title":"DevOps delivery lessons","url":"https://dev.to/example/lesson","tag_list":["devops"],
                     "public_reactions_count":80,"comments_count":4,"published_timestamp":NOW.isoformat()}]
        result=b.research(NOW,search,lambda *args:[],dev)
        self.assertEqual([x["source"] for x in result["discussions"]],["Hacker News","DEV Community","Hacker News"])
        self.assertEqual(result["discussions"][1]["reactions"],80)
    def test_handoff(self):
        table=Table()
        fn=Mock(side_effect=lambda now:b.research(now,search,lambda *args:[],lambda *args:[]))
        r=b.run(table,DAY,NOW,fn,lambda:DONE)
        self.assertEqual(r["status"],"COMPLETE")
        self.assertEqual(b.run(table,DAY,NOW,fn,lambda:DONE)["status"],"ALREADY_CLAIMED")
        fn.assert_called_once()
        plan=json.loads(table.rows[m.key_for(DAY)]["data"])
        m.advance(plan,DONE,lambda d,s:m.read_result(table,d,s))
        self.assertEqual(plan["tasks"][0]["status"],"COMPLETE")
        self.assertEqual(plan["tasks"][1]["status"],"WAITING")
        m.advance(plan,datetime.fromisoformat(DAY+"T08:00:00+05:30"),lambda d,s:m.read_result(table,d,s))
        self.assertEqual(plan["tasks"][1]["status"],"ASSIGNED")
    def test_no_fake_success(self):
        table=Table()
        r=b.run(table,DAY,NOW,lambda now:b.research(now,lambda *args:[],lambda *args:[],lambda *args:[]),lambda:DONE)
        self.assertEqual(r["status"],"BLOCKED")
        plan=json.loads(table.rows[m.key_for(DAY)]["data"])
        m.advance(plan,DONE,lambda d,s:m.read_result(table,d,s))
        self.assertEqual(plan["tasks"][0]["status"],"BLOCKED")
        self.assertEqual(plan["summary"]["complete"],0)
    def test_no_assignment_no_network(self):
        table=Table();table.rows.clear();fn=Mock()
        self.assertEqual(b.run(table,DAY,NOW,fn)["status"],"NO_ASSIGNMENT")
        fn.assert_not_called()
    def test_source_failure_visible(self):
        def fail(*args): raise OSError("network")
        result=b.research(NOW,fail,fail,fail)
        self.assertEqual(set(result["coverage"].values()),{"UNAVAILABLE"})
        self.assertEqual(result["discussions"],[])
    def test_report_tamper_rejected(self):
        table=Table()
        b.run(table,DAY,NOW,lambda now:b.research(now,search,lambda *args:[],lambda *args:[]),lambda:DONE)
        key="nickfury#result#"+DAY+"#research"
        value=json.loads(table.rows[key]["data"]);value["report"]["discussions"][0]["title"]="tampered"
        table.rows[key]["data"]=json.dumps(value)
        plan=json.loads(table.rows[m.key_for(DAY)]["data"])
        m.advance(plan,DONE,lambda d,s:m.read_result(table,d,s))
        self.assertEqual(plan["tasks"][0]["status"],"EVIDENCE_REJECTED")

if __name__=="__main__":
    unittest.main()
