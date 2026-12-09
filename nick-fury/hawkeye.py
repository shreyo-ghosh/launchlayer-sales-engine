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
PEPPER_CHANNELS=("LinkedIn","Instagram","YouTube")
HOOK_RUBRIC=("specificity","curiosity","visible_proof","truthfulness","audience_fit")
APPROVED_ASSETS_KEY="nickfury#delivery#approved-assets-v1"
USED_ASSETS_KEY="nickfury#delivery#used-assets-v1"
BUDGET_CHECK_KEY="nickfury#delivery#budget-v1"
RESERVE_PREFIX="nickfury#delivery#reserve#"
BASE="https://api.publora.com/api/v1/"
GROUP=re.compile(r"[0-9a-f]{24}")

def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()

def valid_fp(value):
    return isinstance(value,str) and len(value)==64 and all(c in "0123456789abcdef" for c in value)

def validate_approved_assets(assets):
    if not isinstance(assets,list) or len(assets)>200:
        raise ValueError("invalid assets list")
    normalized=[];seen=set()
    for asset in assets:
        if not isinstance(asset,dict):raise ValueError("asset must be dict")
        fp=asset.get("fingerprint")
        ch=asset.get("channel")
        kind=asset.get("kind")
        if not valid_fp(fp) or fp in seen or ch not in PEPPER_CHANNELS or kind not in ("text","video"):
            raise ValueError("invalid asset fingerprint, channel or kind")
        if kind=="text" and ch!="LinkedIn":
            raise ValueError("text asset only allowed on LinkedIn")
        if asset.get("rights_clear") is not True or asset.get("technical_review")!=fp or asset.get("owner_approval")!=fp:
            raise ValueError("asset missing required review or rights bindings")
        item={"fingerprint":fp,"channel":ch,"kind":kind,"rights_clear":True,"technical_review":fp,"owner_approval":fp}
        if isinstance(asset.get("approved_at"),str) and asset["approved_at"].strip():
            item["approved_at"]=asset["approved_at"].strip()[:40]
        if kind=="video":
            ts=asset.get("thor_score");opening=asset.get("thor_opening_review")
            if asset.get("thor_final_review")!=fp or type(ts) is not int or not 95<=ts<=100:
                raise ValueError("video asset requires THOR final score >=95")
            if (not isinstance(opening,dict) or opening.get("fingerprint")!=fp
                or opening.get("reviewer")!="THOR" or opening.get("stage")!="FINAL_MEDIA"
                or opening.get("critical_defects") is not False):
                raise ValueError("video asset requires THOR final-media opening review")
            scores=opening.get("scores")
            if (not isinstance(scores,dict) or set(scores)!=set(HOOK_RUBRIC)
                or any(type(scores[k]) is not int or not 0<=scores[k]<=4 for k in HOOK_RUBRIC)
                or sum(scores.values())<18):
                raise ValueError("video asset requires THOR opening rubric >=18/20")
            item["thor_final_review"]=fp
            item["thor_score"]=ts
            item["thor_opening_review"]={"fingerprint":fp,"reviewer":"THOR","stage":"FINAL_MEDIA","critical_defects":False,"scores":{k:scores[k] for k in HOOK_RUBRIC}}
        seen.add(fp)
        normalized.append(item)
    return normalized

def observed_linkedin_used(table,now):
    used=set()
    for offset in range(31):
        d=(now.astimezone(IST).date()-timedelta(days=offset)).isoformat()
        try:
            row=table.get_item(Key={"pk":delivery_key(d)},ConsistentRead=True).get("Item",{})
            rec=json.loads(row.get("data","{}"))
            if (isinstance(rec,dict) and rec.get("channel")=="LinkedIn" and rec.get("target")==LINKEDIN
                and rec.get("status") in ("RESERVED","SUBMITTED","PUBLISHED","UNCERTAIN")):
                for field in ("draft_fingerprint","approved_asset_fingerprint"):
                    if valid_fp(rec.get(field)):
                        used.add(rec[field])
        except Exception:
            continue
    return used

