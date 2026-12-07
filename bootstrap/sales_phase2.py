"""Private owner-operated sales queue. No scheduled sends; no public contact scraping.

All drafts and approval records live in DynamoDB, never in the repository.
Use a verified first-party request/contact channel. Approval is not a send.
"""
import argparse
import hashlib
import json
import re
from datetime import datetime,timedelta,timezone
from botocore.exceptions import ClientError

IST=timezone(timedelta(hours=5,minutes=30))
ACCOUNT="197517025619"
REGION="ap-south-1"
TTL=45*86400
MAILBOX="admin@launchlayer.in"
CLASSIFIER="strict-procurement-v2"
DRAFT_PREFIX="phase2#sales#v2#"
OFFERS={"AWS":"AWS infrastructure assessment","FinOps":"Cloud cost and FinOps assessment",
        "Kubernetes":"Kubernetes reliability assessment","Terraform":"Infrastructure-as-code review",
        "DevOps":"CI/CD and DevOps assessment","SRE":"Site reliability assessment",
        "CI/CD":"Deployment pipeline review","observability":"Observability and incident readiness review",
        "cloud infrastructure":"Cloud infrastructure assessment","AI infrastructure":"AI infrastructure readiness assessment"}

def digest(x):
    return hashlib.sha256(json.dumps(x,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()

def now():return datetime.now(IST)
def get(table,key):
    return table.get_item(Key={"pk":key},ConsistentRead=True).get("Item",{})

def report(table,day):
    row=get(table,"nickfury#buyers#"+day+"#v2")
    if not row:return None
    record=json.loads(row["data"]);data=record.get("report")
    if record.get("status")!="OBSERVED" or record.get("day")!=day or record.get("producer")!="Black Widow" or not isinstance(data,dict) or data.get("classifier")!=CLASSIFIER or digest(data)!=record.get("report_sha256"):
        raise ValueError("buyer report not verified")
    observed=datetime.fromisoformat(data["observed_at"])
    if observed.utcoffset() is None or not timedelta(0)<=now()-observed<=timedelta(days=2):
        raise ValueError("buyer report is stale")
    return data

def make_draft(candidate):
    if candidate.get("classifier")!=CLASSIFIER or candidate.get("state")!="REVIEW_REQUIRED" or not re.fullmatch(r"hn-[0-9]{1,12}",candidate.get("reference","")) or candidate.get("url")!="https://news.ycombinator.com/item?id="+candidate["reference"][3:]:
        raise ValueError("invalid candidate")
    topic=candidate.get("topic")
    if topic not in OFFERS:raise ValueError("unsupported topic")
    posted=datetime.fromisoformat(candidate["posted"])
    if posted.utcoffset() is None or not timedelta(0)<=now()-posted<=timedelta(days=7):
        raise ValueError("request expired")
    offer=OFFERS[topic]
    return {"classifier":CLASSIFIER,"reference":candidate["reference"],"source":candidate["url"],"request_excerpt":candidate["request_excerpt"][:400],
        "topic":topic,"offer":offer,"recipient":None,"channel":"PUBLIC_REQUEST_RESPONSE",
        "subject":"Re: "+offer,
        "body":"Hi, I saw your request concerning "+topic+". I run LaunchLayer, a Cloud and DevOps services team. If you are still looking for external support, we could start with a short discussion about the scope, constraints and timeline to see whether we are a fit. Happy to share a relevant approach before you decide. If the request is closed, no response is needed.\n\nShreyo\nLaunchLayer\nhttps://launchlayer.in",
        "qualification":"Unverified candidate; owner must check the request, commercial fit, open status and permitted response channel."}

def prepare(table,day):
    data=report(table,day)
    if data is None:return {"status":"NO_OBSERVED_BUYER_REPORT","created":0}
    created=0;held=0
    for c in data["candidates"][:20]:
        try:payload=make_draft(c)
        except (KeyError,TypeError,ValueError):held+=1;continue
        key=DRAFT_PREFIX+payload["reference"]
        record={"pk":key,"status":"DRAFT","rev":1,"fingerprint":digest(payload),"data":json.dumps(payload,ensure_ascii=False),"created_at":now().isoformat(),"expires":int(now().timestamp())+TTL}
        try:
            table.put_item(Item=record,ConditionExpression="attribute_not_exists(pk)")
            created+=1
        except ClientError as exc:
            if exc.response["Error"]["Code"]!="ConditionalCheckFailedException":raise
            held+=1
    return {"status":"PREPARED","created":created,"existing_or_held":held,"emails_sent":0}

def review(table,reference):
    if not re.fullmatch(r"hn-[0-9]{1,12}",reference):raise ValueError("invalid reference")
    row=get(table,DRAFT_PREFIX+reference)
    if not row:raise LookupError("v2 draft unavailable; legacy drafts are excluded from review and approval")
    payload=json.loads(row["data"])
    if payload.get("classifier")!=CLASSIFIER or digest(payload)!=row.get("fingerprint"):raise ValueError("draft integrity")
    return {"reference":reference,"status":row["status"],"fingerprint":row["fingerprint"],"payload":payload}

def decide(table,reference,fingerprint,decision,verified):
    if decision not in ("APPROVE","REJECT"):raise ValueError("invalid decision")
    if decision=="APPROVE" and verified is not True:raise PermissionError("owner verification required")
    r=review(table,reference)
    if r["status"]!="DRAFT" or r["fingerprint"]!=fingerprint:raise PermissionError("exact pending draft required")
    row=get(table,DRAFT_PREFIX+reference)
    created=datetime.fromisoformat(row["created_at"])
    if not timedelta(0)<=now()-created<=timedelta(days=2):raise ValueError("draft expired")
    state="APPROVED_MANUAL_RESPONSE" if decision=="APPROVE" else "REJECTED"
    table.update_item(Key={"pk":row["pk"]},UpdateExpression="SET #s=:new, decided_at=:at ADD rev :one",
      ConditionExpression="#s=:draft AND fingerprint=:hash AND rev=:rev",
      ExpressionAttributeNames={"#s":"status"},ExpressionAttributeValues={":new":state,":at":now().isoformat(),":one":1,":draft":"DRAFT",":hash":fingerprint,":rev":row["rev"]})
    return {"status":state,"reference":reference,"emails_sent":0,"note":"Approval permits owner review/manual response in the source channel only. No Gmail submission."}

def main():
    import boto3
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=("prepare","list","review","approve","reject"))
    parser.add_argument("--day",default=now().date().isoformat())
    parser.add_argument("--reference")
    parser.add_argument("--fingerprint")
    parser.add_argument("--verified-request",action="store_true",help="Owner confirmed request still open, fit and allowed response channel")
    a=parser.parse_args()
    session=boto3.Session(region_name=REGION)
    caller=session.client("sts").get_caller_identity()
    if caller["Account"]!=ACCOUNT or caller["Arn"].endswith(":root"):raise SystemExit("STOP: wrong AWS identity")
    table=session.resource("dynamodb").Table("launchlayer-friday-next")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}",a.day):raise SystemExit("STOP: invalid day")
    try:
        if a.action=="prepare":result=prepare(table,a.day)
        elif a.action=="list":
            data=report(table,a.day)
            result={"status":"OBSERVED" if data else "NO_OBSERVED_BUYER_REPORT","candidates":[{"reference":c["reference"],"topic":c["topic"],"source":c["url"],"request":c["request_excerpt"],"draft_status":get(table,DRAFT_PREFIX+c["reference"]).get("status","NOT_PREPARED")} for c in (data or {}).get("candidates",[])]}
        elif a.action=="review":result=review(table,a.reference)
        else:result=decide(table,a.reference,a.fingerprint,a.action.upper(),a.verified_request)
        print(json.dumps(result,ensure_ascii=False,indent=2))
    except Exception as exc:
        raise SystemExit("STOP: "+type(exc).__name__+"; no outbound action performed") from None

if __name__=="__main__":main()
