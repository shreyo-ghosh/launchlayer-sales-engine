import json
import unittest
from datetime import datetime,timedelta
from unittest.mock import Mock,patch
import gmail_eligibility as e
import gmail_outbound as g

NOW=datetime.fromisoformat("2026-12-08T00:00:00+05:30")
EMAIL="buyer@example.com"
KEY=e.APPROVAL+"a"*64

class EligibilityTests(unittest.TestCase):
    def setUp(self):
        self.p={"sender":g.MAILBOX,"recipient":EMAIL,"domain":"example.com","subject":"Synthetic","body":"Synthetic","followup_of":None,"contact_id":"123","subscription_id":"12","consent_sha256":"b"*64}
        self.row={"pk":KEY,"payload":self.p,"status":"APPROVED","fingerprint":g.fingerprint(self.p),"approved_by":g.MAILBOX,"approved_at":NOW.isoformat()}
        self.consent={"state":"EXPLICIT_EMAIL_PERMISSION","verified_by":g.MAILBOX,"email":EMAIL,"contact_id":"123","subscription_id":"12","verified_at":NOW.isoformat(),"evidence_sha256":"b"*64}
        self.rows={e.CONSENT+e.hash_text(EMAIL):self.consent}
        self.table=Mock()
        self.table.get_item.side_effect=lambda Key,**kw:{"Item":self.rows[Key["pk"]]} if Key["pk"] in self.rows else {}
        self.mail=Mock();self.mail.clear_history.return_value=True
        self.crm=Mock();self.crm.eligible.return_value=True
        self.gate=e.Eligibility(self.table,self.mail,self.crm,lambda:NOW)
    def test_verified_first_contact_only(self):
        self.assertTrue(self.gate(self.row))
        self.crm.eligible.assert_called_once_with(EMAIL,"123","12")
        self.mail.clear_history.assert_called_once_with(EMAIL)
    def test_missing_consent_fails_closed(self):
        self.rows.clear();self.assertFalse(self.gate(self.row))
        self.crm.eligible.assert_not_called()
    def test_optout_at_recipient_or_domain(self):
        for target in (EMAIL,"example.com"):
            with self.subTest(target=target):
                k=e.SUPPRESS+e.hash_text(target);self.rows[k]={"pk":k}
                self.assertFalse(self.gate(self.row));del self.rows[k]
    def test_stale_approval_or_consent(self):
        self.row["approved_at"]=(NOW-timedelta(days=2)).isoformat()
        self.assertFalse(self.gate(self.row))
        self.row["approved_at"]=NOW.isoformat()
        self.consent["verified_at"]=(NOW-timedelta(days=31)).isoformat()
        self.assertFalse(self.gate(self.row))
    def test_different_consent_and_tamper(self):
        self.p["body"]="modified";self.assertFalse(self.gate(self.row))
        self.p["body"]="Synthetic"
        self.consent["evidence_sha256"]="c"*64
        self.assertFalse(self.gate(self.row))
    def test_duplicate_and_claim(self):
        self.rows[e.RECIPIENT+e.hash_text(EMAIL)]={"approval_key":KEY,"claim_id":"claim"}
        self.assertFalse(self.gate(self.row))
        self.row.update(status="SENDING",claim_id="claim")
        self.assertTrue(self.gate(self.row))
        self.row["claim_id"]="wrong";self.assertFalse(self.gate(self.row))
    def test_history_and_crm_unavailable(self):
        self.mail.clear_history.return_value=False;self.assertFalse(self.gate(self.row))
        self.mail.clear_history.return_value=True;self.crm.eligible.side_effect=TimeoutError()
        self.assertFalse(self.gate(self.row))
    def test_cross_runtime_suppression_blocks_before_provider_checks(self):
        friday=Mock();friday.get_item.return_value={"Item":{"kind":"SALES_SUPPRESSION_V1"}}
        gate=e.Eligibility(self.table,self.mail,self.crm,lambda:NOW,friday_table=friday,owner_key="user#synthetic")
        self.assertFalse(gate(self.row))
        self.crm.eligible.assert_not_called()
        self.assertEqual(friday.get_item.call_args.kwargs["Key"]["pk"],"user#synthetic#sales-suppression-v1#recipient#"+g.fingerprint(EMAIL))
        friday.get_item.side_effect=PermissionError()
        self.assertFalse(gate(self.row))
    def test_enabled_without_cross_runtime_store_refused(self):
        ssm=Mock()
        with self.assertRaises(PermissionError):e.execute_approved(self.table,ssm,KEY,"a"*64,enabled=True)
        ssm.get_parameter.assert_not_called()
    def test_disabled_never_reads_secrets(self):
        ssm=Mock()
        with self.assertRaises(PermissionError):e.execute_approved(self.table,ssm,KEY,"a"*64)
        ssm.get_parameter.assert_not_called()