def load_used_assets(table,now):
    used={ch:set() for ch in PEPPER_CHANNELS};rev=0
    try:
        row=table.get_item(Key={"pk":USED_ASSETS_KEY},ConsistentRead=True).get("Item",{})
        if row.get("data"):
            udata=json.loads(row["data"])
            if udata.get("schema")==1 and udata.get("kind")=="used_assets" and isinstance(udata.get("channels"),dict):
                rev=int(row.get("rev",0))
                for ch in PEPPER_CHANNELS:
                    vals=udata["channels"].get(ch,[])
                    if isinstance(vals,list):
                        used[ch].update(v for v in vals if valid_fp(v))
    except Exception:
        pass
    try:
        arow=table.get_item(Key={"pk":APPROVED_ASSETS_KEY},ConsistentRead=True).get("Item",{})
        if arow.get("data"):
            adata=json.loads(arow["data"])
            if adata.get("schema")==1 and isinstance(adata.get("used_fingerprints"),dict):
                for ch in PEPPER_CHANNELS:
                    vals=adata["used_fingerprints"].get(ch,[])
                    if isinstance(vals,list):
                        used[ch].update(v for v in vals if valid_fp(v))
    except Exception:
        pass
    used["LinkedIn"].update(observed_linkedin_used(table,now))
    return {ch:sorted(used[ch]) for ch in PEPPER_CHANNELS},rev

def cas_args(row,rev):
    if not row:
        return {"ConditionExpression":"attribute_not_exists(pk)"}
    if rev:
        return {"ConditionExpression":"rev = :r","ExpressionAttributeValues":{":r":rev}}
    return {"ConditionExpression":"attribute_not_exists(rev)"}

def save_used_fingerprint(table,channel,fp,now):
    if channel not in PEPPER_CHANNELS or not valid_fp(fp):
        raise ValueError("invalid used fingerprint")
    used,rev=load_used_assets(table,now)
    urow=table.get_item(Key={"pk":USED_ASSETS_KEY},ConsistentRead=True).get("Item",{})
    if fp not in used[channel]:
        used[channel]=sorted(set(used[channel])|{fp})
    expiry=int(now.timestamp())+TTL
    args={"Item":{"pk":USED_ASSETS_KEY,"rev":rev+1,"expires":expiry,"data":json.dumps({"schema":1,"kind":"used_assets","channels":used,"updated_at":now.isoformat()},ensure_ascii=False)},**cas_args(urow,rev)}
    table.put_item(**args)
    try:
        arow=table.get_item(Key={"pk":APPROVED_ASSETS_KEY},ConsistentRead=True).get("Item",{})
        if arow.get("data"):
            adata=json.loads(arow["data"])
            if adata.get("schema")==1 and isinstance(adata.get("assets"),list):
                adata["used_fingerprints"]=used
                arev=int(arow.get("rev",0))
                aargs={"Item":{"pk":APPROVED_ASSETS_KEY,"rev":arev+1,"expires":expiry,"data":json.dumps(adata,ensure_ascii=False)},**cas_args(arow,arev)}
                table.put_item(**aargs)
    except ClientError as exc:
        if exc.response["Error"]["Code"]!="ConditionalCheckFailedException":raise

def sync_approved_assets(table,day,now,assets,assets_sha256):
    if digest(assets)!=assets_sha256:
        raise ValueError("assets digest mismatch")
    normalized=validate_approved_assets(assets)
    if len(json.dumps(normalized,ensure_ascii=False).encode())>160000:
        raise ValueError("approved assets capacity exceeded")
    used,urev=load_used_assets(table,now)
    urow=table.get_item(Key={"pk":USED_ASSETS_KEY},ConsistentRead=True).get("Item",{})
    expiry=int(now.timestamp())+TTL
    uargs={"Item":{"pk":USED_ASSETS_KEY,"rev":urev+1,"expires":expiry,"data":json.dumps({"schema":1,"kind":"used_assets","channels":used,"updated_at":now.isoformat()},ensure_ascii=False)},**cas_args(urow,urev)}
    table.put_item(**uargs)
    arow=table.get_item(Key={"pk":APPROVED_ASSETS_KEY},ConsistentRead=True).get("Item",{})
    arev=int(arow.get("rev",0)) if arow else 0
    norm_sha=digest(normalized)
    payload={"schema":1,"kind":"approved_assets","assets":normalized,"used_fingerprints":used,"synced_at":now.isoformat(),"assets_sha256":norm_sha}
    aargs={"Item":{"pk":APPROVED_ASSETS_KEY,"rev":arev+1,"expires":expiry,"data":json.dumps(payload,ensure_ascii=False)},**cas_args(arow,arev)}
    table.put_item(**aargs)
    return {"status":"SYNCED","day":day,"count":len(normalized),"by_channel":{ch:sum(1 for a in normalized if a["channel"]==ch) for ch in PEPPER_CHANNELS},"assets_sha256":norm_sha,"publication_authorized":False}

