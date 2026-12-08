"""R4 operator bridge: FRIDAY review -> exact gated Gmail execution.
No autonomous send, schedule, new role, CRM write or consent inference.
Run only with authorized existing AWS credentials; private input/output.
"""
import argparse
import json
import re
import sys
from datetime import timedelta
from pathlib import Path
import gmail_eligibility as e
import gmail_outbound as o
import native_crm
import sales_signature as sig

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"friday-next"))
import chat as friday

def validate_owner(owner):
    if not isinstance(owner,str) or not re.fullmatch(r"user#[A-Za-z0-9_-]{1,128}",owner):
        raise ValueError("exact authenticated FRIDAY principal required")

def make_draft(source,email,subject,body):
    email=e.address(email)
    if not isinstance(body,str) or not body.strip():
        raise ValueError("reviewed copy required")
    if "please let me know and I won’t follow up" not in body and "please let me know and I won't follow up" not in body:
        body=body.strip()+"\n\nIf this is not relevant, please let me know and I won't follow up."
    return friday.sales_payload({"source":source,"channel":"EMAIL_DRAFT","recipient":email,
                                 "subject":subject,"body":sig.append(body)})

def stage(table,owner,source,email,subject,body,clock=e.now):
    validate_owner(owner)
    p=make_draft(source,email,subject,body)
    items,rev=friday.sales_read(table,owner,clock())
    if any(x["id"]==friday.fingerprint(p) for x in items):
        return {"status":"ALREADY_STAGED","id":friday.fingerprint(p)}
    result=friday.sales_action(table,owner,{"action":"sales_create","revision":rev,"payload":p},clock())
    if result["statusCode"]!=200:
        return {"status":"HELD","reason":"FRIDAY queue rejected draft"}
    return {"status":"AWAITING_OWNER","id":friday.fingerprint(p)}

def approved_review(table,owner,ident,clock=e.now):
    validate_owner(owner)
    if not isinstance(ident,str) or not e.HEX.fullmatch(ident):
        raise ValueError("exact review ID required")
    row=table.get_item(Key={"pk":owner+"#sales-review-v1"},ConsistentRead=True).get("Item")
    if not row or int(row["expires"])<=int(clock().timestamp()):
        raise PermissionError("review missing or expired")
    items=json.loads(row["data"])
    matches=[x for x in items if x.get("id")==ident]
    if len(matches)!=1:raise PermissionError("exact review not found")
    item=matches[0]
    p=friday.sales_payload(item["payload"])
    if (p["channel"]!="EMAIL_DRAFT" or item.get("status")!="APPROVED_PENDING_ELIGIBILITY"
        or item.get("stop") or item.get("decided_by")!=o.MAILBOX
        or not e.fresh(item.get("decided_at"),e.MAX_APPROVAL_AGE,clock)
        or item.get("send_authorized_by")!=o.MAILBOX or item.get("send_authorized_hash")!=ident
        or not e.fresh(item.get("send_authorized_at"),e.MAX_APPROVAL_AGE,clock)
        or friday.fingerprint(p)!=ident or friday.sales_suppressed(table,owner,p)):
        raise PermissionError("fresh exact review and separate send authorization required")
    sig.render(p["body"])
    return row,item,p

def materialize(ledger,table,owner,ident,crm,clock=e.now):
    review,item,p=approved_review(table,owner,ident,clock)
    email=e.address(p["recipient"]);domain=email.rsplit("@",1)[1]
    resolved=crm.reconcile(email,domain)
    contact=resolved["contact_id"]
    if not contact:raise PermissionError("existing exact CRM contact required")
    consent=ledger.get_item(Key={"pk":e.CONSENT+e.hash_text(email)},ConsistentRead=True).get("Item")
    if (not consent or consent.get("state")!="EXPLICIT_EMAIL_PERMISSION"
        or consent.get("verified_by")!=o.MAILBOX or consent.get("email")!=email
        or consent.get("contact_id")!=contact or consent.get("subscription_id")!=crm.sub
        or not e.fresh(consent.get("verified_at"),e.MAX_CONSENT_AGE,clock)
        or not e.HEX.fullmatch(str(consent.get("evidence_sha256","")))):
        raise PermissionError("verified permission evidence required")
    payload={"sender":o.MAILBOX,"recipient":email,"domain":domain,"subject":p["subject"],
             "body":p["body"],"body_html":sig.render(p["body"]),"signature_version":sig.VERSION,
             "followup_of":None,"contact_id":contact,"subscription_id":crm.sub,
             "consent_sha256":consent["evidence_sha256"],"friday_review":ident}
    key=e.APPROVAL+ident
    row={"pk":key,"status":"APPROVED","rev":1,"data":json.dumps(payload,ensure_ascii=False),
         "fingerprint":o.fingerprint(payload),"approved_by":o.MAILBOX,"approved_at":item["decided_at"]}
    old=ledger.get_item(Key={"pk":key},ConsistentRead=True).get("Item")
    if old:
        if old.get("fingerprint")!=row["fingerprint"] or old.get("data")!=row["data"]:
            raise PermissionError("existing execution record differs")
        return old
    ledger.meta.client.transact_write_items(TransactItems=[
        {"ConditionCheck":{"TableName":table.name,"Key":{"pk":review["pk"]},
          "ConditionExpression":"rev=:r AND #d=:d","ExpressionAttributeNames":{"#d":"data"},
          "ExpressionAttributeValues":{":r":review["rev"],":d":review["data"]}}},
        {"Put":{"TableName":ledger.name,"Item":row,"ConditionExpression":"attribute_not_exists(pk)"}}])
    return row