class ProviderTests(unittest.TestCase):
    def test_readonly_scope_and_history(self):
        query=Mock(side_effect=[{"access_token":"mock","scope":e.READ_SCOPE},{"emailAddress":g.MAILBOX},{"emailAddress":g.MAILBOX},{"resultSizeEstimate":0}])
        config={"client_id":"x","client_secret":"x","refresh_token":"x"}
        mail=e.ReadMailbox(config,query)
        self.assertTrue(mail.clear_history(EMAIL))
        self.assertIn("includeSpamTrash=true",query.call_args.args[0])
        for result in [{"resultSizeEstimate":1,"messages":[{"id":"x"}]},{"resultSizeEstimate":0,"nextPageToken":"x"},{}]:
            query.side_effect=[{"emailAddress":g.MAILBOX},result]
            self.assertFalse(mail.clear_history(EMAIL))
        query.side_effect=[{"access_token":"x","scope":"https://www.googleapis.com/auth/gmail.metadata"}]
        with self.assertRaises(PermissionError):e.ReadMailbox(config,query)
    def test_inbound_metadata_never_authorizes_followup(self):
        config={"client_id":"x","client_secret":"x","refresh_token":"x"}
        query=Mock(side_effect=[{"access_token":"mock","scope":e.READ_SCOPE},{"emailAddress":g.MAILBOX},{"emailAddress":g.MAILBOX},{"resultSizeEstimate":1,"messages":[{"id":"abc"}]},{"id":"abc","payload":{"headers":[{"name":"From","value":EMAIL}]},"labelIds":[]}])
        mail=e.ReadMailbox(config,query)
        result=mail.inbound_review(EMAIL)
        self.assertEqual(result["state"],"INBOUND_REVIEW_REQUIRED")
        self.assertFalse(result["followup_allowed"])
        self.assertIn("format=metadata",query.call_args.args[0])
        query.side_effect=[{"emailAddress":g.MAILBOX},{"resultSizeEstimate":1,"messages":[{"id":"abc"}],"nextPageToken":"next"}]
        self.assertEqual(mail.inbound_review(EMAIL)["state"],"INCOMPLETE_HOLD")
    def test_crm_consent_and_unknown_fields(self):
        info={"portalId":123}
        record={"id":"123","archived":False,"properties":{"email":EMAIL,"hs_email_optout":"false","hs_email_optout_12":"false"}}
        pref={"recipient":EMAIL,"subscriptionStatuses":[{"id":"12","status":"SUBSCRIBED"}]}
        query=Mock()
        crm=e.CRMReader({"access_token":"x","subscription_id":"12"},query)
        with patch.object(e,"CRM_ID_HASH",e.hash_text("123")):
            query.side_effect=[info,record,pref]
            self.assertTrue(crm.eligible(EMAIL,"123","12"))
            query.side_effect=[info,record,{**pref,"subscriptionStatuses":[]}]
            self.assertFalse(crm.eligible(EMAIL,"123","12"))
            record["properties"].pop("hs_email_optout")
            query.side_effect=[info,record]
            self.assertFalse(crm.eligible(EMAIL,"123","12"))
    def test_atomic_reservation_contract(self):
        p={"recipient":EMAIL,"domain":"example.com","consent_sha256":"b"*64,"contact_id":"123","subscription_id":"12"}
        row={"pk":KEY,"status":"APPROVED","fingerprint":g.fingerprint(p),"data":json.dumps(p),"rev":1}
        table=Mock();table.name="test-ledger"
        table.get_item.return_value={"Item":row}
        store=e.ApprovalStore(table,lambda:NOW)
        store.apply(KEY,"RESERVE")
        tx=table.meta.client.transact_write_items.call_args.kwargs["TransactItems"]
        self.assertEqual(len(tx),5)
        self.assertIsInstance(tx[0]["Put"]["Item"]["pk"],str)
        self.assertEqual(tx[2]["ConditionCheck"]["ConditionExpression"],"attribute_not_exists(pk)")
        self.assertIn("evidence_sha256=:e",tx[4]["ConditionCheck"]["ConditionExpression"])
        self.assertEqual(tx[0]["Put"]["ConditionExpression"],"attribute_not_exists(pk)")
        self.assertIn("rev=:rev",tx[1]["Update"]["ConditionExpression"])
        self.assertIn("fingerprint=:hash",tx[1]["Update"]["ConditionExpression"])
        friday=Mock();friday.name="launchlayer-friday-next"
        e.ApprovalStore(table,lambda:NOW,friday_table=friday,owner_key="user#synthetic").apply(KEY,"RESERVE")
        tx=table.meta.client.transact_write_items.call_args.kwargs["TransactItems"]
        self.assertEqual(len(tx),6)
        self.assertEqual(tx[4]["ConditionCheck"]["TableName"],friday.name)
        self.assertEqual(tx[4]["ConditionCheck"]["Key"]["pk"],e.friday_recipient_key("user#synthetic",EMAIL))

if __name__=="__main__":unittest.main()
