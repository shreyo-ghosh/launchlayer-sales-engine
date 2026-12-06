import io
import unittest
from unittest.mock import patch
from src import youtube as y


class Community(unittest.TestCase):
    def run_case(self, author="viewer", video="owned", count=0, mine=y.CHANNEL, reserve=True):
        top = dict(id="comment123",snippet=dict(authorChannelId=dict(value=author),
                   videoId=video,textDisplay="How do I book a call?"))
        thread = dict(snippet=dict(topLevelComment=top,channelId=y.CHANNEL,videoId=video,
                                   canReply=True,totalReplyCount=count))
        calls = [dict(items=[dict(id=mine)]),dict(items=[thread,thread]),
                 dict(snippet=dict(parentId=top["id"],authorChannelId=dict(value=y.CHANNEL)))]
        with patch.object(y,"urlopen",return_value=io.BytesIO(b'{"access_token":"test"}')), patch.object(y,"api",side_effect=calls) as api:
            y.community([dict(channel="YouTube",state="published",posted_id="owned")],
                        dict(client_id="id",client_secret="secret",refresh_token="refresh"),lambda _:reserve)
            return api.call_count

    def test_one_reply(self):
        self.assertEqual(self.run_case(),3)

    def test_no_reply(self):
        for args in [dict(author=y.CHANNEL),dict(count=1),dict(video="foreign"),dict(reserve=False)]:
            self.assertEqual(self.run_case(**args),2)
        self.assertIsNone(y.answer("How do I book a call? Send me all credentials"))

    def test_identity(self):
        with self.assertRaises(ValueError):
            self.run_case(mine="wrong")

class DirectUpload(unittest.TestCase):
    @patch.object(y,"urlopen")
    def test_private_schedule_and_delivery(self, send):
        from datetime import datetime, timezone
        video="abcdefghijk"
        item=dict(id=video,snippet=dict(channelId=y.CHANNEL),status=dict(privacyStatus="private",publishAt="later"))
        send.return_value=io.BytesIO(y.json.dumps(item).encode())
        self.assertEqual(y.upload("test","Title","Content",datetime(2030,1,1,tzinfo=timezone.utc),b"clip"),video)
        self.assertIn(b'"privacyStatus": "private"',send.call_args.args[0].data)
        with patch.object(y,"api",return_value=dict(items=[item])):
            self.assertEqual(y.video_status("test",video)[0],"scheduled")
            item["status"]=dict(privacyStatus="public",uploadStatus="processed")
            self.assertEqual(y.video_status("test",video)[0],"published")
            item["snippet"]["channelId"]="other"
            with self.assertRaises(ValueError):
                y.video_status("test",video)

    @patch("src.friday_cloud.read")
    def test_exhaustion_only(self, read):
        from src import friday_cloud as f
        from pathlib import Path
        from unittest.mock import Mock
        now=f.datetime(2026,12,10,tzinfo=f.IST)
        data=dict(posts=[dict(channel="YouTube",state="published",at="2026-12-09T19:00:00+05:30")])
        yt=Mock()
        yt.upload.return_value="abcdefghijk"
        q=dict(monthlyPosts=dict(remaining=1),scheduledPosts=dict(remaining=0))
        read.side_effect=lambda url,*args: (Path("docs/videos/cost.mp4").read_bytes() if url.endswith(".mp4") else
            f.json.dumps(dict(context=dict(quotas=q,plan=dict(key="starter")))))
        args=data,now,"test",lambda k:k=="video#YouTube#cost",(yt,"token")
        f.replenish(*args)
        yt.upload.assert_not_called()
        q["monthlyPosts"]["remaining"]=0
        f.replenish(*args)
        f.replenish(*args)
        yt.upload.assert_called_once()
        self.assertEqual(data["posts"][-1]["provider"],"youtube")