def execute(ledger,table,ssm,owner,ident,*,enabled=False,request=o.request_json):
    if enabled is not True:raise PermissionError("explicit execution required")
    approved_review(table,owner,ident)
    crm=native_crm.CRM(table,owner)
    row=materialize(ledger,table,owner,ident,crm)
    if row["status"]!="APPROVED":
        return {"status":"ALREADY_RECORDED","execution_state":row["status"]}
    result=e.execute_approved(ledger,ssm,row["pk"],row["fingerprint"],enabled=True,
                              request=request,friday_table=table,owner_key=owner,crm=crm,review_guard=lambda:approved_review(table,owner,ident)[0])
    if result.get("status")=="SENT":
        try:
            saved=e.ApprovalStore(ledger).get(row["pk"]);p=saved["payload"]
            crm.record_confirmed({"email":p["recipient"],"provider_id":saved["provider_id"],"thread_id":saved["thread_id"],"direction":"OUTBOUND","at":saved["completed_at"],"subject":p["subject"]})
            result["native_crm"]="RECORDED"
        except Exception:result["native_crm"]="RECONCILIATION_REQUIRED"
    return result

def observe(ledger,table,owner,ident,mailbox,clock=e.now):
    """Provider-confirmed sent status and read-only reply review; never sends followups."""
    validate_owner(owner)
    if not e.HEX.fullmatch(ident):raise ValueError("exact review ID required")
    row=e.ApprovalStore(ledger).get(e.APPROVAL+ident)
    if row["payload"].get("friday_review")!=ident:raise PermissionError("review mismatch")
    # Restrict to the explicitly selected owner's ledger; no arbitrary identity reuse.
    items,_=friday.sales_read(table,owner,clock())
    if not any(x.get("id")==ident for x in items):raise PermissionError("owner review unavailable")
    if row["status"]!="SENT":return {"state":row["status"],"followup_allowed":False}
    p=row["payload"];inbound=mailbox.inbound_review(p["recipient"])
    completed=__import__("datetime").datetime.fromisoformat(row["completed_at"])
    due=(completed+timedelta(days=7)).date().isoformat()
    return {"state":"SENT","provider_id":row["provider_id"],"thread_id":row.get("thread_id"),
            "crm_activity_proposal":{"contact_id":p["contact_id"],"direction":"OUTBOUND",
                                      "provider_id":row["provider_id"],"subject":p["subject"],
                                      "observed_at":row["completed_at"],"write_authorized":False},
            "reply_review":inbound,"review_due":due,
            "followup_draft_review_due":clock().date().isoformat()>=due and inbound["state"]=="NO_MATCH_OBSERVED",
            "followup_allowed":False}

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation",choices=("stage","execute","observe"))
    parser.add_argument("--owner",required=True,help="Existing verified FRIDAY principal; private.")
    parser.add_argument("--input",type=Path)
    parser.add_argument("--id")
    parser.add_argument("--confirm-exact-approved-send",action="store_true")
    args=parser.parse_args()
    import boto3
    session=boto3.Session(region_name="ap-south-1")
    identity=session.client("sts").get_caller_identity()
    if identity["Account"]!="197517025619" or identity["Arn"].endswith(":root"):
        raise SystemExit("Expected non-root account operator")
    db=session.resource("dynamodb");table=db.Table("launchlayer-friday-next");ledger=db.Table("launchlayer-sales-dev-ledger")
    ssm=session.client("ssm")
    try:
        if args.operation=="stage":
            if not args.input or args.input.stat().st_size>16000:raise ValueError("private input required")
            p=json.loads(args.input.read_text())
            if set(p)!={"source","email","subject","body"}:raise ValueError("exact input fields")
            result=stage(table,args.owner,**p)
        elif args.operation=="execute":
            result=execute(ledger,table,ssm,args.owner,args.id,enabled=args.confirm_exact_approved_send)
        else:
            result=observe(ledger,table,args.owner,args.id,e.ReadMailbox(e.secure_json(ssm,e.READ_PARAMETER)))
        print(json.dumps(result,ensure_ascii=False))
    except Exception as exc:
        print(json.dumps({"status":"HELD","reason":type(exc).__name__}))
        raise SystemExit(1) from None

if __name__=="__main__":main()
