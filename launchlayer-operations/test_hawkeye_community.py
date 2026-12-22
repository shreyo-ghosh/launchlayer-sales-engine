import json
import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
from unittest.mock import patch, Mock
from community_engagement import Ledger
from hawkeye_community import (BRAND, CHANNEL, SCOPE, TOKEN_URL, BASE, Blocked,
    YouTube, publish, preflight, approved_payload, main)

TITLE = "Example technical tutorial"
TEXT = "One important practical check is to ensure application readiness before routing actual traffic."
VID = "example1234"
CID = "example-comment-id"
def candidate(i=0, **kw):
    data = {
        "platform":"youtube", "account":BRAND, "target_url":f"https://www.youtube.com/watch?v=example{i:04d}",
        "creator":f"Example {i}", "title":TITLE, "evidence_url":f"https://www.youtube.com/watch?v=example{i:04d}",
        "evidence_status":"native_read", "evidence_note":"Synthetic fixture only; source checked in test.",
        "text":TEXT+f" Example {i}."
    }
    data.update(kw)
    return data

CFG = {"scope":SCOPE, "client_id":"fixture-client", "client_secret":"fixture-secret", "refresh_token":"fixture-refresh"}

class Fake:
    def __init__(self, **kw):
        self.opts = kw
        self.calls = []
        self.posts = 0
        self.video = None
        self.text = None
    def __call__(self, url, headers, body=None):
        self.calls.append((url, body is not None))
        if url == TOKEN_URL:
            return {"access_token":"fixture", "scope":self.opts.get("scope",SCOPE)}
        p = urlsplit(url); q = parse_qs(p.query); path=p.path.split("/")[-1]
        if path == "channels":
            return {"items":[{"id":self.opts.get("channel", CHANNEL)}]}
        if path == "videos":
            self.video = q["id"][0]
            return {"items":[{"id":self.video,
              "snippet":{"title":self.opts.get("title", TITLE),"channelId":"creator-fixture"},
              "status":{"privacyStatus":self.opts.get("privacy","public")}}]}
        if path == "commentThreads" and body is None:
            return {"items":[{"snippet":{"topLevelComment":{"snippet":{"authorChannelId":{"value":CHANNEL}}}}}]} if self.opts.get("duplicate") else (
                {"items":[],"nextPageToken":"more"} if self.opts.get("pagination") else {"items":[]})
        if path == "commentThreads" and body is not None:
            self.posts += 1
            sn=json.loads(body)["snippet"]
            self.text=sn["topLevelComment"]["snippet"]["textOriginal"]
            assert sn["videoId"] == self.video
            if self.opts.get("insert_error"):
                raise TimeoutError()
            return {"snippet":{"topLevelComment":self.comment()}}
        if path == "comments":
            if self.opts.get("read_error"):
                raise TimeoutError()
            obj=self.comment()
            if self.opts.get("read_wrong_text"):
                obj["snippet"]["textOriginal"]="different"
            if self.opts.get("moderation"):
                obj["snippet"]["moderationStatus"]=self.opts["moderation"]
            return {"items":[obj]}
        raise AssertionError("unexpected endpoint")
    def comment(self):
        return {"id":CID,"snippet":{"videoId":self.video,"authorChannelId":{"value":CHANNEL},"textOriginal":self.text}}

class NativeTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.path=Path(self.tmp.name)/"db.sqlite"
        self.ledger=Ledger(self.path)
        self.fp=self.ledger.stage([candidate()])[0]
        self.checkpoints=[]
    def tearDown(self):
        self.ledger.close()
        self.tmp.cleanup()
    def approve(self, fp=None):
        self.ledger.review(fp or self.fp, owner_confirmed=True, source_checked=True, technical_checked=True)
    def checkpoint(self):
        self.checkpoints.append(self.ledger.list()[0]["state"])
        return True
    def provider(self, **kw):
        f=Fake(**kw)
        return f, YouTube(CFG,f)
    def test_scope_missing_no_provider_call(self):
        f=Fake()
        with self.assertRaisesRegex(Blocked,"COMMENT_SCOPE_NOT_CONFIGURED"):
            YouTube(CFG|{"scope":"https://www.googleapis.com/auth/youtube.upload"},f).authorize()
        self.assertEqual(f.calls,[])
    def test_actual_scope_not_returned(self):
        f,p=self.provider(scope="")
        with self.assertRaisesRegex(Blocked,"COMMENT_SCOPE_NOT_PROVIDER_VERIFIED"): p.authorize()
        self.assertEqual(f.posts,0)
    def test_wrong_brand_account(self):
        self.approve()
        f,p=self.provider(channel="wrong")
        with self.assertRaisesRegex(Blocked,"WRONG_BRAND_CHANNEL"): publish(self.ledger,self.fp,p,self.checkpoint)
        self.assertEqual(f.posts,0)
        self.assertEqual(self.ledger.list()[0]["state"],"approved")
    def test_draft_cannot_send(self):
        f,p=self.provider()
        with self.assertRaisesRegex(Blocked,"EXACT_APPROVED_DRAFT_REQUIRED"): publish(self.ledger,self.fp,p,self.checkpoint)
        self.assertEqual(f.calls,[])
    def test_wrong_target_title(self):
        self.approve()
        f,p=self.provider(title="different")
        with self.assertRaisesRegex(Blocked,"TARGET_TITLE_CHANGED_OR_UNVERIFIED"): publish(self.ledger,self.fp,p,self.checkpoint)
        self.assertEqual(f.posts,0)
    def test_native_duplicate(self):
        self.approve()
        f,p=self.provider(duplicate=True)
        with self.assertRaisesRegex(Blocked,"BRAND_COMMENT_ALREADY_PRESENT"): publish(self.ledger,self.fp,p,self.checkpoint)
        self.assertEqual(f.posts,0)
    def test_incomplete_duplicate_scan_blocks(self):
        self.approve()
        f,p=self.provider(pagination=True)
        with self.assertRaisesRegex(Blocked,"DUPLICATE_REVIEW_INCOMPLETE"): publish(self.ledger,self.fp,p,self.checkpoint)
        self.assertEqual(f.posts,0)
    def test_preflight_read_only(self):
        self.approve()
        f,p=self.provider()
        self.assertEqual(preflight(self.ledger,self.fp,p)["status"],"READY_FOR_RESERVATION")
        self.assertEqual(f.posts,0)
        self.assertEqual(self.ledger.list()[0]["state"],"approved")
    def test_checkpoint_failure_no_send(self):
        self.approve()
        f,p=self.provider()
        with self.assertRaisesRegex(Blocked,"DURABLE_RESERVATION_NOT_CONFIRMED"):
            publish(self.ledger,self.fp,p,lambda:False)
        self.assertEqual(f.posts,0)
        self.assertEqual(self.ledger.list()[0]["state"],"reserved")
        with self.assertRaisesRegex(Blocked,"EXACT_APPROVED_DRAFT_REQUIRED"):
            publish(self.ledger,self.fp,p,self.checkpoint)
    def test_verified_post_exact_readback(self):
        self.approve()
        f,p=self.provider()
        r=publish(self.ledger,self.fp,p,self.checkpoint)
        self.assertEqual(r["status"],"PROVIDER_CONFIRMED")
        self.assertEqual(r["comment_id"],CID)
        self.assertEqual(r["public_visibility"],"unverified_separately")
        self.assertEqual(self.checkpoints,["reserved","reported_posted"])
        self.assertEqual(f.posts,1)
        with self.assertRaisesRegex(Blocked,"EXACT_APPROVED_DRAFT_REQUIRED"): publish(self.ledger,self.fp,p,self.checkpoint)
        self.assertEqual(f.posts,1)
    def test_unknown_insert_never_retry(self):
        self.approve()
        f,p=self.provider(insert_error=True)
        self.assertEqual(publish(self.ledger,self.fp,p,self.checkpoint)["status"],"UNCERTAIN_NO_RETRY")
        self.assertEqual(self.checkpoints,["reserved","uncertain"])
        with self.assertRaisesRegex(Blocked,"EXACT_APPROVED_DRAFT_REQUIRED"): publish(self.ledger,self.fp,p,self.checkpoint)
        self.assertEqual(f.posts,1)
    def test_readback_mismatch_or_held_never_retry(self):
        for k,v in [("read_error",True),("read_wrong_text",True),("moderation","heldForReview")]:
            with self.subTest(k=k):
                fp=self.ledger.stage([candidate(len(self.ledger.list()))])[0]
                self.approve(fp)
                f,p=self.provider(**{k:v})
                self.assertEqual(publish(self.ledger,fp,p,self.checkpoint)["status"],"UNCERTAIN_NO_RETRY")
                self.assertEqual(f.posts,1)
    def test_instagram_does_not_dispatch(self):
        fp=self.ledger.stage([candidate(1,platform="instagram",account="@launchlayer.tech",target_url="https://www.instagram.com/reel/example1/")])[0]
        self.approve(fp)
        f,p=self.provider()
        with self.assertRaisesRegex(Blocked,"UNSUPPORTED_PLATFORM_OR_ACCOUNT"): publish(self.ledger,fp,p,self.checkpoint)
        self.assertEqual(f.calls,[])
    def test_daily_cap_blocks_sixth(self):
        ids=self.ledger.stage([candidate(i) for i in range(1,6)])
        full=[self.fp,*ids]
        for fp in full: self.approve(fp)
        for fp in full[:5]: self.ledger.reserve(fp)
        f,p=self.provider()
        with self.assertRaisesRegex(Blocked,"RESERVATION_REJECTED"): publish(self.ledger,full[5],p,self.checkpoint)
        self.assertEqual(f.posts,0)
    def test_missing_checkpoint_blocks(self):
        self.approve()
        f,p=self.provider()
        with self.assertRaisesRegex(Blocked,"DURABLE_CHECKPOINT_REQUIRED"): publish(self.ledger,self.fp,p,None)
        self.assertEqual(f.calls,[])
    def test_cli_blocks_library_copy_before_credential_read(self):
        with patch("hawkeye_community.os.listxattr",return_value=["user.library-file-id"]),patch("hawkeye_community.existing_config") as cfg,patch(
                "sys.argv",["hawkeye_community","--db",str(self.path),"publish",self.fp,"--authoritative-local-ledger"]):
            self.assertEqual(main(),2)
            cfg.assert_not_called()

if __name__ == "__main__":
    unittest.main()
