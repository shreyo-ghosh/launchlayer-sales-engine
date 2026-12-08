"""Read actual FRIDAY approval and native Gmail eligibility without writes."""
from r5_operator import connect,parser,run_private
import gmail_eligibility as e
import gmail_outbound as o
import sales_signature as sig

def check(table,ledger,crm,mailbox,owner,ident,clock=e.now,review_reader=None):
    try:
        if review_reader is None:
            import daredevil as d
            review_reader=d.approved_review
        _,item,p=review_reader(table,owner,ident,clock)
        email=e.address(p["recipient"]);domain=email.rsplit("@",1)[1]
        cid=crm.reconcile(email,domain)["contact_id"]
        if not cid: return {"state":"HELD","reason":"CRM_CONTACT_REQUIRED","send_authorized":False}
        consent=ledger.get_item(Key={"pk":e.CONSENT+e.hash_text(email)},ConsistentRead=True).get("Item",{})
        payload={"sender":o.MAILBOX,"recipient":email,"domain":domain,"subject":p["subject"],"body":p["body"],"body_html":sig.render(p["body"]),"signature_version":sig.VERSION,"followup_of":None,"contact_id":cid,"subscription_id":crm.sub,"consent_sha256":consent.get("evidence_sha256"),"friday_review":ident}
        row={"pk":e.APPROVAL+ident,"status":"APPROVED","payload":payload,"fingerprint":o.fingerprint(payload),"approved_by":o.MAILBOX,"approved_at":item["decided_at"]}
        eligible=e.Eligibility(ledger,mailbox,crm,clock,friday_table=table,owner_key=owner)(row)
        return {"state":"READONLY_ELIGIBILITY_OBSERVED" if eligible else "HELD","eligible_at_review":eligible,"send_authorized":False,"writes":0}
    except Exception as exc:return {"state":"HELD","reason":type(exc).__name__,"send_authorized":False,"writes":0}
def main():
    p=parser(__doc__);p.add_argument("--review-id",required=True);a=p.parse_args()
    def report():
        session,table,crm=connect(a.owner)
        ledger=session.resource("dynamodb").Table("launchlayer-sales-dev-ledger")
        mailbox=e.ReadMailbox(e.secure_json(session.client("ssm"),e.READ_PARAMETER))
        return check(table,ledger,crm,mailbox,a.owner,a.review_id)
    run_private(a.private_output,report)
if __name__=="__main__":main()
