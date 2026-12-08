"""Hawkeye: exact company-page delivery with private readiness and explicit owner action."""
import hashlib
import json
import os
import re
import urllib.request
from datetime import datetime,timedelta,timezone
from botocore.exceptions import ClientError

IST=timezone(timedelta(hours=5,minutes=30))
TTL=45*86400
PAGES={"LinkedIn":"linkedin-143744064","Instagram":"instagram-17841476097716229","YouTube":"youtube-UCOafZATka7QRig0GFKX9n6w"}
LINKEDIN=PAGES["LinkedIn"]
BASE="https://api.publora.com/api/v1/"
GROUP=re.compile(r"[0-9a-f]{24}")

def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None

def request(key,path,payload=None,idempotency=None):
    # No arbitrary URL, no credential in URL, no retries.
    if path not in ("platform-connections","account-context","create-post") and not re.fullmatch(r"get-post/[0-9a-f]{24}",path):
        raise ValueError("invalid provider path")
    if (path=="create-post")!=(payload is not None):
        raise ValueError("invalid method")
    headers={"x-publora-key":key,"Accept":"application/json"}
    if idempotency:
        headers["Idempotency-Key"]=idempotency
    if payload is not None:
        headers["Content-Type"]="application/json"
    req=urllib.request.Request(BASE+path,headers=headers,data=None if payload is None else json.dumps(payload).encode())
    with urllib.request.build_opener(NoRedirect()).open(req,timeout=10) as response:
        raw=response.read(500001)
    if len(raw)>500000:
        raise ValueError("provider response exceeds cap")
    result=json.loads(raw)
    if not isinstance(result,dict) or result.get("success") is not True:
        raise ValueError("provider request not confirmed")
    return result

def provider(ssm):
    secret=ssm.get_parameter(Name="/launchlayer/publora/secure-key",WithDecryption=True)["Parameter"]
    if secret["Type"]!="SecureString" or not secret["Value"].strip():
        raise PermissionError("provider credential missing")
    return lambda path,payload=None,idempotency=None:request(secret["Value"].strip(),path,payload,idempotency)

def readiness(api):
    connections=api("platform-connections")["connections"]
    ctx=api("account-context")["context"]
    if not isinstance(connections,list):
        raise ValueError("invalid connection inventory")
    monthly=ctx["quotas"]["monthlyPosts"]
    quota={x["platformSelection"]:x.get("remaining") for x in monthly.get("connections",[]) if isinstance(x,dict) and "platformSelection" in x}
    results={}
    for channel,target in PAGES.items():
        matches=[x for x in connections if isinstance(x,dict) and x.get("platformId")==target]
        item=matches[0] if len(matches)==1 else {}
        health=item.get("tokenStatus")
        connection=item.get("connectionStatus")
        remaining=monthly.get("remaining") if monthly.get("scope")=="account" else quota.get(target)
        active=connection=="active" and health in ("valid","expiring_soon")
        results[channel]={"target":target,"connected":len(matches)==1,"connection_status":connection if connection in ("active","reconnect_required") else "UNKNOWN",
                          "token_status":health if health in ("valid","expiring_soon","expired","unknown") else "unknown",
                          "remaining_monthly":remaining if type(remaining) is int and remaining>=0 else None,
                          "quota_scope":monthly.get("scope") if monthly.get("scope") in ("account","connection") else "unknown",
                          "scheduled_remaining":ctx.get("quotas",{}).get("scheduledPosts",{}).get("remaining"),
                          "ready":active and ctx.get("features",{}).get("publishing") is True and type(remaining) is int and remaining>0,
                          "media_status":"TEXT_SUPPORTED" if channel=="LinkedIn" else "RENDERED_VIDEO_REQUIRED"}
    return results

def current_plan(table,day):
    row=table.get_item(Key={"pk":"nickfury#plan#"+day},ConsistentRead=True).get("Item",{})
    return json.loads(row.get("data","{}"))

