"""R4.2 native sales operator tick. Existing DynamoDB, Gmail, and FRIDAY only.
No HubSpot. Discovery intake is a private review, never inferred consent.
Use the existing operator account; no schedule is installed by this module.
"""
import argparse
import json
import time
from datetime import datetime,timedelta
from pathlib import Path
import daredevil as d
import gmail_eligibility as e
import gmail_outbound as o
import native_crm as n
import sales_signature as sig

TOPICS=("AWS","DevOps","Kubernetes","Terraform","FinOps","SRE","AI infrastructure","CI/CD","cloud infrastructure","cloud migration","cloud cost","cloud cost optimization","infrastructure as code","observability","platform engineering","deployment automation","reliability")
def discovery(table,day,now):
    row=table.get_item(Key={"pk":"nickfury#buyers#"+day+"#v2"},ConsistentRead=True).get("Item",{})
    if not row:return None
    v=json.loads(row.get("data","{}"));r=v.get("report",{})
    if row.get("status")!="OBSERVED" or v.get("status")!="OBSERVED" or v.get("day")!=day or v.get("producer")!="Black Widow" or r.get("classifier")!="strict-procurement-v2" or o.fingerprint(r)!=v.get("report_sha256"):raise ValueError("unaccepted discovery")
    if not e.fresh(r.get("observed_at"),timedelta(hours=24),lambda:now):raise ValueError("stale discovery")
    return r

def buyer_proposals(report,now):
    """Bounded review evidence inside the existing owner slot; no new polling or writes."""
    if report is None:return {"state":"NOT_OBSERVED","candidate_count":None,"items":[],"send_authorized":False}
    import re
    coverage=report.get("coverage",{})
    procurement=report.get("procurement_coverage")
    complete=bool(coverage) and all(v=="OK" for v in coverage.values()) and procurement=="OBSERVED"
    observed=any(v=="OK" for v in coverage.values()) or procurement in ("OBSERVED","PARTIAL")
    items=[];seen=set();invalid=0
    for key,pattern,state,action in (
        ("candidates",r"https://news\.ycombinator\.com/item\?id=[0-9]{1,12}","REVIEW_REQUIRED","VERIFY_PUBLIC_REQUEST"),
        ("procurement_candidates",r"https://www\.find-tender\.service\.gov\.uk/Notice/[0-9]{6}-[0-9]{4}","TENDER_REVIEW_REQUIRED","VERIFY_TENDER_ELIGIBILITY")):
        for row in report.get(key,[])[:20]:
            try:
                url=row["url"];topic=row["topic"]
                if not re.fullmatch(pattern,url) or row["state"]!=state or not isinstance(topic,str) or topic.lower() not in {v.lower() for v in TOPICS}:raise ValueError("candidate")
                if not e.fresh(row["posted"],timedelta(days=7),lambda:now):raise ValueError("stale")
                if key=="procurement_candidates" and datetime.fromisoformat(row["deadline"])<=now:raise ValueError("closed")
                if url in seen:continue
                seen.add(url)
                if len(items)<10:items.append({"url":url,"topic":topic,"posted":row["posted"],"next_action":action})
            except (ValueError,TypeError,KeyError):invalid+=1
    return {"state":"OBSERVED" if complete and not invalid else "PARTIAL" if observed else "UNAVAILABLE","candidate_count":len(seen) if complete and not invalid else None,"items":items,"omitted":max(0,len(seen)-len(items)),"held":invalid,"send_authorized":False,"scope":"Existing bounded public-source observations; no verified company, buyer authority or contact permission."}

