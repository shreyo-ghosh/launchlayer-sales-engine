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