def record_budget(table,day,now,budget_ok,source,spend_note,observed_at):
    if type(budget_ok) is not bool or not isinstance(source,str) or not 2<=len(source.strip())<=120 or not isinstance(spend_note,str) or not 2<=len(spend_note.strip())<=240 or not isinstance(observed_at,str):
        raise ValueError("invalid budget check fields")
    at=datetime.fromisoformat(observed_at)
    if at.utcoffset() is None or not timedelta(0)<=now-at<=timedelta(hours=24):
        raise ValueError("stale or missing timezone budget timestamp")
    brow=table.get_item(Key={"pk":BUDGET_CHECK_KEY},ConsistentRead=True).get("Item",{})
    brev=int(brow.get("rev",0)) if brow else 0
    expiry=int(now.timestamp())+TTL
    payload={"schema":1,"kind":"budget_check","budget_ok":budget_ok,"source":source.strip(),"spend_note":spend_note.strip(),"observed_at":at.astimezone(IST).isoformat(),"recorded_at":now.isoformat()}
    bargs={"Item":{"pk":BUDGET_CHECK_KEY,"rev":brev+1,"expires":expiry,"data":json.dumps(payload,ensure_ascii=False)},**cas_args(brow,brev)}
    table.put_item(**bargs)
    return {"status":"RECORDED","day":day,"budget_ok":budget_ok,"observed_at":payload["observed_at"],"publication_authorized":False}

