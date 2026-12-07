import json
import unittest
from datetime import datetime
from unittest.mock import MagicMock
from botocore.exceptions import ClientError
import spiderman as s

def valid():
    return [{"channel":ch,"title":ch+" hook","copy":("Check your deployment and review your team ownership. "*10 if ch=="LinkedIn" else "Review your deployment readiness before changing infrastructure. A small scoped review can uncover gaps. ")+ "Would a focused review help?",
             "cards":[] if ch=="LinkedIn" else ["Check current team ownership","Review the deployment process","Plan a reversible improvement","Discuss a focused review"]} for ch in s.CHANNELS]

class SpiderManTests(unittest.TestCase):
    def test_three_channels(self):
        self.assertEqual(len(s.validate(json.dumps(valid()))),3)
    def test_reject_bad_content(self):
        for field,value in [("copy","We guarantee 50% savings?"),("cards",["short"]),("title","https://example.com")]:
            items=valid();items[0][field]=value
            with self.assertRaises(ValueError):
                s.validate(json.dumps(items))
    def test_daily_reservation_and_private_review(self):
        table=MagicMock();model=MagicMock(return_value=json.dumps(valid()))
        now=datetime(2026,12,7,9,tzinfo=s.IST)
        result=s.run(table,now,model,"test-model")
        self.assertEqual(result["status"],"REVIEW_REQUIRED")
        self.assertEqual(result["draft_count"],3)
        self.assertEqual(table.put_item.call_args.kwargs["Item"]["pk"],s.LATEST)
        self.assertIn("Iron Man",json.loads(table.put_item.call_args.kwargs["Item"]["data"])["quality"])
        model.assert_called_once()
        table.put_item.side_effect=ClientError({"Error":{"Code":"ConditionalCheckFailedException"}},"PutItem")
        self.assertEqual(s.run(table,now,model,"test-model")["status"],"ALREADY_ATTEMPTED")
        model.assert_called_once()
    def test_failure_no_automatic_retry(self):
        table=MagicMock();model=MagicMock(side_effect=ValueError("private upstream detail"))
        result=s.run(table,datetime(2026,12,7,tzinfo=s.IST),model,"test")
        self.assertEqual(result["status"],"GENERATION_FAILED")
        self.assertNotIn("private upstream detail",str(table.put_item.call_args))
        model.assert_called_once()
    def test_recurring_briefs(self):
        self.assertNotEqual(s.brief_for(datetime(2026,12,7)),s.brief_for(datetime(2026,12,8)))

if __name__=="__main__":
    unittest.main()
