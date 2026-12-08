import base64
import json
import unittest
from datetime import datetime
from email.parser import BytesParser
from email import policy
from unittest.mock import Mock,patch
import daredevil as d
import gmail_outbound as o
import sales_signature as s

NOW=datetime.fromisoformat("2026-12-08T10:00:00+05:30")
OWNER="user#synthetic"
SOURCE="https://news.ycombinator.com/item?id=123"
EMAIL="buyer@example.com"

class R4Tests(unittest.TestCase):
    def setUp(self):
        self.p=d.make_draft(SOURCE,EMAIL,"AWS help","Hello, <test>.")
        self.ident=d.friday.fingerprint(self.p)
        self.item={"id":self.ident,"payload":self.p,"status":"APPROVED_PENDING_ELIGIBILITY","decided_by":o.MAILBOX,"decided_at":NOW.isoformat(),"send_authorized_by":o.MAILBOX,"send_authorized_hash":self.ident,"send_authorized_at":NOW.isoformat()}
        self.row={"pk":OWNER+"#sales-review-v1","rev":1,"data":json.dumps([self.item]),"expires":int(NOW.timestamp())+3600}
        self.table=Mock();self.table.name="launchlayer-friday-next"
        self.table.get_item.side_effect=lambda Key,**kw:{"Item":self.row} if Key["pk"]==self.row["pk"] else {}
        self.ledger=Mock();self.ledger.name="launchlayer-sales-dev-ledger"
        self.consent={"state":"EXPLICIT_EMAIL_PERMISSION","verified_by":o.MAILBOX,"email":EMAIL,"contact_id":"123","subscription_id":"12","verified_at":NOW.isoformat(),"evidence_sha256":"a"*64}
        self.ledger.get_item.side_effect=lambda Key,**kw:{"Item":self.consent} if Key["pk"].startswith(d.e.CONSENT) else {}
        self.crm=Mock();self.crm.sub="12"

    def test_signature_mime_and_review(self):
        self.assertIn(s.TEXT,self.p["body"])
        self.assertIn("won't follow up",self.p["body"])
        html=s.render(self.p["body"])
        self.assertIn("&lt;test&gt;",html)
        self.assertIn("mailto:admin@launchlayer.in",html)
        row={"pk":"synthetic","payload":{"sender":o.MAILBOX,"recipient":EMAIL,"domain":"example.com","subject":"AWS help","body":self.p["body"],"body_html":html,"signature_version":s.VERSION}}
        message=BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(o.build_message(row)))
        self.assertTrue(message.is_multipart())
        self.assertIn(s.TEXT,message.get_body(preferencelist=("plain",)).get_content().replace("\r\n","\n"))
        self.assertIn("LaunchLayer",message.get_body(preferencelist=("html",)).get_content())
        row["payload"]["body_html"]+="changed"
        with self.assertRaises(PermissionError):o.build_message(row)

    def test_stages_exact_owner_review(self):
        with patch.object(d.friday,"sales_action",return_value={"statusCode":200}) as action:
            result=d.stage(self.table,OWNER,SOURCE,EMAIL,"New subject","New copy",clock=lambda:NOW)
        self.assertEqual(result["status"],"AWAITING_OWNER")
        self.assertEqual(action.call_args.args[2]["action"],"sales_create")

    def test_no_unapproved_or_changed_draft(self):
        for change in ({"status":"DRAFT"},{"decided_by":"other"},{"stop":{"reason":"OPT_OUT"}},{"payload":{**self.p,"body":"changed"}}):
            self.row["data"]=json.dumps([{**self.item,**change}])
            with self.assertRaises((PermissionError,ValueError)):d.approved_review(self.table,OWNER,self.ident,lambda:NOW)

    def test_bridge_exact_crm_and_atomic_review(self):
        with patch.object(self.crm,"reconcile",return_value={"contact_id":"123","company_id":"456"}):
            row=d.materialize(self.ledger,self.table,OWNER,self.ident,self.crm,lambda:NOW)
        p=json.loads(row["data"])
        self.assertEqual(row["fingerprint"],o.fingerprint(p))
        self.assertEqual(p["friday_review"],self.ident)
        self.assertEqual(p["body_html"],s.render(self.p["body"]))
        tx=self.ledger.meta.client.transact_write_items.call_args.kwargs["TransactItems"]
        self.assertEqual(len(tx),2)
        self.assertIn("rev=:r",tx[0]["ConditionCheck"]["ConditionExpression"])
        self.assertEqual(tx[1]["Put"]["ConditionExpression"],"attribute_not_exists(pk)")

    def test_no_permission_no_approval_row(self):
        self.consent["state"]="UNKNOWN"
        with patch.object(self.crm,"reconcile",return_value={"contact_id":"123"}):
            with self.assertRaises(PermissionError):d.materialize(self.ledger,self.table,OWNER,self.ident,self.crm,lambda:NOW)
        self.ledger.meta.client.transact_write_items.assert_not_called()

    def test_review_only_or_stale_send_permission_is_held(self):
        for change in ({"send_authorized_at":None},{"send_authorized_hash":"b"*64},{"send_authorized_by":"other"}):
            self.row["data"]=json.dumps([{**self.item,**change}])
            with self.assertRaises(PermissionError):d.approved_review(self.table,OWNER,self.ident,lambda:NOW)
    def test_disabled_never_reads_secrets(self):
        ssm=Mock()
        with self.assertRaises(PermissionError):d.execute(self.ledger,self.table,ssm,OWNER,self.ident)
        ssm.get_parameter.assert_not_called()

if __name__=="__main__":unittest.main()