def reviewed_copy(plan,day):
    tasks={t["stage"]:t for t in plan["tasks"]}
    c,q=tasks["content"],tasks["quality"]
    if c["status"]!="COMPLETE" or q["status"]!="COMPLETE":
        raise ValueError("review required")
    c,q=c["result"],q["result"]
    if c["producer"]!="Spider-Man" or q["producer"]!="Iron Man" or c["assignment_id"]!=day+":content" or q["assignment_id"]!=day+":quality":
        raise ValueError("incorrect assignment")
    ce,qe=c["evidence"],q["evidence"]
    fingerprint=digest(c["drafts"])
    if ce["provider"]!="Gemini" or ce["model"]!="gemini-3.1-flash-lite" or digest(ce)!=c["evidence_sha256"] or digest(qe)!=q["evidence_sha256"] or ce["draft_fingerprint"]!=fingerprint or qe["draft_fingerprint"]!=fingerprint or qe["review_outcome"]!="PASS" or digest(q["review"])!=qe["review_sha256"] or q["review"]["outcome"]!="PASS":
        raise ValueError("review integrity")
    linkedin=[d for d in c["drafts"] if d["channel"]=="LinkedIn"]
    if len(linkedin)!=1 or not isinstance(linkedin[0]["copy"],str) or not 1<=len(linkedin[0]["copy"])<=3000:
        raise ValueError("invalid text")
    return linkedin[0]["copy"],fingerprint

def status_key(day):
    return "nickfury#delivery#"+day+"#status"

def delivery_key(day):
    return "nickfury#delivery#"+day+"#linkedin"

def preflight(table,day,now,api,legacy_disabled):
    try:
        channels=readiness(api)
        report={"status":"CHECKED","channels":channels}
    except Exception as exc:
        report={"status":"UNAVAILABLE","reason":type(exc).__name__}
    report.update(day=day,observed_at=now.isoformat(),legacy_publisher_disabled=legacy_disabled,
                  publication_scope="LinkedIn text only; no rendered media; explicit owner action required")
    try:
        _,fp=reviewed_copy(current_plan(table,day),day)
        report["reviewed_draft_fingerprint"]=fp
    except (KeyError,TypeError,ValueError):
        report["reviewed_draft_fingerprint"]=None
    table.put_item(Item={"pk":status_key(day),"data":json.dumps(report),"expires":int(now.timestamp())+TTL})
    return report

def record_delivery(table,key,record,expiry,expected):
    table.put_item(Item={"pk":key,"data":json.dumps(record),"status":record["status"],"expires":expiry},
        ConditionExpression="#s = :s",ExpressionAttributeNames={"#s":"status"},ExpressionAttributeValues={":s":expected})

def inspect(api,group,copy):
    result=api("get-post/"+group)
    if result.get("postGroupId")!=group or result.get("platforms")!=[LINKEDIN] or result.get("media")!=[]:
        return {"status":"UNCERTAIN","reason":"provider target or media mismatch"}
    posts=result.get("posts")
    if not isinstance(posts,list) or len(posts)!=1:
        return {"status":"UNCERTAIN","reason":"provider record count mismatch"}
    p=posts[0]
    if p.get("platform")!="linkedin" or p.get("platformId")!="143744064" or p.get("content")!=copy:
        return {"status":"UNCERTAIN","reason":"provider payload mismatch"}
    if result.get("status")=="published" and p.get("status")=="published" and isinstance(p.get("postedId"),str) and re.fullmatch(r"urn:li:(?:share|ugcPost):[0-9]+",p["postedId"]):
        return {"status":"PUBLISHED","provider_post_id":p["postedId"]}
    if result.get("status")=="failed" or p.get("status")=="failed":
        return {"status":"FAILED","reason":"provider reported failure; no automatic retry"}
    return {"status":"SUBMITTED","reason":"provider delivery not yet confirmed"}

