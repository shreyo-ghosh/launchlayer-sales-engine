import unittest
from unittest.mock import patch
from pathlib import Path
from src import instagram as ig, friday_cloud as f


class Instagram(unittest.TestCase):
    @patch.object(ig,"api")
    def test_wrong_profile(self, api):
        api.return_value={"username":"other","user_id":"12"}
        with self.assertRaises(ValueError):
            ig.verify("token")

    @patch.object(ig,"api")
    def test_community(self, api):
        p=dict(channel="Instagram",posted_id="33",state="scheduled",provider="instagram",at="2026-12-07")
        c={"id":"17","from":{"id":"47","username":"viewer"},"text":"question"}
        api.side_effect=[dict(data=[dict(id="33",username=ig.HANDLE,like_count=5)]),
                         dict(data=[dict(c,hidden=True),dict(c,replies={"data":[{}]}),c]),
                         dict(data=[]),dict(id="100")]
        ig.observe("token","12",[p],f.datetime.now(f.IST),lambda _:True,lambda _:"answer")
        self.assertEqual(p["latest"]["likes"],5)
        self.assertEqual(api.call_count,4)
        self.assertEqual(api.call_args.args[1],"17/replies")

    @patch.object(ig,"api")
    def test_reel(self, api):
        data=dict(posts=[dict(channel="Instagram",state="published",at="2026-12-01T19:00:00+05:30")])
        now=f.datetime(2026,12,8,13,30,tzinfo=f.IST)
        args=(lambda _:True,"token","12",f.VIDEOS,lambda _:Path("docs/videos/cost.mp4").read_bytes())
        api.side_effect=[dict(id="123"),dict(status_code="IN_PROGRESS"),dict(status_code="FINISHED"),dict(id="555")]
        ig.reel(data,now,*args)
        self.assertIn("reel_container",data)
        ig.reel(data,now.replace(hour=19),*args)
        self.assertEqual(len(data["posts"]),1)
        ig.reel(data,now.replace(hour=19),*args)
        self.assertEqual(data["posts"][-1]["posted_id"],"555")
        self.assertEqual(data["posts"][-1]["state"],"scheduled")
        self.assertNotIn("reel_container",data)
