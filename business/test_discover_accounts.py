import unittest
from discover_accounts import collect,account_queue,buyer_queue
class AccountDiscoveryTest(unittest.TestCase):
    def test_board_hypothesis(self):
        target=[{"domain":"example.com","board_token":"example","owner_verified":True}]
        job={"id":1,"internal_job_id":1,"title":"DevOps Engineer","updated_at":"2026-12-08T10:00:00Z"}
        r=collect(target,"2026-12-08T11:00:00Z",lambda _:{"jobs":[job],"meta":{"total":1}})
        self.assertEqual(r["candidates"][0]["intent_kind"],"FIT_HYPOTHESIS")
        self.assertEqual(r["candidates"][0]["permission"],"UNKNOWN")
        self.assertEqual(r["state"],"OBSERVED")
        self.assertEqual(collect(target,"2026-12-08T11:00:00Z",lambda _:{"jobs":[job]})["state"],"PARTIAL")
    def test_queue(self):
        data={"companies":{"c":{"name":"Example","domain":"example.com"}},"contacts":{"x":{"company_id":"c"}},"activities":{"m":{"contact_id":"x","direction":"OUTBOUND"}},"deals":{}}
        self.assertEqual(account_queue(data)[0]["next_action"],"RECONCILE_EXISTING_THREAD")
    def test_partial_buyer_report(self):
        self.assertIsNone(buyer_queue(None)["candidate_count"])
        r=buyer_queue({"coverage":{"one":"UNAVAILABLE"},"procurement_coverage":"PARTIAL","candidates":[],"procurement_candidates":[]})
        self.assertEqual(r["state"],"PARTIAL")
        self.assertIsNone(r["candidate_count"])