def publish(table,day,now,api,legacy_disabled,approval_hash):
    if not legacy_disabled:
        return {"status":"BLOCKED","reason":"legacy publisher must be reconciled before public submission"}
    copy,fingerprint=reviewed_copy(current_plan(table,day),day)
    if approval_hash!=fingerprint:
        return {"status":"BLOCKED","reason":"approval fingerprint mismatch"}
    ready=readiness(api)["LinkedIn"]
    if not ready["ready"]:
        return {"status":"BLOCKED","reason":"company-page connection or quota not confirmed"}
    # Publish Now does not need a slot, but require legacy queue to be empty for cutover.
    ctx=api("account-context")["context"]
    if ctx.get("quotas",{}).get("scheduledPosts",{}).get("used")!=0:
        return {"status":"BLOCKED","reason":"existing scheduled posts must be reconciled before cutover"}
    key=delivery_key(day);expiry=int(now.timestamp())+TTL
    base={"day":day,"channel":"LinkedIn","target":LINKEDIN,"draft_fingerprint":fingerprint,"approved_at":now.isoformat(),"copy_sha256":digest(copy)}
    tag="ll-li-"+day
    link="https://calendly.com/launchlayer-techh/30min?utm_source=linkedin&utm_medium=organic_social&utm_campaign=delivery_review&utm_content="+tag
    if copy.count(link)==1:base["campaign"]=tag
    try:
        table.put_item(Item={"pk":key,"data":json.dumps(dict(base,status="RESERVED")),"status":"RESERVED","expires":expiry},ConditionExpression="attribute_not_exists(pk)")
    except ClientError as exc:
        if exc.response["Error"]["Code"]=="ConditionalCheckFailedException":
            return {"status":"ALREADY_RESERVED","reason":"reconcile existing submission; no resend"}
        raise
    # Only this explicit owner operation can send. A timed-out submission is never retried.
    result=dict(base,status="UNCERTAIN",reason="submission not confirmed; reconcile manually")
    try:
        created=api("create-post",{"content":copy,"platforms":[LINKEDIN],"publishNow":True},digest({"day":day,"target":LINKEDIN,"fingerprint":fingerprint}))
        group=created["postGroupId"]
        if not isinstance(group,str) or not GROUP.fullmatch(group):
            raise ValueError("missing provider group")
        result=dict(base,status="SUBMITTED",group=group)
        # Save provider group before verification.
        record_delivery(table,key,result,expiry,"RESERVED")
    except Exception:
        # On storage or request uncertainty keep reservation; never re-submit.
        try:
            record_delivery(table,key,dict(base,status="UNCERTAIN",reason="submission not confirmed; reconcile manually"),expiry,"RESERVED")
        except Exception:
            pass
        return {"status":"UNCERTAIN","reason":"verify provider inventory; no resend"}
    return reconcile(table,day,now,api)

def reconcile(table,day,now,api):
    key=delivery_key(day)
    row=table.get_item(Key={"pk":key},ConsistentRead=True).get("Item",{})
    result=json.loads(row.get("data","{}"))
    if result.get("status")!="SUBMITTED":
        return {"status":result.get("status","NOT_SUBMITTED")}
    copy,fp=reviewed_copy(current_plan(table,day),day)
    if fp!=result.get("draft_fingerprint") or digest(copy)!=result.get("copy_sha256") or not GROUP.fullmatch(result.get("group","")):
        return {"status":"UNCERTAIN","reason":"stored submission mismatch"}
    try:
        observed=inspect(api,result["group"],copy)
    except Exception:
        return {"status":"SUBMITTED","reason":"delivery verification unavailable; no resend"}
    result.update(observed,checked_at=now.isoformat())
    if observed["status"]=="PUBLISHED":
        # Earliest possible actual publication is the approved submission time;
        # verification time can lag a real booking. Do not claim exact publish time.
        result["published_observed_at"]=now.isoformat()
    if observed["status"]!="SUBMITTED":
        try:
            record_delivery(table,key,result,int(now.timestamp())+TTL,"SUBMITTED")
        except ClientError:
            return {"status":"CONCURRENT_RECONCILIATION"}
    return result

def handler(event,context):
    import boto3
    now=datetime.now(IST)
    if not isinstance(event,dict) or event.get("day")!=now.date().isoformat():
        return {"status":"REJECTED"}
    action=event.get("action")
    if action not in ("hawkeye_preflight","hawkeye_publish_linkedin","hawkeye_reconcile") or set(event)!=({"action","day","draft_fingerprint"} if action=="hawkeye_publish_linkedin" else {"action","day"}):
        return {"status":"REJECTED"}
    table=boto3.resource("dynamodb").Table(os.environ["WORKFLOW_TABLE"])
    # Legacy enabled or uncertain means public publishing is blocked.
    try:
        disabled=boto3.client("events").describe_rule(Name="launchlayer-friday").get("State")=="DISABLED"
    except Exception:
        disabled=False
    try:
        api=provider(boto3.client("ssm"))
        if action=="hawkeye_preflight":
            result=preflight(table,event["day"],now,api,disabled)
        elif action=="hawkeye_reconcile":
            result=reconcile(table,event["day"],now,api)
        else:
            result=publish(table,event["day"],now,api,disabled,event["draft_fingerprint"])
    except Exception as exc:
        result={"status":"BLOCKED","reason":type(exc).__name__}
    # Never log content or credentials.
    print(json.dumps({"status":result.get("status"),"action":action}))
    return result
