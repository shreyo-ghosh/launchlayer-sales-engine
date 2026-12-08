import json
import unittest
from unittest.mock import Mock,patch
import crm_reconcile as r
import gmail_eligibility as e
class ReconcileTests(unittest.TestCase):
    def test_exact_match_and_duplicate_hold(self):
        crm=Mock();crm.get.return_value={"portalId":123};crm.headers={}
        contact={"total":1,"results":[{"id":"123","properties":{"email":"buyer@example.com"}}]}
        company={"total":1,"results":[{"id":"456","properties":{"domain":"example.com"}}]}
        with patch.object(e,"CRM_ID_HASH",e.hash_text("123")):
            crm.request.side_effect=[contact,company]
            result=r.reconcile(crm,"buyer@example.com","example.com")
            self.assertEqual(result["contact_id"],"123")
            self.assertEqual(result["company_id"],"456")
            self.assertFalse(result["outreach_eligible"])
            crm.request.side_effect=[{"total":2,"results":contact["results"]}]
            with self.assertRaises(ValueError):r.reconcile(crm,"buyer@example.com","example.com")