def intake(table,owner,report,now):
    if report is None:return {"state":"NOT_OBSERVED","staged":0}
    items,_=d.friday.sales_read(table,owner,now)
    seen={i["payload"]["source"].rstrip("/") for i in items}
    staged=0;held=0
    for raw in report.get("candidates",[])[:20]+report.get("procurement_candidates",[])[:10]:
        if staged>=5:break
        try:
            source=raw["url"];topic=raw["topic"]
            if not isinstance(topic,str) or topic.lower() not in {v.lower() for v in TOPICS}:raise ValueError("unsupported topic")
            if not e.fresh(raw.get("posted"),timedelta(days=7),lambda:now):raise ValueError("stale candidate")
            if source.rstrip("/") in seen:continue
            if source.startswith("https://www.find-tender.service.gov.uk/Notice/"):
                if raw.get("state")!="TENDER_REVIEW_REQUIRED" or datetime.fromisoformat(raw["deadline"])<=now:raise ValueError("closed tender")
                channel="TENDER_REVIEW";subject="Review tender: "+topic
                body="Verify the current notice, amendments, supplier eligibility, scope, commercial terms and official submission process. LaunchLayer could review a defined "+topic+" work package if eligible. No email or bid is authorized."
            elif source.startswith("https://news.ycombinator.com/item?id=") and raw.get("state")=="REVIEW_REQUIRED":
                channel="PUBLIC_RESPONSE";subject="Re: "+topic+" support"
                body="Hi, I saw your request for "+topic+" support. LaunchLayer provides specialist Cloud and DevOps delivery. If the requirement is still open, would you be interested in a brief discussion of scope and timeline? If not relevant, no reply is needed."
            else:raise ValueError("unsupported source")
            p=d.friday.sales_payload({"source":source,"channel":channel,"recipient":"","subject":subject,"body":body})
            if d.friday.sales_suppressed(table,owner,p):held+=1;continue
            _,rev=d.friday.sales_read(table,owner,now)
            response=d.friday.sales_action(table,owner,{"action":"sales_create","revision":rev,"payload":p},now)
            if response["statusCode"]!=200:held+=1;continue
            staged+=1;seen.add(source.rstrip("/"))
        except (ValueError,TypeError,KeyError):held+=1
    return {"state":"REVIEW_ONLY","staged":staged,"held":held,"qualified_leads":None}

def prepare_contacts(crm,table,ledger,mailbox,owner,now,limit=5):
    data,rev=crm.read()
    if not rev:return {"state":"NOT_MIGRATED","staged":0}
    staged=0;held=0
    for cid,c in sorted(data["contacts"].items()):
        if staged>=limit:break
        email=c.get("email")
        if not email or c.get("permission")!="EXPLICIT_EMAIL_PERMISSION":continue
        try:
            if not crm.eligible(email,cid,crm.sub):raise PermissionError("native permission stale")
            if any(a["contact_id"]==cid for a in data["activities"].values()):continue
            company=data["companies"][c["company_id"]]
            if not company.get("name"):raise ValueError("company missing")
            consent=ledger.get_item(Key={"pk":e.CONSENT+e.hash_text(email)},ConsistentRead=True).get("Item",{})
            if (consent.get("state")!="EXPLICIT_EMAIL_PERMISSION" or consent.get("verified_by")!=o.MAILBOX or consent.get("email")!=email or consent.get("contact_id")!=cid or consent.get("subscription_id")!=crm.sub or consent.get("evidence_sha256")!=c.get("evidence_sha256") or not e.fresh(consent.get("verified_at"),e.MAX_CONSENT_AGE,lambda:now)):raise PermissionError("matching permission required")
            for target in (email,email.rsplit("@",1)[1]):
                if ledger.get_item(Key={"pk":e.SUPPRESS+e.hash_text(target)},ConsistentRead=True).get("Item"):raise PermissionError("suppressed")
            if ledger.get_item(Key={"pk":e.RECIPIENT+e.hash_text(email)},ConsistentRead=True).get("Item"):raise PermissionError("already claimed")
            source="nativecrm:contact:"+cid
            # Do not copy untrusted CRM text into headers or claim a current need.
            company_name=" ".join(str(company["name"]).split())[:100]
            subject="LaunchLayer · specialist Cloud and DevOps support"
            body="Hello,\n\nI'm reaching out from LaunchLayer regarding potential specialist Cloud and DevOps delivery for "+company_name+". We can scope a focused AWS infrastructure, Terraform, CI/CD or FinOps assessment where useful. Would you be open to discussing a specific requirement? If this is not relevant, please let me know and I won't follow up."
            p=d.make_draft(source,email,subject,body)
            if d.friday.sales_suppressed(table,owner,p) or mailbox.clear_history(email) is not True:raise PermissionError("prior contact or suppression")
            result=d.stage(table,owner,source,email,subject,body,clock=lambda:now)
            if result["status"]=="AWAITING_OWNER":staged+=1
            elif result["status"]!="ALREADY_STAGED":held+=1
        except Exception:held+=1
    return {"state":"REVIEW_ONLY","staged":staged,"held":held}

