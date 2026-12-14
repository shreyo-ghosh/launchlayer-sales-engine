import copy
import json
import unittest
from datetime import datetime
from unittest.mock import patch
from botocore.exceptions import ClientError
import chat

NOW=datetime(2026,12,14,8,tzinfo=chat.IST)
OWNER="user#test"
DAY="2026-12-14"

class Table:
    def __init__(self):self.items={}
    def get_item(self,Key,ConsistentRead=True):
        return {"Item":copy.deepcopy(self.items[Key["pk"]])} if Key["pk"] in self.items else {}
    def put_item(self,Item,ConditionExpression=None,**kwargs):
        prior=self.items.get(Item["pk"])
        values=kwargs.get("ExpressionAttributeValues",{})
        if "#a" in (ConditionExpression or ""):
            if (not prior or prior["status"]!="RUNNING" or
                    prior["attempt"]!=values.get(":first",values.get(":attempt")) or
                    (":lease" in values and prior["lease_until"]!=values[":lease"])):
                raise ClientError({"Error":{"Code":"ConditionalCheckFailedException"}},"PutItem")
        if (ConditionExpression=="attribute_not_exists(pk)" and prior is not None) or (ConditionExpression=="#s=:s" and (not prior or prior["status"]!="RUNNING")):
            raise ClientError({"Error":{"Code":"ConditionalCheckFailedException"}},"PutItem")
        self.items[Item["pk"]]=copy.deepcopy(Item)

def command(topic="Docker and networking",pilot=True):
    return {"state":"EVIDENCE_LINKED","topic":topic,"topic_evidence":{"distinct_channels":2},
            "pilot_path":"launchlayer-operations/incident-lab/ep01" if pilot else None,
            "learner_questions":[],"experiment":{"variable":"hook"}}

class LaneTests(unittest.TestCase):
    def test_pilot_generates_outputs_but_not_publication(self):
        r=chat.r12_lane_build(command(),{"state":"OBSERVED"},NOW)
        self.assertTrue(chat.r12_lane_valid(r,DAY))
        self.assertEqual(r["state"],"DRAFTS_READY")
        self.assertEqual(len(r["stages"]),8)
        self.assertEqual(r["stages"][3]["state"],"COMPLETE")
        self.assertEqual(r["stages"][4]["state"],"REVIEW_REQUIRED")
        self.assertEqual(r["final_media"],"UNVERIFIED")
        self.assertFalse(r["publication_authorized"])
        self.assertFalse(r["send_authorized"])
    def test_unsupported_topic_fails_closed(self):
        r=chat.r12_lane_build(command("Unsupported topic",False),{},NOW)
        self.assertEqual(r["state"],"BLOCKED_PRODUCTION")
        self.assertEqual(r["stages"][3]["state"],"BLOCKED")
        self.assertEqual(r["stages"][6]["state"],"BLOCKED")
    def test_tamper_and_missing_dependency_rejected(self):
        r=chat.r12_lane_build(command(),{},NOW)
        r["stages"][3]["state"]="DRAFT_READY"
        self.assertFalse(chat.r12_lane_valid(r,DAY))
        r=chat.r12_lane_build(command(),{},NOW)
        r["stages"][3]["evidence"]["inputs"]={}
        r["stages"][3]["evidence_sha256"]=chat.fingerprint(r["stages"][3]["evidence"])
        self.assertFalse(chat.r12_lane_valid(r,DAY))
    def test_wait_and_idempotency_and_owner_scope(self):
        t=Table()
        with patch.dict("os.environ",{"ANALYTICS_OWNER":OWNER,"ANALYTICS_LIVE_ENABLED":"true"}):
            self.assertEqual(chat.r12_lane_execute(t,OWNER,NOW)["state"],"WAITING_RESEARCH")
            self.assertFalse(t.items)
            self.assertEqual(chat.r12_lane_execute(t,"user#other",NOW)["state"],"NOT_CONFIGURED")
            t.items[OWNER+"#r12-creator-intelligence#"+DAY]={"data":json.dumps({"state":"OBSERVED"})}
            with patch.object(chat,"r12_daily_command",return_value=command()) as build:
                first=chat.r12_lane_execute(t,OWNER,NOW)
                second=chat.r12_lane_execute(t,OWNER,NOW)
                self.assertEqual(first,second)
                build.assert_called_once()
                self.assertEqual(chat.r12_lane_scheduled(t,NOW)["status"],"DRAFTS_READY")
            self.assertEqual(chat.r12_lane_cached(t,"user#other",NOW)["state"],"NOT_CONFIGURED")
    def test_uncertain_reservation_never_reexecutes(self):
        t=Table()
        t.items[OWNER+"#r12-creator-intelligence#"+DAY]={"data":json.dumps({"state":"OBSERVED"})}
        t.items[OWNER+"#r12-content-execution#"+DAY]={"status":"RUNNING","data":"{}"}
        with patch.dict("os.environ",{"ANALYTICS_OWNER":OWNER}),patch.object(chat,"r12_daily_command") as build:
            self.assertEqual(chat.r12_lane_execute(t,OWNER,NOW)["state"],"RUNNING_OR_UNCERTAIN")
            build.assert_not_called()

    def test_expired_first_lease_only_and_late_writer_fenced(self):
        t=Table()
        pk=OWNER+"#r12-content-execution#"+DAY
        t.items[OWNER+"#r12-creator-intelligence#"+DAY]={"data":json.dumps({"state":"OBSERVED"})}
        with patch.dict("os.environ",{"ANALYTICS_OWNER":OWNER}),patch.object(chat,"r12_daily_command",return_value=command()) as build:
            for attempt,offset in [(1,1),(2,-1)]:
                t.items[pk]={"status":"RUNNING","data":"{}","attempt":attempt,"lease_until":int(NOW.timestamp())+offset}
                self.assertEqual(chat.r12_lane_execute(t,OWNER,NOW)["state"],"RUNNING_OR_UNCERTAIN")
            build.assert_not_called()
            t.items[pk]["attempt"]=1
            self.assertEqual(chat.r12_lane_execute(t,OWNER,NOW)["state"],"DRAFTS_READY")
            self.assertEqual(t.items[pk]["attempt"],2)
            del t.items[pk]
            def takeover(*args):
                t.items[pk]["attempt"]=2
                return command()
            build.side_effect=takeover
            with self.assertRaises(ClientError):
                chat.r12_lane_execute(t,OWNER,NOW)
            self.assertEqual(t.items[pk]["status"],"RUNNING")

    def test_all_five_templates_have_complete_draft_and_no_publication(self):
        for topic in chat.R12_PRODUCTION_TEMPLATES:
            with self.subTest(topic=topic):
                r=chat.r12_lane_build(command(topic,False),{},NOW)
                self.assertTrue(chat.r12_lane_valid(r,DAY))
                self.assertEqual(r["state"],"DRAFTS_READY")
                pack=r["stages"][3]["evidence"]["output"]
                self.assertEqual(len(pack["shorts"]),3)
                self.assertTrue(pack["diagram"] and pack["narration"] and pack["acceptance"])
                self.assertEqual(r["stages"][4]["state"],"REVIEW_REQUIRED")
                self.assertFalse(pack["publish_authorized"])
                self.assertFalse(r["publication_authorized"])
        self.assertEqual(chat.r12_production_pack("Cloud cost and infrastructure")["lab_kind"],"SYNTHETIC_BILLING")
