"""Read-only follow-up safety diagnostics, not a submission gate."""
from r5_operator import connect,parser,run_private
import gmail_eligibility as e
from live_followup import inspect
def suppression_clear(ledger,table,owner,email):
    email=e.address(email);domain=email.rsplit("@",1)[1]
    keys=[e.SUPPRESS+e.hash_text(email),e.SUPPRESS+e.hash_text(domain)]
    return not any(ledger.get_item(Key={"pk":k},ConsistentRead=True).get("Item") for k in keys) and not table.get_item(Key={"pk":e.friday_recipient_key(owner,email)},ConsistentRead=True).get("Item")
def review(crm,mailbox,ledger,table,owner):
    result=inspect(crm,mailbox)
    data,_=crm.read()
    for item in result.get("items",[]):
        try:
            contact=data["contacts"][item["contact_id"]]
            if not suppression_clear(ledger,table,owner,contact["email"]):item["state"]="HELD_SUPPRESSION"
        except Exception:item["state"]="HELD_SUPPRESSION_UNVERIFIED"
        item["send_authorized"]=False
    result["scope"]="Read-only thread and current suppression observations; no atomic reservation or send authorization."
    return result
def main():
    p=parser(__doc__);a=p.parse_args()
    def report():
        session,table,crm=connect(a.owner)
        ledger=session.resource("dynamodb").Table("launchlayer-sales-dev-ledger")
        mailbox=e.ReadMailbox(e.secure_json(session.client("ssm"),e.READ_PARAMETER))
        return review(crm,mailbox,ledger,table,a.owner)
    run_private(a.private_output,report)
if __name__=="__main__":main()
