import unittest
from unittest.mock import patch
from datetime import datetime
from src import friday_cloud as f


class Review(unittest.TestCase):
    @patch.object(f, "read", side_effect=OSError())
    def test_missing_data_and_instruction(self, read):
        d = dict(posts=[dict(channel="LinkedIn", state="published", latest=None, title="Baseline")],
                 orders=[dict(status="queued", channel="Instagram", message="focus containers")])
        now = datetime(2026, 12, 7, tzinfo=f.IST)
        f.review(d, now, None)
        f.review(d, now, None)
        self.assertEqual(len(d["history"]), 1)
        self.assertEqual(d["focus"], {"Instagram": "containers"})
        self.assertEqual(len(f.TEAM), 8)
        self.assertIn("unknown", d["journal"])

    @patch.object(f, "read")
    def test_foreign_target_rejected(self, read):
        post = dict(channel="LinkedIn", group="1"*24)
        read.return_value = f.json.dumps(dict(success=True, postGroupId=post["group"],
                                               platforms=["linkedin-other"], status="published"))
        with self.assertRaises(ValueError):
            f.delivery(post, "test")

    @patch.object(f.urllib.request, "urlopen")
    @patch.object(f, "read")
    def test_capacity_and_once(self, read, send):
        import io
        now = datetime(2026,12,7,13,tzinfo=f.IST)
        data = dict(posts=[dict(channel="LinkedIn", state="published", title="Previous", at=now.isoformat())])
        q = dict(monthlyPosts=dict(remaining=9,periodEnd="2027-01-01T00:00:00Z",resetAt="January"),
                 scheduledPosts=dict(remaining=0),scheduleHorizon=dict(maxScheduledDate="2026-12-14T23:00:00Z"))
        read.side_effect = lambda *args: f.json.dumps(dict(context=dict(quotas=q,features=dict(publishing=True),plan=dict(key="starter"))))
        self.assertIn("0 schedule", f.replenish(data,now,"test",None))
        q["scheduledPosts"]["remaining"]=1
        q["monthlyPosts"]["remaining"]=0
        self.assertIn("Native credentials", f.replenish(data,now,"test",None))
        q["monthlyPosts"]["remaining"]=9
        self.assertIn("reconciliation", f.replenish(data,now,"test",lambda _:False))
        send.assert_not_called()
        send.return_value=io.BytesIO(f.json.dumps(dict(postGroupId="a"*24,scheduledTime="2026-12-14T04:30:00Z")).encode())
        f.replenish(data,now,"test",lambda _:True)
        f.replenish(data,now,"test",lambda _:True)
        send.assert_called_once()
        self.assertEqual(f.json.loads(send.call_args.args[0].data)["platforms"],["linkedin-143744064"])

    @patch.object(f, "read")
    def test_video_history(self, read):
        p=dict(channel="YouTube", state="published", posted_id="v", title="Test", latest=None, at="2026-12-06T00:00:00Z")
        now=datetime(2026,12,7,7,tzinfo=f.IST)
        xml="<feed><entry><channelId>UCOafZATka7QRig0GFKX9n6w</channelId><videoId>v</videoId><statistics views='130'/></entry></feed>"
        read.return_value=xml
        f.youtube_review([p],now)
        self.assertEqual(p["checkpoints"]["24"]["views"],130)
        read.return_value=xml.replace("130","146")
        self.assertIn("+16", f.youtube_review([p],now+f.timedelta(days=1))[0])
        read.return_value=xml.replace("UCOaf","other")
        self.assertFalse(f.youtube_review([p],now))
        self.assertEqual(p["latest"]["views"],146)

    @patch.object(f,"read")
    def test_attribution(self, read):
        now=datetime(2026,12,9,tzinfo=f.IST)
        p=dict(channel="LinkedIn",campaign="li-test",state="published",at="2026-12-07T10:00:00+05:30")
        user=dict(resource=dict(uri="example",scheduling_url="https://calendly.com/launchlayer-techh"))
        events=dict(pagination={},collection=[dict(uri="https://api.calendly.com/scheduled_events/123")])
        tags=dict(utm_content="li-test",utm_source="linkedin",utm_medium="organic_social",utm_campaign="delivery_review")
        guests=dict(pagination={},collection=[dict(tracking=tags,created_at=now.isoformat(),email="private"),
            dict(tracking=None),dict(tracking=tags,created_at="2026-12-01T00:00:00Z")])
        read.side_effect=[f.json.dumps(x) for x in [user,events,guests]]
        self.assertIn("1 tagged", f.bookings([p],"test",now))
        self.assertNotIn("private",str(p))
        events["pagination"]["next_page"]="another"
        read.side_effect=[f.json.dumps(x) for x in [user,events]]
        with self.assertRaises(ValueError):
            f.bookings([p],"test",now)
        self.assertEqual(p["latest"]["bookings"],1)

    def test_booking_decisions(self):
        now=datetime(2026,12,12,tzinfo=f.IST)
        def post(topic,n):
            return dict(channel="LinkedIn",state="published",topic=topic,booking_window=dict(count=n,checked=now.isoformat()))
        for a,b in [(0,0),(1,1)]:
            self.assertIsNone(f.editorial_choice(dict(posts=[post("rollback",a),post("containers",b)]),now)[0])
        d=dict(posts=[post("rollback",0),post("containers",1)])
        self.assertEqual(f.editorial_choice(d,now)[0],"containers")
        self.assertIsNone(f.editorial_choice(d,now+f.timedelta(days=1))[0])
        d["focus"]={"LinkedIn":"cloud cost"}
        self.assertEqual(f.editorial_choice(d,now)[0],"cloud cost")

    @patch.object(f.urllib.request, "urlopen")
    @patch.object(f,"read")
    def test_video_slots(self, read, send):
        import io
        from pathlib import Path
        now=datetime(2026,12,10,tzinfo=f.IST)
        q=dict(scheduleHorizon=dict(maxScheduledDate="2026-12-17T00:00:00Z"),monthlyPosts=dict(periodEnd="2027-01-01T00:00:00Z"))
        for channel in ("Instagram","YouTube"):
            p=dict(channel=channel,state="scheduled",at="2026-12-09T19:00:00+05:30")
            d=dict(posts=[p])
            self.assertIsNone(f.video_slot(d,now,q))
            p["state"]="published"
            slot=f.video_slot(d,now,q)
            read.return_value=b"mismatch"
            self.assertIn("checksum",f.submit_video(d,slot,{},None))
            read.return_value=(Path(__file__).resolve().parents[1]/"docs/videos/cost.mp4").read_bytes()
            send.return_value=io.BytesIO(f.json.dumps(dict(postGroupId="f"*24,scheduledTime=slot[1].isoformat())).encode())
            f.submit_video(d,slot,{},lambda _:True)
            payload=f.json.loads(send.call_args.args[0].data)
            self.assertEqual(payload["platforms"],[f.PAGES[channel]])
            self.assertIn(channel.lower(),payload["platformSettings"])
            self.assertIsNone(f.video_slot(d,now,q))
            d["posts"][-1]["state"]="published"
            q["scheduleHorizon"]["maxScheduledDate"]="2026-12-24T00:00:00Z"
            self.assertEqual(f.video_slot(d,now+f.timedelta(days=7),q)[2][0],"probes")

    @patch.object(f.urllib.request, "urlopen")
    def test_sales(self, send):
        import io
        now=datetime(2026,12,10,tzinfo=f.IST)
        p=dict(state="published",campaign="li-one",at="2026-12-07T10:00:00+05:30")
        rows=[dict(properties=dict(description=tag,closedate=now.isoformat(),deal_currency_code="INR",amount="900")) for tag in ["[FRIDAY:li-one]","[FRIDAY:li-one] [FRIDAY:li-two]","private"]]
        def response(d):
            return io.BytesIO(f.json.dumps(d).encode())
        info=dict(portalId=123)
        send.side_effect=[response(info)]
        with self.assertRaises(ValueError):
            f.sales_review([p],"test",now)
        send.side_effect=[response(info),response(dict(total=3,results=rows))]
        with patch.object(f.hashlib,"sha256") as sha:
            sha.return_value.hexdigest.return_value="fd2dfa0313a6823926322bf3da8ec00bfbaad7972ca47e14de9235b7064f0bc9"
            summary=f.sales_review([p],"test",now)
        self.assertEqual(send.call_args_list[0].args[0].get_method(),"GET")
        self.assertEqual(send.call_args_list[0].args[0].get_header("Authorization"),"Bearer test")
        self.assertIn("INR 900.00",summary)
        self.assertEqual(p["latest"]["wins"],1)
        self.assertNotIn("private",str(p))

    def test_budget_threshold(self):
        now=datetime(2026,12,7,tzinfo=f.IST)
        d=dict(BudgetLimit=dict(Amount="2.50",Unit="USD"),CalculatedSpend=dict(ActualSpend=dict(Amount="0",Unit="USD")))
        self.assertIn("Forecast unavailable", f.budget_summary(d,now))
        d["CalculatedSpend"]["ForecastedSpend"]=dict(Amount="2.00",Unit="USD")
        self.assertIn("Review spend", f.budget_summary(d,now))
        d["CalculatedSpend"]["ActualSpend"]["Unit"]="INR"
        with self.assertRaises(ValueError):
            f.budget_summary(d,now)

    @patch.object(f,"read")
    def test_recover_provider_receipt(self, read):
        slug, _, title, tip, _ = f.VIDEOS[0]
        row=dict(postGroupId="a"*24,platforms=[dict(platformId=f.PAGES["Instagram"])],
                 status="scheduled",scheduledTime="2026-12-08T13:30:00Z",content=title+"\n\n"+tip)
        inventory=dict(success=True,pagination=dict(hasNextPage=False),
                       posts=[row,dict(row,status="draft",postGroupId="b"*24)])
        read.return_value=f.json.dumps(inventory)
        posts=[]
        self.assertIn("1 recovered",f.reconcile(posts,"test"))
        self.assertEqual(posts[0]["clip"],slug)
        self.assertIn("0 recovered",f.reconcile(posts,"test"))
        self.assertEqual(len(posts),1)
        row["platforms"]=[dict(platformId=f.PAGES["LinkedIn"])]
        read.return_value=f.json.dumps(inventory)
        with self.assertRaises(ValueError):
            f.reconcile(posts,"test")
        inventory["posts"]=[]
        read.return_value=f.json.dumps(inventory)
        with self.assertRaises(ValueError):
            f.reconcile(posts,"test")

    @patch.object(f, "read")
    def test_research_ranking(self, read):
        now=f.datetime(2026,12,7,tzinfo=f.IST)
        def feed(url):
            if "financial" in url:
                raise OSError()
            base=url.removesuffix("feed/")
            return f"<rss><channel><item><title>Deployment and Kubernetes</title><link>{base}test/</link><pubDate>Fri, 20 Nov 2026 00:00:00 GMT</pubDate></item></channel></rss>"
        read.side_effect=feed
        data=dict(posts=[dict(channel="LinkedIn",state="published",topic="rollback")],research=f.research(now))
        self.assertEqual(set(data["research"]),{"rollback","containers"})
        self.assertEqual(f.editorial_choice(data,now)[0],"containers")
        data["focus"]={"LinkedIn":"cloud cost"}
        self.assertEqual(f.editorial_choice(data,now)[0],"cloud cost")
        self.assertFalse(f.research(now+f.timedelta(days=60)))
        self.assertFalse(f.research(now-f.timedelta(days=60)))

    @patch.object(f,"read")
    def test_video_booking_sources(self, read):
        now=datetime(2026,12,12,tzinfo=f.IST)
        posts=[dict(channel=channel,campaign=code,state="published",at="2026-12-07T10:00:00+05:30",topic="cloud cost")
               for channel,code in [("YouTube","yt-cost"),("Instagram","ig-cost")]]
        user=dict(resource=dict(uri="example",scheduling_url="https://calendly.com/launchlayer-techh"))
        events=dict(pagination={},collection=[dict(uri="https://api.calendly.com/scheduled_events/123")])
        guests=dict(pagination={},collection=[dict(created_at="2026-12-08T00:00:00Z",tracking=dict(
            utm_content=tag,utm_source=source,utm_campaign="delivery_review",utm_medium="organic_social"))
            for source,tag in [("youtube","yt-cost"),("instagram","ig-cost"),("instagram","yt-cost")]])
        read.side_effect=[f.json.dumps(x) for x in [user,events,guests]]
        f.bookings(posts,"test",now)
        self.assertEqual([p["booking_window"]["count"] for p in posts],[1,1])
        self.assertIsNone(f.editorial_choice(dict(posts=posts),now,"YouTube")[0])

    def test_complete_library_and_reset(self):
        now=datetime(2026,12,7,tzinfo=f.IST)
        d=dict(posts=[],orders=[],focus={"LinkedIn":"rollback"})
        self.assertEqual(f.linkedin_copy(d,now)[1],5)
        d["orders"]=[dict(channel="LinkedIn",message="focus auto",status="queued")]
        with patch.object(f,"read",side_effect=OSError()):
            f.review(d,now,None)
        self.assertNotIn("LinkedIn",d["focus"])
        for n in range(15,0,-1):
            (topic, body),count=f.linkedin_copy(d,now)
            self.assertEqual(count,n)
            d["posts"].append(dict(channel="LinkedIn",state="published",topic=topic,title=body[:110]))
        self.assertEqual(f.linkedin_copy(d,now),(None,0))