def followups(crm,mailbox,now):
    # Fresh exact inbound checks and whole-history reconciliation precede review.
    data,rev=crm.read()
    if not rev:return {"state":"NOT_MIGRATED","drafts":[]}
    due=crm.followup_review()["due"];drafts=[];held=0
    for item in due[:5]:
        contact=data["contacts"][item["contact_id"]];email=contact["email"]
        try:
            if not crm.eligible(email,item["contact_id"],crm.sub) or mailbox.inbound_review(email)["state"]!="NO_MATCH_OBSERVED":raise PermissionError()
            row=data["activities"][n.ident("gmail",item["provider_id"])]
            if row["thread_id"]!=item["thread_id"]:raise ValueError("thread mismatch")
            # Review-only payload; the existing outbound transport refuses followups.
            subject=row["subject"]
            if not subject.lower().startswith("re:"):subject="Re: "+subject
            body=sig.append("Hi, following up on our previous discussion about LaunchLayer's Cloud and DevOps services. If the requirement is still active, would a short scope discussion be useful? If this is not relevant, please let me know and I won't follow up.")
            drafts.append({"contact_id":item["contact_id"],"recipient":email,"subject":subject,"body":body,"thread_id":item["thread_id"],"prior_message_id":item["provider_id"],"state":"REVIEW_REQUIRED_NOT_SENDABLE"})
        except Exception:held+=1
    return {"state":"REVIEW_ONLY","drafts":drafts,"held":held}

def inbound_replies(crm,now,limit=10):
    """Contacts whose latest recorded activity is an inbound reply from the last 7 days; review only."""
    try:data,rev=crm.read()
    except Exception:return []
    if not rev:return []
    latest={}
    for a in data["activities"].values():
        try:
            at=datetime.fromisoformat(a["at"]);cid=a["contact_id"]
            if at.utcoffset() is None:continue
        except (KeyError,TypeError,ValueError):continue
        if cid not in latest or at>latest[cid][0]:latest[cid]=(at,a.get("direction"))
    due=sorted(((at,cid) for cid,(at,direction) in latest.items() if direction=="INBOUND" and timedelta(0)<=now-at<=timedelta(days=7)),reverse=True)
    return [{"priority":0,"kind":"INBOUND_REPLY","source":"native_crm","next_action":"REVIEW_INBOUND_REPLY","ref":cid,"send_authorized":False} for _,cid in due[:limit]]

def bounded_request(seconds=180,clock=time.monotonic,request=o.request_json):
    deadline=clock()+seconds
    def call(url,headers=None,data=None):
        if clock()>=deadline:raise TimeoutError("mail review time budget exhausted")
        return request(url,headers,data)
    return call

