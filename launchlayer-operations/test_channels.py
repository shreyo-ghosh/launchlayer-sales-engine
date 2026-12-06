import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import friday
import ledger


class Channels(unittest.TestCase):
    def test_separate_posts_metrics_and_replies(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "actions.sqlite3"
            for n, page in enumerate(ledger.CHANNELS):
                def call(action, **fields):
                    return ledger.run(dict(action=action, page=page, **fields), path,
                                      ledger.instant("2026-12-06T18:00:00Z"))
                call("observe", text="API", state="published", at="2026-12-05T10:00:00Z",
                     group="shared", post="post")
                call("measure", group="shared", views=n, evidence="test fixture")
                self.assertEqual(call("reply", post="post", parent="abc")["decision"], "reserved")
                self.assertEqual(call("reply", post="post", parent="abc")["decision"], "hold")
            for n, page in enumerate(ledger.CHANNELS):
                rows = ledger.run(dict(action="review", page=page), path)
                self.assertEqual(rows[0]["latest"]["views"], n)

    def test_inbox_scope_and_cancellation(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(friday, "ROOT", Path(folder)):
            for channel in [*ledger.CHANNELS.values(), "All channels"]:
                request = dict(channel=channel, agent="Vision", message="Review")
                friday.inbox("queue", request)
                rows = friday.inbox("queue", request)
            self.assertEqual(len(rows), 4)
            friday.inbox("cancel", {"id":rows[0]["id"]})
            self.assertEqual(sum(row["status"] == "queued" for row in friday.inbox("list", {})), 3)
            with self.assertRaises(ValueError):
                friday.inbox("queue", dict(request, channel="Personal"))
