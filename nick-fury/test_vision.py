import json
import unittest
from datetime import datetime,timedelta
from unittest.mock import Mock,patch
import vision as v
import manager as m
import doctor_strange as d
from test_black_widow import Table,DAY

NOW=datetime.fromisoformat(DAY+"T17:00:00+05:30")
DONE=NOW+timedelta(minutes=1)
POST={"campaign":"test-campaign","channel":"LinkedIn","at":(NOW-timedelta(hours=80)).isoformat(),"state":"published","posted_id":"urn:li:share:123"}
MATCH={"campaign":"test-campaign","at":(NOW-timedelta(hours=70)).isoformat()}

def fixture():
    table=Table()
    plan=json.loads(table.rows[m.key_for(DAY)]["data"])
    m.advance(plan,NOW,lambda *a:None)
    table.rows[m.key_for(DAY)]["data"]=json.dumps(plan)
    legacy=Table()
    legacy.rows["friday#manager"]={"data":json.dumps({"posts":[POST]})}
    return table,legacy,plan

def calendar(now,posts):
    return {"state":"OBSERVED","active_events":1,"matched_bookings":1,"matches":[MATCH]}

def unavailable(now,posts):
    raise PermissionError()

class VisionTests(unittest.TestCase):
    def test_independent_attribution_and_history(self):
        table,legacy,plan=fixture()
        fn=Mock(side_effect=calendar)
        r=v.run(table,legacy,DAY,NOW,{"Calendly":fn,"HubSpot":unavailable},lambda:DONE)
        self.assertEqual(r["status"],"COMPLETE")
        self.assertEqual(r["matured_observations"],2)
        self.assertEqual(v.run(table,legacy,DAY,NOW,{"Calendly":fn},lambda:DONE)["status"],"ALREADY_CLAIMED")
        fn.assert_called_once()
        m.advance(plan,DONE,lambda day,stage:m.read_result(table,day,stage))
        self.assertEqual(plan["tasks"][7]["status"],"COMPLETE")
        self.assertEqual(plan["tasks"][5]["status"],"BLOCKED")
        table.rows[m.key_for(DAY)]["data"]=json.dumps(plan)
        history=d.performance_history(table,NOW+timedelta(days=1))
        self.assertEqual(len(history),2)
        self.assertEqual(history[0]["bookings"],1)
        self.assertIsNone(history[0]["wins"])
    def test_unavailable_sources_block(self):
        table,legacy,plan=fixture()
        result=v.run(table,legacy,DAY,NOW,{"Calendly":unavailable,"HubSpot":unavailable},lambda:DONE)
        self.assertEqual(result["status"],"BLOCKED")
        self.assertNotIn("matched_bookings",result["coverage"]["Calendly"])
    def test_duplicate_campaign_and_missing_ledger(self):
        table,legacy,plan=fixture()
        legacy.rows["friday#manager"]["data"]=json.dumps({"posts":[POST,POST]})
        self.assertEqual(v.campaigns(legacy,NOW),[])
        del legacy.rows["friday#manager"]
        report=v.build_report(table,legacy,plan,DAY,NOW,{"Calendly":calendar})
        self.assertIsNone(report["coverage"]["Calendly"]["matched_bookings"])
        self.assertEqual(report["metrics"],[])
    def test_new_hawkeye_delivery_attribution(self):
        table,legacy,plan=fixture()
        day=(NOW-timedelta(days=4)).date().isoformat()
        tag="ll-li-"+day
        d={"day":day,"channel":"LinkedIn","target":"linkedin-143744064","status":"PUBLISHED","campaign":tag,"provider_post_id":"urn:li:share:456","published_observed_at":(NOW-timedelta(days=4)).isoformat()}
        table.rows["nickfury#delivery#"+day+"#linkedin"]={"data":json.dumps(d)}
        def observed(now,posts):
            self.assertIn(tag,[p["campaign"] for p in posts])
            return {"state":"OBSERVED","matched_bookings":1,"matches":[{"campaign":tag,"at":(NOW-timedelta(days=3,hours=1)).isoformat()}]}
        report=v.build_report(table,legacy,plan,DAY,NOW,{"Calendly":observed})
        self.assertEqual(report["native_campaign_coverage"],"OBSERVED")
        self.assertTrue(any(x["reference"]==tag and x["bookings"]==1 for x in report["metrics"]))
        d["status"]="SUBMITTED";table.rows["nickfury#delivery#"+day+"#linkedin"]["data"]=json.dumps(d)
        self.assertEqual(v.native_campaigns(table,NOW)[0],[])
    def test_calendar_exact_tags_and_pagination(self):
        _,legacy,_=fixture()
        ssm=Mock()
        ssm.get_parameter.return_value={"Parameter":{"Type":"SecureString","Value":"fake"}}
        guest={"uri":"guest1","created_at":MATCH["at"],"tracking":{"utm_content":"test-campaign","utm_source":"linkedin","utm_campaign":"delivery_review","utm_medium":"organic_social"}}
        def read(service,path,token,body=None):
            if path=="users/me":return {"resource":{"scheduling_url":v.CAL,"uri":"https://api.calendly.com/users/test"}}
            if path.startswith("scheduled_events?"):return {"collection":[{"uri":"https://api.calendly.com/scheduled_events/test"}],"pagination":{}}
            return {"collection":[guest,guest,{**guest,"uri":"guest2","tracking":{**guest["tracking"],"utm_source":"youtube"}}],"pagination":{}}
        report=v.calendar(ssm,NOW,v.campaigns(legacy,NOW),read)
        self.assertEqual(report["matched_bookings"],1)
        self.assertNotIn("guest1",json.dumps(report))
        def paginated(service,path,token,body=None):
            result=read(service,path,token,body)
            if path.startswith("scheduled_events?"):result["pagination"]["next_page"]="more"
            return result
        with self.assertRaises(ValueError):v.calendar(ssm,NOW,v.campaigns(legacy,NOW),paginated)
    def test_crm_currency_and_exact_match(self):
        _,legacy,_=fixture();ssm=Mock()
        ssm.get_parameter.return_value={"Parameter":{"Type":"SecureString","Value":"fake"}}
        def row(n,amount,currency,description="[FRIDAY:test-campaign]"):
            return {"id":n,"properties":{"description":description,"closedate":MATCH["at"],"amount":amount,"deal_currency_code":currency}}
        rows=[row("1","1000.50","INR"),row("2","10","USD"),row("3",None,"INR"),row("4","900","INR","[FRIDAY:test-campaign] [FRIDAY:other]")]
        def read(service,path,token,body=None):
            if path=="account-info/v3/details":return {"portalId":"test"}
            self.assertEqual(body["filterGroups"][0]["filters"][0]["propertyName"],"hs_is_closed_won")
            return {"total":4,"results":rows}
        import hashlib
        with patch.object(v,"CRM_ID_HASH",hashlib.sha256(b"test").hexdigest()):
            report=v.crm(ssm,NOW,v.campaigns(legacy,NOW),read)
        self.assertEqual(report["matched_wins"],3)
        self.assertEqual(report["attributed_deal_value"],{"INR":"1000.50","USD":"10"})
        self.assertEqual(report["matched_deals_missing_value"],1)
    def test_tampered_report_rejected(self):
        table,legacy,plan=fixture()
        v.run(table,legacy,DAY,NOW,{"Calendly":calendar},lambda:DONE)
        key="nickfury#result#"+DAY+"#attribution"
        result=json.loads(table.rows[key]["data"])
        result["report"]["metrics"][0]["bookings"]=99
        table.rows[key]["data"]=json.dumps(result)
        m.advance(plan,DONE,lambda day,stage:m.read_result(table,day,stage))
        self.assertEqual(plan["tasks"][7]["status"],"EVIDENCE_REJECTED")

if __name__=="__main__":
    unittest.main()
