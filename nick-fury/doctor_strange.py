"""Doctor Strange: evidence-bound campaign briefs, no publishing or model calls."""
import hashlib
import json
import os
from datetime import datetime, timedelta, timezone
from botocore.exceptions import ClientError

IST=timezone(timedelta(hours=5,minutes=30))
TTL=45*86400
# Commercial positioning hypotheses, not facts about the researched audience.
POSITIONING={
    "AWS":("SaaS founder or agency CTO","AWS infrastructure assessment","Review cost, resilience and operational ownership"),
    "Kubernetes":("Platform engineering lead","Kubernetes reliability assessment","Review workload health, resource sizing and rollout safety"),
    "Terraform":("Agency CTO or platform lead","Infrastructure-as-code assessment","Review state, drift, module reuse and change controls"),
    "DevOps":("Engineering manager or agency delivery lead","DevOps delivery assessment","Review deployment bottlenecks and repeatability"),
    "FinOps":("SaaS founder or cloud engineering lead","Cloud cost assessment","Review usage, allocation and unit-cost trends"),
    "SRE":("Engineering manager or SRE lead","Reliability assessment","Review service objectives, incidents and alerting"),
    "CI/CD":("Engineering manager","CI/CD reliability assessment","Review pipeline failures, rollback and release controls"),
    "observability":("SaaS engineering lead","Observability assessment","Review signal coverage, alert quality and incident diagnosis"),
    "cloud infrastructure":("Agency CTO or SaaS founder","Cloud infrastructure assessment","Review architecture, operational ownership and costs"),
    "AI infrastructure":("AI platform lead or SaaS CTO","AI infrastructure assessment","Review serving capacity, reliability and cost drivers"),
}
CHANNELS={
    "LinkedIn":{"format":"Practical engineering post","direction":"Explain one diagnostic approach and its business relevance; invite a scoped conversation."},
    "Instagram":{"format":"Reel script and caption","direction":"Use a visual hook, one observable symptom, a safe check and a clear next step."},
    "YouTube":{"format":"Short script and title","direction":"Explain a technical problem and a reversible diagnostic; invite a service inquiry."},
}

def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()

def brief_from(research,now):
    report=research["report"]
    evidence=research["evidence"]
    if research["status"]!="COMPLETE" or research["producer"]!="Black Widow" or research["stage"]!="research":
        raise ValueError("research not accepted")
    if digest(report)!=evidence["report_sha256"] or digest(evidence)!=research["evidence_sha256"]:
        raise ValueError("research fingerprint mismatch")
    if evidence["observed_at"]!=report["observed_at"]:
        raise ValueError("observation mismatch")
    observed=datetime.fromisoformat(report["observed_at"])
    if observed.utcoffset() is None or not 0<=(now-observed).total_seconds()<=86400:
        raise ValueError("research observation stale")
    signals=report["discussions"]
    if not isinstance(signals,list) or not signals or evidence["source_urls"]!=[s["url"] for s in signals]:
        raise ValueError("missing source evidence")
    eligible=[]
    for signal in signals:
        posted=datetime.fromisoformat(signal["posted"])
        if (signal.get("type")=="discussion" and signal.get("topic") in POSITIONING
            and posted.utcoffset() is not None and 0<=(observed-posted).total_seconds()<=7*86400
            and isinstance(signal.get("title"),str) and signal["title"].strip()
            and signal["url"].startswith("https://")):
            eligible.append(signal)
    if not eligible:
        raise ValueError("no eligible signal")
    # Respect Black Widow's ordering; don't compare incomparable platform counts.
    selected=eligible[0]
    audience,offer,angle=POSITIONING[selected["topic"]]
    return {
        "research_sha256":evidence["report_sha256"],"selected_signal":selected,
        "source_urls":[selected["url"]],"audience":audience,"offer":offer,
        "campaign_objective":"Qualified service inquiries",
        "problem_hypothesis":angle,
        "creative_direction":"Use the selected discussion headline as a starting point; explain the relevant technical diagnostic in original language.",
        "cta":"Would a focused "+offer.lower()+" help your team?",
        "channels":CHANNELS,
        "experiment":{"variable":"Opening hook","hypothesis":"A problem-led hook may attract relevant service inquiries",
                      "comparison":"Compare only against a similar channel, format and observation window; no baseline assumed"},
        "measurement":{"primary":"Qualified inquiries linked to the campaign","secondary":["Discovery calls booked","Attributed proposals","Attributed closed-won revenue"],
                       "windows_hours":[24,72,168],"baseline":None},
        "limitations":["Audience, problem and offer are hypotheses, not verified buyer requirements",
                       "Community interest is not proof of purchase intent",
                       "Underlying claims require Iron Man source verification",
                       "No invented client stories, numerical savings, pricing or delivery guarantees"],
        "coverage":report.get("coverage",{}),
        "buyer_candidates_count":len(report.get("buyer_candidates",[]))
    }

def run(table,day,now,clock=lambda:datetime.now(IST)):
    if day!=now.astimezone(IST).date().isoformat():
        return {"status":"REJECTED"}
    row=table.get_item(Key={"pk":"nickfury#plan#"+day},ConsistentRead=True).get("Item",{})
    plan=json.loads(row.get("data","{}"))
    tasks={t["stage"]:t for t in plan.get("tasks",[])}
    task=tasks.get("strategy",{});research=tasks.get("research",{})
    if (task.get("owner")!="Doctor Strange" or task.get("status")!="ASSIGNED" or task.get("assignment_id")!=day+":strategy"
        or research.get("status")!="COMPLETE"):
        return {"status":"NO_ASSIGNMENT"}
    key="nickfury#result#"+day+"#strategy"
    base={"assignment_id":task["assignment_id"],"stage":"strategy","producer":"Doctor Strange"}
    expiry=int(now.timestamp())+TTL
    try:
        table.put_item(Item={"pk":key,"data":json.dumps(dict(base,status="RUNNING")),"status":"RUNNING","expires":expiry},
                       ConditionExpression="attribute_not_exists(pk)")
    except ClientError as exc:
        if exc.response["Error"]["Code"]=="ConditionalCheckFailedException":
            return {"status":"ALREADY_CLAIMED"}
        raise
    result=dict(base,status="BLOCKED")
    try:
        brief=brief_from(research["result"],now)
        e={k:brief[k] for k in ("audience","offer","campaign_objective","research_sha256")}
        e["brief_sha256"]=digest(brief)
        result.update(status="COMPLETE",brief=brief,evidence=e,evidence_sha256=digest(e))
    except (KeyError,TypeError,ValueError) as exc:
        result["reason"]="Research or strategy evidence invalid: "+type(exc).__name__
    result["completed_at"]=clock().isoformat()
    table.put_item(Item={"pk":key,"data":json.dumps(result,ensure_ascii=False),"status":result["status"],"expires":expiry},
                   ConditionExpression="#s = :s",ExpressionAttributeNames={"#s":"status"},ExpressionAttributeValues={":s":"RUNNING"})
    return {"status":result["status"],"day":day,"channels":len(result.get("brief",{}).get("channels",{}))}

def handler(event,context):
    import boto3
    if not isinstance(event,dict) or set(event)!={"action","day"} or event["action"]!="doctor_strange_strategy":
        return {"status":"REJECTED"}
    result=run(boto3.resource("dynamodb").Table(os.environ["WORKFLOW_TABLE"]),event["day"],datetime.now(IST))
    print(json.dumps(result))
    return result