def reserve_asset(table,day,now,channel,fp):
    if channel not in PEPPER_CHANNELS or not valid_fp(fp):
        raise ValueError("invalid reservation channel or fingerprint")
    arow=table.get_item(Key={"pk":APPROVED_ASSETS_KEY},ConsistentRead=True).get("Item",{})
    adata=json.loads(arow.get("data","{}"))
    try:
        assets=validate_approved_assets(adata.get("assets")) if adata.get("schema")==1 else []
    except ValueError:
        assets=[]
    asset=next((a for a in assets if a["channel"]==channel and a["fingerprint"]==fp),None)
    if not asset:
        return {"status":"BLOCKED","reason":"approved asset missing or invalid","publication_authorized":False}
    used,_=load_used_assets(table,now)
    if fp in used[channel]:
        return {"status":"ALREADY_USED","reason":"asset fingerprint already used or reserved","publication_authorized":False}
    budget_ok=False
    try:
        brow=table.get_item(Key={"pk":BUDGET_CHECK_KEY},ConsistentRead=True).get("Item",{})
        bdata=json.loads(brow.get("data","{}"))
        bobs=datetime.fromisoformat(bdata["observed_at"])
        budget_ok=(bdata.get("schema")==1 and bdata.get("kind")=="budget_check" and bdata.get("budget_ok") is True and bobs.utcoffset() is not None and timedelta(0)<=now-bobs<=timedelta(hours=24))
    except (KeyError,TypeError,ValueError):
        budget_ok=False
    if not budget_ok:
        return {"status":"BLOCKED","reason":"verified fresh budget check required","publication_authorized":False}
    srow=table.get_item(Key={"pk":status_key(day)},ConsistentRead=True).get("Item",{})
    report=json.loads(srow.get("data","{}")) if srow.get("data") else {}
    try:
        obs=datetime.fromisoformat(report["observed_at"])
        qobs=datetime.fromisoformat(report["queue"]["observed_at"])
        ch_state=report["channels"][channel]
        q_state=report["queue"]["channels"][channel]
        next_sched=q_state.get("next_scheduled")
        unbuffered=True
        if next_sched is not None:
            due=datetime.fromisoformat(next_sched)
            if due.utcoffset() is None or due<now or due<=now+timedelta(days=7):
                unbuffered=False
        ready=(report.get("day")==day and report.get("status")=="CHECKED"
               and obs.utcoffset() is not None and timedelta(0)<=now-obs<=timedelta(hours=6)
               and report["queue"].get("state")=="OBSERVED"
               and qobs.utcoffset() is not None and timedelta(0)<=now-qobs<=timedelta(hours=6)
               and ch_state.get("target")==PAGES[channel] and ch_state.get("connected") is True
               and ch_state.get("connection_status")=="active" and ch_state.get("token_status") in ("valid","expiring_soon")
               and type(ch_state.get("remaining_monthly")) is int and ch_state["remaining_monthly"]>0
               and q_state.get("target")==PAGES[channel] and q_state.get("uncertain")==0 and unbuffered)
    except (KeyError,TypeError,ValueError):
        ready=False
    if not ready:
        return {"status":"BLOCKED","reason":"provider readiness or queue inventory check failed","publication_authorized":False}
    reserve_key=RESERVE_PREFIX+day+"#"+channel.lower()
    expiry=int(now.timestamp())+TTL
    record={"schema":1,"kind":"slot_reservation","day":day,"channel":channel,"target":PAGES[channel],"fingerprint":fp,"asset_kind":asset["kind"],"reserved_at":now.isoformat(),"status":"RESERVED_PENDING_OWNER_PUBLISH","publication_authorized":False,"send_authorized":False}
    try:
        table.put_item(Item={"pk":reserve_key,"status":"RESERVED_PENDING_OWNER_PUBLISH","expires":expiry,"data":json.dumps(record,ensure_ascii=False)},ConditionExpression="attribute_not_exists(pk)")
    except ClientError as exc:
        if exc.response["Error"]["Code"]=="ConditionalCheckFailedException":
            return {"status":"ALREADY_RESERVED","reason":"channel slot already reserved for day","publication_authorized":False}
        raise
    save_used_fingerprint(table,channel,fp,now)
    return {"status":"RESERVED","day":day,"channel":channel,"fingerprint":fp,"kind":asset["kind"],"reservation_key":reserve_key,"publication_authorized":False,"send_authorized":False}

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
    try:
        save_used_fingerprint(table,"LinkedIn",fingerprint,now)
    except Exception:
        pass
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
    table=boto3.resource("dynamodb").Table(os.environ["WORKFLOW_TABLE"])
    if action=="hawkeye_sync_approved_assets":
        if set(event)!={"action","day","assets","assets_sha256"}:
            return {"status":"REJECTED"}
        try:
            result=sync_approved_assets(table,event["day"],now,event["assets"],event["assets_sha256"])
        except Exception as exc:
            result={"status":"BLOCKED","reason":type(exc).__name__,"publication_authorized":False}
        print(json.dumps({"status":result.get("status"),"action":action}))
        return result
    if action=="hawkeye_record_budget":
        if set(event)!={"action","day","budget_ok","source","spend_note","observed_at"}:
            return {"status":"REJECTED"}
        try:
            result=record_budget(table,event["day"],now,event["budget_ok"],event["source"],event["spend_note"],event["observed_at"])
        except Exception as exc:
            result={"status":"BLOCKED","reason":type(exc).__name__,"publication_authorized":False}
        print(json.dumps({"status":result.get("status"),"action":action}))
        return result
    if action=="hawkeye_reserve_asset":
        if set(event)!={"action","day","channel","fingerprint"}:
            return {"status":"REJECTED"}
        try:
            result=reserve_asset(table,event["day"],now,event["channel"],event["fingerprint"])
        except Exception as exc:
            result={"status":"BLOCKED","reason":type(exc).__name__,"publication_authorized":False}
        print(json.dumps({"status":result.get("status"),"action":action}))
        return result
    if action not in ("hawkeye_preflight","hawkeye_publish_linkedin","hawkeye_reconcile") or set(event)!=({"action","day","draft_fingerprint"} if action=="hawkeye_publish_linkedin" else {"action","day"}):
        return {"status":"REJECTED"}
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
