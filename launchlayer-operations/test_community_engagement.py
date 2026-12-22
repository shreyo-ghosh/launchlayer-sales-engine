import tempfile
import unittest
from pathlib import Path
from community_engagement import Ledger, candidate, canonical_target

def item(i=0, **kwargs):
    data = dict(platform="youtube", account="@example-brand", target_url=f"https://www.youtube.com/watch?v=example{i:04d}",
                creator=f"Example {i}", title="Docker tutorial", evidence_url="https://www.youtube.com/watch?v=example0000",
                evidence_note="Sample evidence for contract test only", evidence_status="public_index",
                text=f"Separate dependency installation from source copies in this sample Docker build {i}.")
    data.update(kwargs)
    return data

class CommunityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ledger = Ledger(Path(self.tmp.name) / "private.db")
    def tearDown(self):
        self.ledger.close()
        self.tmp.cleanup()
    def approve(self, fp):
        self.ledger.review(fp, owner_confirmed=True, source_checked=True, technical_checked=True)

    def test_four_test_batch_draft_only(self):
        ids = self.ledger.stage([item(i) for i in range(4)])
        self.assertEqual(len(ids), 4)
        self.assertTrue(all(r["state"] == "draft" for r in self.ledger.list()))
        with self.assertRaises(ValueError): self.ledger.reserve(ids[0])

    def test_reject_unapproved_or_wrong_hash(self):
        fp = self.ledger.stage([item()])[0]
        with self.assertRaises(ValueError): self.approve("wrong")
        with self.assertRaises(ValueError):
            self.ledger.review(fp, owner_confirmed=False, source_checked=True, technical_checked=True)
        with self.assertRaises(ValueError):
            self.ledger.review(fp, owner_confirmed=True, source_checked=False, technical_checked=True)

    def test_duplicate_alias_atomic_rollback(self):
        self.ledger.stage([item()])
        other = item(1, target_url="https://youtube.com/shorts/example0000")
        with self.assertRaises(ValueError): self.ledger.stage([item(2), other])
        self.assertEqual(len(self.ledger.list()), 1)

    def test_text_dedup(self):
        self.ledger.stage([item()])
        with self.assertRaises(ValueError):
            self.ledger.stage([item(1, text=item()["text"].upper() + "!")])

    def test_links_and_spam(self):
        for text in ["Check out our channel for a full explanation of this.",
                     "For the best video, visit https://example.com right now.",
                     "Sub for sub and grow our accounts together every day."]:
            with self.assertRaises(ValueError): candidate(item(text=text))

    def test_wrong_host_and_instagram_alias(self):
        with self.assertRaises(ValueError): canonical_target("youtube","https://youtube.com.evil.test/watch?v=example0000")
        self.assertEqual(canonical_target("instagram","https://www.instagram.com/reel/Abcdefg/"),
                         canonical_target("instagram","https://instagram.com/p/Abcdefg/"))

    def test_exact_approval_and_outcome_no_retry(self):
        fp = self.ledger.stage([item()])[0]
        self.approve(fp)
        self.assertEqual(self.ledger.reserve(fp)["text"], item()["text"])
        self.ledger.record(fp, "uncertain", "No provider receipt; stop")
        with self.assertRaises(ValueError): self.ledger.reserve(fp)
        self.assertEqual(self.ledger.list()[0]["state"], "uncertain")

    def test_daily_cap_and_creator_limit(self):
        batch = self.ledger.stage([item(i) for i in range(5)])
        next_id = self.ledger.stage([item(5)])[0]
        for fp in batch + [next_id]: self.approve(fp)
        for fp in batch: self.ledger.reserve(fp, today="2026-12-23")
        with self.assertRaisesRegex(ValueError, "Daily pilot limit"):
            self.ledger.reserve(next_id, today="2026-12-23")
        self.ledger.reserve(next_id, today="2026-12-24")
        another = self.ledger.stage([item(6, creator="Example 5")])[0]
        self.approve(another)
        with self.assertRaisesRegex(ValueError, "one contribution"):
            self.ledger.reserve(another, today="2026-12-24")

    def test_batch_cap(self):
        with self.assertRaises(ValueError): self.ledger.stage([item(i) for i in range(6)])

if __name__ == "__main__":
    unittest.main()
