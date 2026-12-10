"""Owner walkthrough gaps: social offer UTMs, calendar bound, yesterday reconcile."""
import os
import sys
import types
import unittest
from datetime import datetime,timedelta
from unittest.mock import Mock,patch
import hawkeye as h
import vision as v

NOW=datetime.fromisoformat("2026-12-10T11:00:00+05:30")

def offer(source,medium,content="r5-cost-assessment",campaign="r5_offer"):
    return {"utm_source":source,"utm_medium":medium,"utm_campaign":campaign,"utm_content":content}

class SocialOfferUtmTests(unittest.TestCase):
    def test_10x_pack_links_classify(self):
        for source,medium in (("youtube","long_form"),("youtube","shorts"),("instagram","reels"),("instagram","stories"),
                              ("linkedin","carousel"),("linkedin","organic_social"),("linkedin","social"),("website","website")):
            self.assertEqual(v.classify_offer(offer(source,medium),NOW.isoformat(),NOW),"cloud_cost_assessment",(source,medium))
        self.assertEqual(v.classify_offer(offer("instagram","reels","r5-partner-pilot"),NOW.isoformat(),NOW),"agency_partnership")

    def test_untrusted_or_mismatched_utms_do_not_classify(self):
        for tags in (offer("tiktok","social"),offer("youtube","cpc"),offer("website","social"),offer("youtube","shorts",campaign="delivery_review"),
                     offer("youtube","shorts","other-tag"),{"utm_campaign":"r5_offer","utm_content":"r5-cost-assessment"},None):
            self.assertIsNone(v.classify_offer(tags,NOW.isoformat(),NOW),tags)
        self.assertIsNone(v.classify_offer(offer("youtube","shorts"),(NOW+timedelta(minutes=1)).isoformat(),NOW))

class CalendarBoundTests(unittest.TestCase):
    def reader(self,count,next_page=None):
        events=[{"uri":"https://api.calendly.com/scheduled_events/E"+str(i)} for i in range(count)]
        def read(kind,path,token):
            if path=="users/me":return {"resource":{"scheduling_url":v.CAL,"uri":"https://api.calendly.com/users/U1"}}
            if path.startswith("scheduled_events?"):return {"collection":events,"pagination":{"next_page":next_page} if next_page else {}}
            event=path.split("/")[1]
            source="youtube" if event=="E3" else "website"
            medium="shorts" if source=="youtube" else "website"
            return {"collection":[{"uri":"https://api.calendly.com/invitees/"+event,"created_at":NOW.isoformat(),"tracking":offer(source,medium)}] if event in ("E3","E30") else [],"pagination":{}}
        return read

    def test_more_than_25_events_are_all_read(self):
        with patch.object(v,"credential",return_value="token"):
            r=v.calendar(None,NOW,[],read=self.reader(40))
        self.assertEqual((r["active_events"],r["offer_bookings"]),(40,2))
        self.assertEqual(sorted(m["source"] for m in r["offer_matches"]),["website","youtube"])

    def test_incomplete_window_still_fails_closed(self):
        with patch.object(v,"credential",return_value="token"):
            with self.assertRaisesRegex(ValueError,"calendar window exceeds bound"):
                v.calendar(None,NOW,[],read=self.reader(5,next_page="https://api.calendly.com/scheduled_events?page_token=x"))
            with self.assertRaisesRegex(ValueError,"calendar window exceeds bound"):
                v.calendar(None,NOW,[],read=self.reader(v.MAX_CALENDAR_EVENTS+1))

class HawkeyeReconcileDayTests(unittest.TestCase):
    def run_handler(self,event):
        class Fixed(datetime):
            @classmethod
            def now(cls,tz=None):return NOW.astimezone(tz) if tz else NOW.replace(tzinfo=None)
        boto3=types.ModuleType("boto3");client=Mock()
        client.describe_rule.return_value={"State":"DISABLED"}
        client.get_parameter.side_effect=KeyError("no provider in tests")
        boto3.client=lambda name,**kw:client;boto3.resource=lambda name,**kw:Mock()
        with patch.dict(sys.modules,{"boto3":boto3}),patch.dict(os.environ,{"WORKFLOW_TABLE":"wf"}),patch.object(h,"datetime",Fixed):
            return h.handler(event,None)

    def test_reconcile_accepts_today_and_yesterday_only(self):
        today=NOW.date()
        for offset in (0,1):
            r=self.run_handler({"action":"hawkeye_reconcile","day":(today-timedelta(days=offset)).isoformat()})
            self.assertEqual(r["status"],"BLOCKED",offset)
        for offset in (2,-1):
            self.assertEqual(self.run_handler({"action":"hawkeye_reconcile","day":(today-timedelta(days=offset)).isoformat()}),{"status":"REJECTED"})

    def test_other_actions_stay_today_only(self):
        yesterday=(NOW.date()-timedelta(days=1)).isoformat()
        for event in ({"action":"hawkeye_preflight","day":yesterday},{"action":"hawkeye_publish_linkedin","day":yesterday,"draft_fingerprint":"a"*64},
                      {"action":"hawkeye_auto_publish","day":yesterday}):
            self.assertEqual(self.run_handler(event),{"status":"REJECTED"},event["action"])

if __name__=="__main__":
    unittest.main()
