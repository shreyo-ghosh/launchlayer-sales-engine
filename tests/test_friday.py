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
