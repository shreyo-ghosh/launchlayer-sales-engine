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
