import unittest
from datetime import datetime, timezone
from manager import pepper_growth_campaign, IST


class PepperGrowthCampaignTests(unittest.TestCase):
    def test_campaign_window_ist(self):
        for day, state in ((13,"INACTIVE"),(14,"ADVISORY_ACTIVE"),(20,"ADVISORY_ACTIVE"),(21,"INACTIVE")):
            report=pepper_growth_campaign({},datetime(2026,12,day,12,tzinfo=IST))
            self.assertEqual(report["state"],state)
            self.assertFalse(report["publication_authorized"])
        self.assertEqual(pepper_growth_campaign({},datetime(2026,12,13,19,tzinfo=timezone.utc))["state"],"ADVISORY_ACTIVE")

    def test_missing_is_unknown_and_requests_not_dispatched(self):
        report=pepper_growth_campaign({},datetime(2026,12,14,12,tzinfo=IST))
        self.assertFalse(report["send_authorized"])
        self.assertTrue(report["targets_are_experimental"])
        self.assertTrue(all(x["state"]=="PROPOSED" for x in report["work_requests"]))
        self.assertEqual(report["prior_day_native_checkpoint_coverage"]["channels"]["YouTube"]["state"],"UNAVAILABLE")
        self.assertIsNone(report["prior_day_native_checkpoint_coverage"]["channels"]["YouTube"]["observed_checkpoints"])

    def test_existing_social_evidence_without_mutating_plan(self):
        plan={"objective":"Sales","previous_day_social":{"day":"2026-12-13","channels":{"YouTube":{
            "state":"OBSERVED","observed_at":"2026-12-13T19:30:00+05:30","observed_checkpoints":2,
            "comparison":{"hours":24}}}}}
        report=pepper_growth_campaign(plan,datetime(2026,12,14,12,tzinfo=IST))
        row=report["prior_day_native_checkpoint_coverage"]["channels"]["YouTube"]
        self.assertEqual(row["observed_checkpoints"],2)
        self.assertTrue(row["same_slot_comparison"])
        self.assertEqual(plan["objective"],"Sales")
        self.assertNotIn("growth_campaign",plan)