def tick(table,ledger,ssm,owner,*,confirm_sync=False,execute_approved=False,clock=e.now,request=None):
    d.validate_owner(owner);now=clock();day=now.astimezone(o.IST).date().isoformat()
    crm=n.CRM(table,owner,clock)
    if crm.summary()["state"]!="OBSERVED":return {"state":"NOT_MIGRATED","sent":0}
    try:
        report=discovery(table,day,now)
        proposals=buyer_proposals(report,now)
    except Exception:
        report=None
        proposals={"state":"HELD","candidate_count":None,"items":[],"send_authorized":False}
    try:
        review=intake(table,owner,report,now) if proposals["state"]!="HELD" else {"state":"HELD_DISCOVERY","staged":0}
    except Exception:review={"state":"HELD_DISCOVERY","staged":0}
    # Provider failure holds mail actions, not the independent discovery intake.
    try:
        mailbox=e.ReadMailbox(e.secure_json(ssm,e.READ_PARAMETER),request=request or bounded_request())
        sync=crm.sync_mail(mailbox,confirm=confirm_sync)
        follow=followups(crm,mailbox,now) if confirm_sync and not sync["held"] else {"state":"HOLD_INCOMPLETE_SYNC","drafts":[]}
    except Exception:sync={"state":"UNAVAILABLE"};follow={"state":"HOLD_INCOMPLETE_SYNC","drafts":[]}
    try:
        prepared=prepare_contacts(crm,table,ledger,mailbox,owner,now) if confirm_sync and sync.get("state")=="RECORDED" and not sync.get("held") else {"state":"HOLD_INCOMPLETE_SYNC","staged":0}
    except Exception:prepared={"state":"UNAVAILABLE","staged":0}
    sent=0;held=0;uncertain=0
    if execute_approved is True and sync.get("state")=="RECORDED" and not sync.get("held"):
        items,_=d.friday.sales_read(table,owner,now)
        for item in [x for x in items if x["status"]=="APPROVED_PENDING_ELIGIBILITY" and x.get("send_authorized_by")==o.MAILBOX and x.get("send_authorized_hash")==x["id"] and e.fresh(x.get("send_authorized_at"),e.MAX_APPROVAL_AGE,lambda:now)][:5]:
            try:
                r=d.execute(ledger,table,ssm,owner,item["id"],enabled=True)
                if r.get("status")=="SENT":sent+=1
                elif r.get("status")=="RECONCILIATION_REQUIRED":uncertain+=1
                else:held+=1
            except Exception:held+=1
    # Autonomous lanes (default OFF; active only when runtime flags + owner config enable them).
    autonomy={"warm":{"state":"DISABLED","sent":0},"cold_batch":{"state":"DISABLED","sent":0},"bookings":{"state":"DISABLED","sent":0},"enrichment":{"state":"DISABLED","added":0}}
    import os
    if os.environ.get("AUTONOMY_ENABLED")=="true":
        try:
            cfg,_=d.friday.autonomy_load_config(table,owner)
            if cfg["global_enabled"] and not cfg["kill_switch"]:
                if sync.get("state")=="RECORDED" and not sync.get("held"):
                    autonomy["warm"]=d.execute_warm_lanes(ledger,table,ssm,owner,crm,clock=clock,request=request or o.request_json)
                    autonomy["cold_batch"]=d.execute_approved_cold_batch(ledger,table,ssm,owner,crm,clock=clock)
                if os.environ.get("AUTO_BOOKING_ENABLED")=="true" and cfg["email"]["booking_confirmations_enabled"]:
                    autonomy["bookings"]=d.process_booking_confirmations(ledger,table,ssm,owner,crm,clock=clock,request=request or o.request_json)
                if os.environ.get("AUTO_ENRICH_ENABLED")=="true" and cfg["extras"]["lead_enrichment_enabled"] and report is not None:
                    cands=[{"domain":r.get("domain") or "","name":r.get("company") or r.get("topic") or "","source_id":r.get("id") or str(i)} for i,r in enumerate(report.get("candidates",[])[:10]) if r.get("domain")]
                    if cands:
                        autonomy["enrichment"]=crm.enrich_companies(cands,confirm=True)
        except Exception:
            autonomy["error"]="HELD"
    queue=inbound_replies(crm,now)
    for item in follow.get("drafts",[]):
        queue.append({"priority":1,"kind":"DUE_FOLLOWUP","source":"native_crm","next_action":"REVIEW_FOLLOWUP_DRAFT","ref":item.get("contact_id") or item.get("thread_id"),"send_authorized":False})
    for item in proposals.get("items",[]):
        queue.append({"priority":2,"kind":"VERIFIED_REQUEST","source":item.get("source","black_widow"),"next_action":item.get("next_action","VERIFY_PUBLIC_REQUEST"),"ref":item.get("url"),"send_authorized":False})
    return {"state":"OBSERVED","day":day,"discovery":review,"buyer_proposals":proposals,"first_contact_drafts":prepared,"sync":sync,"followups":follow,"daily_review_queue":queue,"sent":sent,"send_held":held,"uncertain":uncertain,"autonomy":autonomy,"owner_approval_required":True,"crm":crm.summary()}

