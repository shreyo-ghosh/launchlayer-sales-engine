import unittest
from datetime import datetime, timezone
from pepper import plan

class PepperTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 9, tzinfo=timezone.utc)
        self.fp = "a" * 64
        self.states = {c: {"connected": True, "inventory_complete": True,
                          "uncertain": False, "used_fingerprints": []}
                       for c in ("LinkedIn", "Instagram", "YouTube")}
        self.asset = {"channel":"YouTube", "kind":"video", "fingerprint":self.fp,
                      "technical_review":self.fp, "owner_approval":self.fp,
                      "rights_clear":True, "thor_final_review":self.fp, "thor_score":95,
                      "thor_opening_review":{"fingerprint":self.fp,"reviewer":"THOR","stage":"FINAL_MEDIA",
                          "critical_defects":False,"scores":dict.fromkeys(("specificity","curiosity","visible_proof","truthfulness","audience_fit"),4)}}
    def check(self, assets=None, **overrides):
        args = {"budget_ok":True,"inventory_complete":True,"monthly_remaining":3}
        args.update(overrides)
        return plan(self.now,self.states,[self.asset] if assets is None else assets,**args)
    def test_isolate_revoked_channel(self):
        self.states["Instagram"]["connected"] = False
        self.assertEqual(self.check()["Instagram"]["action"],"HOLD_CHANNEL")
        self.assertEqual(self.check()["YouTube"]["action"],"PROPOSE_RESERVATION")
    def test_reject_missing_opening_review(self):
        self.asset.pop("thor_opening_review")
        self.assertEqual(self.check()["YouTube"]["action"],"BUILD_BUFFER")
    def test_reject_wrong_asset_or_preproduction(self):
        review=self.asset["thor_opening_review"]
        review["fingerprint"]="b"*64
        self.assertEqual(self.check()["YouTube"]["action"],"BUILD_BUFFER")
        review["fingerprint"]=self.fp
        review["stage"]="SCRIPT"
        self.assertEqual(self.check()["YouTube"]["action"],"BUILD_BUFFER")
    def test_reject_critical_or_low_score(self):
        review=self.asset["thor_opening_review"]
        review["critical_defects"]=True
        self.assertEqual(self.check()["YouTube"]["action"],"BUILD_BUFFER")
        review["critical_defects"]=False
        review["scores"]["truthfulness"]=1
        self.assertEqual(self.check()["YouTube"]["action"],"BUILD_BUFFER")
        review["scores"]["truthfulness"]=2
        self.assertEqual(self.check()["YouTube"]["action"],"PROPOSE_RESERVATION")
    def test_reject_noninteger_score(self):
        self.asset["thor_opening_review"]["scores"]["specificity"]=True
        self.assertEqual(self.check()["YouTube"]["action"],"BUILD_BUFFER")
    def test_reject_bad_final_review(self):
        self.asset["thor_score"] = 94
        self.assertEqual(self.check()["YouTube"]["action"],"BUILD_BUFFER")
    def test_reject_mismatched_approval(self):
        self.asset["owner_approval"] = "b"*64
        self.assertEqual(self.check()["YouTube"]["action"],"BUILD_BUFFER")
    def test_uncertain_delivery(self):
        self.states["YouTube"]["uncertain"] = True
        self.assertEqual(self.check()["YouTube"]["action"],"RECONCILE")
    def test_reuse_forbidden(self):
        self.states["YouTube"]["used_fingerprints"] = [self.fp]
        self.assertEqual(self.check()["YouTube"]["action"],"BUILD_BUFFER")
    def test_budget_unknown(self):
        self.assertEqual(self.check(budget_ok=False)["YouTube"]["action"],"HOLD_CHANNEL")
    def test_no_capacity(self):
        self.assertEqual(self.check(monthly_remaining=0)["YouTube"]["action"],"PREPARE_ONLY")
    def test_buffer_covered(self):
        self.states["YouTube"]["next_scheduled"] = "2026-12-11T00:00:00+00:00"
        self.assertEqual(self.check()["YouTube"]["action"],"BUFFERED")
    def test_text_fallback(self):
        self.asset.update(channel="LinkedIn",kind="text",thor_score=0)
        self.assertEqual(self.check()["LinkedIn"]["action"],"PROPOSE_RESERVATION")
    def test_inventory_unknown(self):
        self.assertEqual(self.check(inventory_complete=False)["YouTube"]["action"],"RECONCILE")

if __name__ == "__main__":
    unittest.main()
