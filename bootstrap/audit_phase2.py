"""Read-only Phase 2 live audit. Prints aggregate evidence, never secrets or contact data."""
import json
import hashlib
from datetime import datetime,timedelta,timezone
import boto3
from botocore.config import Config

IST=timezone(timedelta(hours=5,minutes=30))
ACCOUNT="197517025619"
REGION="ap-south-1"
AGENTS=("friday-next","nick-fury","black-widow","doctor-strange","spiderman","iron-man","hawkeye","captain-america","vision")
STAGES=("research","strategy","content","quality","approval","publication","engagement","attribution")
SECRETS=("gemini/api-key","publora/secure-key","gmail/oauth","gmail/send-oauth","hubspot/deals-read","calendly/read-token","youtube/oauth","instagram/access-token")

def digest(x):
    return hashlib.sha256(json.dumps(x,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()

def observe(fn):
    try:return fn()
    except Exception as exc:return {"state":"UNAVAILABLE","reason":type(exc).__name__}

def summarize(table,day):
    item=table.get_item(Key={"pk":"nickfury#plan#"+day},ConsistentRead=True).get("Item",{})
    if not item.get("data"):return {"day":day,"state":"NOT_RUN"}
    p=json.loads(item["data"])
    if p.get("day")!=day or [x["stage"] for x in p["tasks"]]!=list(STAGES):
        return {"day":day,"state":"INVALID"}
    rows=[]
    for t in p["tasks"]:
        r=table.get_item(Key={"pk":"nickfury#result#"+day+"#"+t["stage"]},ConsistentRead=True).get("Item",{})
        value=json.loads(r.get("data","{}"));e=value.get("evidence")
        rows.append({"stage":t["stage"],"status":t["status"],"overdue":bool(t.get("overdue")),
                     "result_status":value.get("status"),"result_digest_valid":digest(e)==value.get("evidence_sha256") if isinstance(e,dict) else None,
                     "accepted_result_matches":digest(t["result"])==digest(value) if t.get("status")=="COMPLETE" and isinstance(t.get("result"),dict) and value else None})
    return {"day":day,"state":"OBSERVED","updated":p.get("updated"),"stages":rows}

def main():
    session=boto3.Session(region_name=REGION)
    if session.client("sts").get_caller_identity()["Account"]!=ACCOUNT:raise SystemExit("STOP: wrong account")
    cfg=Config(retries={"total_max_attempts":1},connect_timeout=4,read_timeout=12)
    fn=session.client("lambda",config=cfg);events=session.client("events",config=cfg)
    db=session.resource("dynamodb",config=cfg).Table("launchlayer-friday-next")
    ssm=session.client("ssm",config=cfg)
    now=datetime.now(IST)
    def agent(name):
        r=fn.get_function_configuration(FunctionName="launchlayer-"+name)
        return {"state":r.get("State"),"update":r.get("LastUpdateStatus"),"runtime":r.get("Runtime"),"timeout":r.get("Timeout"),"memory":r.get("MemorySize"),"code_sha256":r.get("CodeSha256")}
    def schedules():
        out=[]
        for page in events.get_paginator("list_rules").paginate(NamePrefix="launchlayer"):
            for rule in page["Rules"]:
                name=rule["Name"]
                out.append({"name":name,"state":rule["State"],"schedule":rule.get("ScheduleExpression")})
                if len(out)>80:raise ValueError("too many rules")
        return out
    # Metadata only: no decryption or retrieval of parameter values.
    def credential(name):
        r=ssm.describe_parameters(ParameterFilters=[{"Key":"Name","Option":"Equals","Values":["/launchlayer/"+name]}],MaxResults=10)
        return {"state":"PRESENT" if r["Parameters"] else "NOT_FOUND","type":r["Parameters"][0].get("Type") if r["Parameters"] else None}
    def delivery():
        day=now.date().isoformat()
        out={}
        for k in ("status","linkedin"):
            r=db.get_item(Key={"pk":"nickfury#delivery#"+day+"#"+k},ConsistentRead=True).get("Item",{})
            d=json.loads(r.get("data","{}"))
            out[k]={"status":d.get("status"),"legacy_publisher_disabled":d.get("legacy_publisher_disabled"),"channels":{c:{"connection_status":v.get("connection_status"),"media_status":v.get("media_status")} for c,v in d.get("channels",{}).items()}}
        return out
    report={"observed_at":now.isoformat(),"scope":"Read-only live AWS metadata and stored workflow evidence, not a new provider call.",
            "agents":{a:observe(lambda a=a:agent(a)) for a in AGENTS},"schedules":observe(schedules),
            "plans":[observe(lambda d=(now.date()-timedelta(days=i)).isoformat():summarize(db,d)) for i in range(3)],
            "credential_metadata":{s:observe(lambda s=s:credential(s)) for s in SECRETS},"delivery":observe(delivery)}
    print(json.dumps(report,indent=2))
    print("NO WRITES; NO EMAILS OR POSTS SENT; NO MODEL CALLS")

if __name__=="__main__":main()
