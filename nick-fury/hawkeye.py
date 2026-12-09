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
    if path not in ("platform-connections","account-context","create-post",QUEUE_PATH) and not re.fullmatch(r"get-post/[0-9a-f]{24}",path):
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


QUEUE_PATH="list-posts?page=1&limit=100"
QUEUE_STATES={"draft","scheduled","published","failed","partially_published"}
TARGET_STATES=QUEUE_STATES|{"pending","processing"}

def queue_inventory(api,now):
    """Bounded provider snapshot. No captions, URLs, or raw records persisted."""
    raw=api(QUEUE_PATH)
    posts=raw["posts"]; pg=raw["pagination"]
    if (not isinstance(posts,list) or len(posts)>100 or pg.get("page")!=1
        or pg.get("hasNextPage") is not False or type(pg.get("totalItems")) is not int
        or pg["totalItems"]!=len(posts)):
        raise ValueError("incomplete provider inventory")
    groups=set()
    result={ch:{"target":target,"scheduled_7d":0,"next_scheduled":None,
                "drafts":0,"failed":0,"uncertain":0,"published":0} for ch,target in PAGES.items()}
    for post in posts:
        group=post["postGroupId"]; status=post["status"]; targets=post["platforms"]
        if not isinstance(group,str) or not GROUP.fullmatch(group) or group in groups or status not in QUEUE_STATES or not isinstance(targets,list) or not targets:
            raise ValueError("invalid provider group")
        groups.add(group)
        seen=set()
        for target in targets:
            pid=target["platformId"]; state=target["status"]
            if not isinstance(pid,str) or pid in seen or state not in TARGET_STATES:
                raise ValueError("invalid provider target")
            seen.add(pid)
            ch=next((ch for ch,v in PAGES.items() if v==pid),None)
            if ch is None:continue
            if target.get("platform")!=ch.lower():raise ValueError("target platform mismatch")
            row=result[ch]
            if status=="scheduled" and state=="scheduled":
                at=datetime.fromisoformat(post["scheduledTime"].replace("Z","+00:00"))
                if at.utcoffset() is None:raise ValueError("schedule missing timezone")
                if at<=now:
                    row["uncertain"]+=1
                else:
                    if at<=now+timedelta(days=7):row["scheduled_7d"]+=1
                    if row["next_scheduled"] is None or at<datetime.fromisoformat(row["next_scheduled"]):
                        row["next_scheduled"]=at.isoformat()
            elif state=="draft" and status=="draft":row["drafts"]+=1
            elif state=="failed" and status in ("failed","partially_published"):row["failed"]+=1
            elif state=="published" and status in ("published","partially_published"):row["published"]+=1
            else:row["uncertain"]+=1
    return {"state":"OBSERVED","observed_at":now.isoformat(),"channels":result,
            "scope":"Complete bounded Publora snapshot only; not native delivery or approval evidence."}


def current_plan(table,day):
    row=table.get_item(Key={"pk":"nickfury#plan#"+day},ConsistentRead=True).get("Item",{})
    return json.loads(row.get("data","{}"))

def channel_token(plan,day,channel):
    """Only an exact, evidence-bound passing text review can be approved."""
    if plan.get("day")!=day or channel!="LinkedIn":raise ValueError("reviewed LinkedIn text only")
    tasks={t["stage"]:t for t in plan["tasks"]}
    c=tasks["content"];q=tasks["quality"];result=c["result"];e=result["evidence"]
    if c["status"]!="COMPLETE" or result["producer"]!="Spider-Man" or result["assignment_id"]!=day+":content" or e["provider"]!="Gemini" or e["model"]!="gemini-3.1-flash-lite" or digest(e)!=result["evidence_sha256"] or digest(result["drafts"])!=e["draft_fingerprint"]:raise ValueError("content integrity")
    if q["status"]=="COMPLETE":
        r=q["result"];review=r["review"];ref=r["evidence"]
        if r["producer"]!="Iron Man" or r["assignment_id"]!=day+":quality" or digest(ref)!=r["evidence_sha256"]:raise ValueError("review integrity")
    elif q["status"]=="BLOCKED":
        review=q["quality_review"];ref=q["quality_feedback"]
        if ref["assignment_id"]!=day+":quality" or review["outcome"]!="REVISE":raise ValueError("review integrity")
    else:raise ValueError("review not available")
    if q["owner"]!="Iron Man" or review["model"]!="apac.amazon.nova-micro-v1:0" or ref["draft_fingerprint"]!=e["draft_fingerprint"] or ref["review_sha256"]!=digest(review):raise ValueError("review integrity")
    drafts=[d for d in result["drafts"] if d["channel"]==channel]
    reviews=[v for v in review["channels"] if v["channel"]==channel]
    if len(drafts)!=1 or len(reviews)!=1:raise ValueError("channel mismatch")
    d,v=drafts[0],reviews[0]
    if v["outcome"]!="PASS" or v["issues"] or not v["checks"] or not 1<=len(d["copy"])<=3000:raise ValueError("channel not passed")
    text=" ".join(" ".join([d["title"],d["copy"],d["visual_brief"],*d["cards"],*d["narration"]]).split())
    for x in v["checks"]:
        if not x["draft_quote"] or " ".join(x["draft_quote"].split()) not in text or not x["source_quote"] or x["source_url"] not in review["source_urls"]:raise ValueError("citation mismatch")
    rev=plan.get("editorial_revision",{})
    if rev and rev.get("state")!="REVIEWED":raise ValueError("editorial revision pending")
    return digest({"day":day,"channel":channel,"draft":d,"review":v,"batch":e["draft_fingerprint"]}),d["copy"],e["draft_fingerprint"]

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
    try:report["queue"]=queue_inventory(api,now)
    except Exception:report["queue"]={"state":"UNAVAILABLE","observed_at":now.isoformat()}
    report.update(day=day,observed_at=now.isoformat(),legacy_publisher_disabled=legacy_disabled,
                  publication_scope="LinkedIn text only; no rendered media; explicit owner action required")
    try:
        _,_,fp=channel_token(current_plan(table,day),day,"LinkedIn")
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
    plan=current_plan(table,day)
    token,copy,fingerprint=channel_token(plan,day,"LinkedIn")
    approval=plan.get("channel_approvals",{}).get("LinkedIn",{})
    if approval_hash!=token or approval.get("fingerprint")!=token or approval.get("batch")!=fingerprint or approval.get("approved_by")!="admin@launchlayer.in":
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
    plan=current_plan(table,day)
    try:_,copy,fp=channel_token(plan,day,"LinkedIn")
    except (KeyError,TypeError,ValueError):
        # Reconcile an already-submitted legacy delivery without ever resending.
        copy,fp=reviewed_copy(plan,day)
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
