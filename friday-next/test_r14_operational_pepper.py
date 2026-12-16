import json
import unittest
from datetime import datetime
from unittest.mock import patch
import chat
from test_r12_content_execution_lane import Table, command

NOW=datetime(2026,12,22,8,tzinfo=chat.IST)
OWNER="user#test"


class R14Tests(unittest.TestCase):
    def test_research_continues_after_sprint_and_reserves_once(self):
        t=Table()
        with patch.dict("os.environ",{"ANALYTICS_OWNER":OWNER,"ANALYTICS_LIVE_ENABLED":"true"}):
            with patch.object(chat,"r12_creator_collect",return_value={"state":"OBSERVED"}) as collect:
                run=lambda:chat.r12_creator_operation(t,OWNER,NOW,lambda:(True,None,None))
                self.assertEqual(run(),run())
                collect.assert_called_once()
            self.assertEqual(chat.r12_creator_cached(t,OWNER,NOW)["state"],"OBSERVED")
            self.assertEqual(chat.r12_creator_cached(t,"user#other",NOW)["state"],"NOT_CONFIGURED")

    def test_voiceover_cue_sheet_is_bound_and_not_approved(self):
        r=chat.r12_lane_build(command(),{},NOW)
        self.assertTrue(chat.r12_lane_valid(r,"2026-12-22"))
        script=r["stages"][3]["evidence"]["output"]["voiceover_draft"]
        expected=script.pop("script_sha256")
        self.assertEqual(expected,chat.fingerprint(script))
        self.assertEqual(script["state"],"DRAFT_REQUIRES_TECHNICAL_REVIEW")
        self.assertTrue(script["delivery"]["faceless"])
        self.assertFalse(script["publish_authorized"])
        self.assertFalse(r["publication_authorized"])

    def test_daily_status_does_not_infer_success(self):
        t=Table()
        out=chat.r14_operational_status(t,NOW)
        self.assertEqual(out["status"],"UNOBSERVED")
        self.assertFalse(out["operational_acceptance"])
        self.assertFalse(t.items)
        day="2026-12-21"
        t.items["nickfury#delivery#"+day+"#r14-native-observation"]={"data":json.dumps({
            "schema":1,"day":day,"observed_at":day+"T19:30:00+05:30","campaign_state":"OBSERVED",
            "counts":{"RECEIPT_RECORDED":1},"budget_fresh":True,"legacy_disabled":True})}
        before=json.dumps(t.items,sort_keys=True)
        out=chat.r14_operational_status(t,NOW)
        self.assertEqual(out["days"][0]["hawkeye"]["counts"],{"RECEIPT_RECORDED":1})
        self.assertFalse(out["days"][0]["hawkeye"]["provider_readback_verified"])
        self.assertFalse(out["operational_acceptance"])
        self.assertEqual(before,json.dumps(t.items,sort_keys=True))


if __name__=="__main__":
    unittest.main()