def handler(event,context):
    """Optional Lambda entry point; requires reviewed runtime deployment.
    At-most-once per slot claim. A failed/ambiguous slot is held, not retried.
    No PII in return/log; private report written to existing owner namespace.
    """
    import os
    import boto3
    from botocore.exceptions import ClientError
    now=e.now();day=now.astimezone(o.IST).date().isoformat()
    if event=={"action":"native_sales_preview","day":day}:
        try:
            owner=os.environ.get("NATIVE_CRM_OWNER");d.validate_owner(owner)
            table=boto3.resource("dynamodb").Table("launchlayer-friday-next")
            crm=n.CRM(table,owner)
            summary=crm.summary()
            try:
                report=discovery(table,day,now)
                buyers={"state":"OBSERVED","public_requests":len(report.get("candidates",[])),"public_tenders":len(report.get("procurement_candidates",[]))} if report is not None else {"state":"NOT_OBSERVED"}
            except Exception:buyers={"state":"HELD"}
            try:
                mb=e.ReadMailbox(e.secure_json(boto3.client("ssm"),e.READ_PARAMETER),request=bounded_request(30))
                mb.identity();mail="VERIFIED_READONLY"
            except Exception:mail="UNAVAILABLE"
            return {"state":"PREVIEW","crm":summary,"buyers":buyers,"gmail_read":mail,"send_enabled":os.environ.get("NATIVE_SEND_ENABLED")=="true","sent":0,"writes":0}
        except Exception as exc:return {"state":"HELD","reason":type(exc).__name__,"sent":0,"writes":0}
    if not isinstance(event,dict) or set(event)!={"action","day","slot"} or event["action"]!="native_sales_tick" or event["day"]!=day or event["slot"] not in ("08:00","12:00","16:00","19:00"):return {"state":"REJECTED"}
    # Only accept the current slot within a small delivery tolerance.
    slot=datetime.fromisoformat(day+"T"+event["slot"]+":00").replace(tzinfo=o.IST)
    if not timedelta(0)<=now-slot<=timedelta(minutes=5):return {"state":"REJECTED_STALE"}
    owner=os.environ.get("NATIVE_CRM_OWNER");d.validate_owner(owner)
    db=boto3.resource("dynamodb");table=db.Table("launchlayer-friday-next");ledger=db.Table("launchlayer-sales-dev-ledger")
    key=owner+"#native-sales-slot#"+day+"#"+event["slot"]
    try:
        table.put_item(Item={"pk":key,"state":"RUNNING","expires":int(now.timestamp())+45*86400},ConditionExpression="attribute_not_exists(pk)")
    except ClientError as exc:
        if exc.response["Error"]["Code"]=="ConditionalCheckFailedException":return {"state":"ALREADY_CLAIMED"}
        raise
    try:
        result=tick(table,ledger,boto3.client("ssm"),owner,confirm_sync=True,execute_approved=os.environ.get("NATIVE_SEND_ENABLED")=="true")
        encoded=json.dumps(result,ensure_ascii=False)
        if len(encoded.encode())>100000:raise ValueError("report limit")
        table.put_item(Item={"pk":key,"state":result["state"],"data":encoded,"expires":int(now.timestamp())+45*86400},
                       ConditionExpression="#s=:running",ExpressionAttributeNames={"#s":"state"},ExpressionAttributeValues={":running":"RUNNING"})
        return {"state":result["state"],"sent":result.get("sent",0),"uncertain":result.get("uncertain",0)}
    except Exception:
        # Preserve a terminal hold, never reset a claimed slot.
        try:table.put_item(Item={"pk":key,"state":"HELD_RECONCILIATION_REQUIRED","expires":int(now.timestamp())+45*86400},ConditionExpression="#s=:running",ExpressionAttributeNames={"#s":"state"},ExpressionAttributeValues={":running":"RUNNING"})
        except Exception:pass
        return {"state":"HELD_RECONCILIATION_REQUIRED"}

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--owner",required=True)
    p.add_argument("--confirm-sync",action="store_true");p.add_argument("--execute-exact-approved",action="store_true")
    p.add_argument("--private-output",type=Path,required=True)
    a=p.parse_args()
    import boto3
    s=boto3.Session(region_name="ap-south-1");who=s.client("sts").get_caller_identity()
    if who["Account"]!="197517025619" or who["Arn"].endswith(":root"):raise SystemExit("Expected non-root operator")
    # Open exclusive private output before provider actions; no overwrite or stdout PII.
    import os
    fd=os.open(a.private_output,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,"w",encoding="utf-8") as out:
        try:
            db=s.resource("dynamodb")
            result=tick(db.Table("launchlayer-friday-next"),db.Table("launchlayer-sales-dev-ledger"),s.client("ssm"),a.owner,confirm_sync=a.confirm_sync,execute_approved=a.execute_exact_approved)
            json.dump(result,out,ensure_ascii=False)
            print(json.dumps({"state":result["state"],"sent":result.get("sent",0),"private_report_written":True}))
        except Exception as exc:
            json.dump({"state":"HELD","reason":type(exc).__name__},out)
            raise SystemExit(1) from None
if __name__=="__main__":main()
