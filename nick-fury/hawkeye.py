"""Hawkeye: exact company-page delivery with private readiness and explicit owner action."""
import hashlib
import io
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime,timedelta,timezone
from botocore.exceptions import ClientError

IST_ZONE_NAME="Asia/Kolkata"
try:
    from zoneinfo import ZoneInfo as _ZoneInfo
    IST=_ZoneInfo(IST_ZONE_NAME)
except Exception:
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
SCHEDULE_INDEX_KEY="nickfury#autonomy#schedule-index-v1"
SCHEDULE_ITEM_PREFIX="nickfury#autonomy#schedule-v1#"
MEDIA_CLAIM_PREFIX="nickfury#autonomy#published-media-v1#"
ALERT_PREFIX="nickfury#autonomy#alerts-v1#"
DEFAULT_RECOVERY_WINDOW_MINUTES=360
DEFAULT_MAX_RETRY_ATTEMPTS=3
RETRY_BASE_BACKOFF_SECONDS=300
RETRY_MAX_BACKOFF_SECONDS=3600
SCHEDULE_HORIZON_DAYS=30
CONTENT_TYPES={"YouTube":("long_form","short"),"Instagram":("reel",)}
MAX_VIDEO_BYTES={"long_form":512_000_000,"short":100_000_000,"reel":100_000_000}
MAX_COVER_BYTES=2_000_000
SLUG_RE=re.compile(r"[A-Za-z0-9._-]{1,80}")
BASE="https://api.publora.com/api/v1/"
GROUP=re.compile(r"[0-9a-f]{24}")

def parse_ist_schedule(publish_at,tz_name=IST_ZONE_NAME):
    """Parse an explicit-offset ISO timestamp and return canonical (utc_dt, ist_dt)."""
    if tz_name!=IST_ZONE_NAME:
        raise ValueError("timezone must be Asia/Kolkata")
    if not isinstance(publish_at,str) or not publish_at.strip():
        raise ValueError("invalid publication timestamp")
    raw=publish_at.strip()
    if raw.endswith("Z"):
        raw=raw[:-1]+"+00:00"
    try:
        at=datetime.fromisoformat(raw)
    except (ValueError,TypeError):
        raise ValueError("invalid publication timestamp")
    if at.utcoffset() is None:
        raise ValueError("explicit timezone offset required")
    return at.astimezone(timezone.utc),at.astimezone(IST)

def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()

def valid_fp(value):
    return isinstance(value,str) and len(value)==64 and all(c in "0123456789abcdef" for c in value)


def _validate_experiment(asset,e):
    if (not isinstance(e,dict) or set(e)!={"brief_sha256","topic","variable","baseline_video_id"} or not valid_fp(e["brief_sha256"])
        or not isinstance(e["topic"],str) or not re.fullmatch(r"[A-Za-z0-9 /_-]{1,60}",e["topic"])
        or e["variable"] not in ("Opening hook","Pacing","Format","CTA")
        or (e["baseline_video_id"] is not None and not re.fullmatch(r"[A-Za-z0-9_-]{1,100}",str(e["baseline_video_id"])))):
        raise ValueError("invalid fingerprint-bound experiment")
    review=asset.get("thor_experiment_review")
    if (not isinstance(review,dict) or set(review)!={"fingerprint","experiment_sha256","reviewer","stage","conforms","evidence"}
        or review["fingerprint"]!=asset["fingerprint"] or review["experiment_sha256"]!=digest(e)
        or review["reviewer"]!="THOR" or review["stage"]!="FINAL_MEDIA" or review["conforms"] is not True
        or not isinstance(review["evidence"],str) or not 12<=len(review["evidence"].strip())<=500):
        raise ValueError("independent final-media experiment review required")


def normalize_native_payload(asset):
    """Keep only bounded, content-addressed metadata. No inline bytes or arbitrary URLs."""
    n=asset.get("native_payload")
    if n is None:
        return None
    channel=asset.get("channel")
    if channel not in ("Instagram","YouTube") or asset.get("kind")!="video":
        raise ValueError("native payload requires a video channel")
    if not isinstance(n,dict) or n.get("schema") not in (1,2,3):
        raise ValueError("invalid native payload schema")
    schema=n["schema"]
    if schema in (1,2):
        fields={"schema","publish_at","video","cover","title","copy","tags","synthetic_disclosure"}
        if set(n)!=(fields if schema==1 else fields|{"experiment"}):
            raise ValueError("invalid native payload schema")
        if schema==2:
            _validate_experiment(asset,n["experiment"])
        try:
            at=datetime.fromisoformat(n["publish_at"])
        except (ValueError,TypeError):
            raise ValueError("invalid native publication time")
        if at.utcoffset() is None or at.second or at.microsecond or at.minute not in (0,30):
            raise ValueError("native slot must align to half-hour scheduler")
        local=at.astimezone(IST)
        if not 7<=local.hour<=19 or (local.hour==19 and local.minute>30):
            raise ValueError("native slot outside existing scheduler")
        video_cap=12_000_000
        title_cap,copy_cap,tag_count_cap,tag_len_cap,disc_cap=95,1900,20,450,150
    else:
        required={"schema","content_type","timezone","publish_at","video","cover","title","copy","tags","synthetic_disclosure"}
        optional={"asset_id","package_id","recovery_window_minutes","experiment"}
        if not required<=set(n) or not set(n)<=required|optional:
            raise ValueError("invalid native payload schema")
        ctype=n["content_type"]
        if ctype not in CONTENT_TYPES[channel]:
            raise ValueError("content_type incompatible with channel")
        utc_at,ist_at=parse_ist_schedule(n["publish_at"],n["timezone"])
        if utc_at.second or utc_at.microsecond:
            raise ValueError("native slot must align to whole minute")
        if "asset_id" in n and (not isinstance(n["asset_id"],str) or not SLUG_RE.fullmatch(n["asset_id"])):
            raise ValueError("invalid asset_id")
        if "package_id" in n and (not isinstance(n["package_id"],str) or not SLUG_RE.fullmatch(n["package_id"])):
            raise ValueError("invalid package_id")
        if "recovery_window_minutes" in n:
            rw=n["recovery_window_minutes"]
            if type(rw) is not int or not 30<=rw<=1440:
                raise ValueError("invalid recovery_window_minutes")
        if "experiment" in n:
            _validate_experiment(asset,n["experiment"])
        video_cap=MAX_VIDEO_BYTES[ctype]
        title_cap=100
        copy_cap=5000 if channel=="YouTube" else 2200
        tag_count_cap,tag_len_cap,disc_cap=30,500,200
    for name,maxbytes in (("video",video_cap),("cover",MAX_COVER_BYTES)):
        ref=n[name]
        if not isinstance(ref,dict) or set(ref)!={"sha256","bytes","version_id"}:
            raise ValueError("invalid media reference")
        sha=ref["sha256"]; version=ref["version_id"]
        if not isinstance(sha,str) or len(sha)!=64 or any(c not in "0123456789abcdef" for c in sha):
            raise ValueError("invalid media hash")
        if type(ref["bytes"]) is not int or not 1<=ref["bytes"]<=maxbytes:
            raise ValueError("media size exceeds native cap")
        if not isinstance(version,str) or not 1<=len(version)<=1024 or version=="null":
            raise ValueError("versioned private object required")
    if not isinstance(n["title"],str) or not 1<=len(n["title"].strip())<=title_cap or len(n["title"])>title_cap or not isinstance(n["copy"],str) or not 1<=len(n["copy"].strip())<=copy_cap or len(n["copy"])>copy_cap:
        raise ValueError("invalid native metadata")
    if not isinstance(n["tags"],list) or len(n["tags"])>tag_count_cap or any(not isinstance(t,str) or not 1<=len(t.strip())<=50 or len(t)>50 for t in n["tags"]) or len(",".join(n["tags"]))>tag_len_cap:
        raise ValueError("invalid native tags")
    if not isinstance(n["synthetic_disclosure"],str) or not 10<=len(n["synthetic_disclosure"].strip())<=disc_cap or len(n["synthetic_disclosure"])>disc_cap:
        raise ValueError("synthetic disclosure required")
    if digest({"channel":channel,"kind":"video","native_payload":n})!=asset["fingerprint"]:
        raise ValueError("native metadata not bound to approval fingerprint")
    if asset.get("pepper_review")!=asset["fingerprint"]:
        raise ValueError("Pepper review required")
    return n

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
        native=normalize_native_payload(asset)
        if native is not None:
            item.update(native_payload=native,pepper_review=fp,synthetic_media=True,synthetic_disclosure=native['synthetic_disclosure'])
            if native.get("experiment") is not None:item["thor_experiment_review"]=asset["thor_experiment_review"]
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
    today=now.astimezone(IST).date()
    if not isinstance(event,dict):
        return {"status":"REJECTED"}
    action=event.get("action")
    # Static EventBridge scheduler rules may omit "day"; resolve current IST date.
    if action=="hawkeye_run_scheduler" and set(event) in ({"action"},{"action","day"}):
        day=event.get("day",today.isoformat())
        if day!=today.isoformat():
            return {"status":"REJECTED"}
    else:
        # Manager dispatches reconcile for yesterday's still-SUBMITTED delivery; everything else is today only.
        days={today.isoformat(),(today-timedelta(days=1)).isoformat()} if action=="hawkeye_reconcile" else {today.isoformat()}
        if event.get("day") not in days:
            return {"status":"REJECTED"}
        day=event["day"]
    if action=="hawkeye_community_auth_status":
        if set(event)!={"action","day"}:
            return {"status":"REJECTED","publication_authorized":False}
        return community_auth_status(boto3.client("ssm"))
    table=boto3.resource("dynamodb").Table(os.environ["WORKFLOW_TABLE"])
    if action=="hawkeye_schedule_status" and set(event)=={"action","day"}:
        try:
            return schedule_status(table,now)
        except Exception as exc:
            return {"status":"UNAVAILABLE","reason":type(exc).__name__,"publication_authorized":False}
    if action=="hawkeye_schedule_package" and set(event)=={"action","day","assets","assets_sha256"}:
        try:
            return schedule_approved_assets(table,day,now,event["assets"],event["assets_sha256"],s3=boto3.client("s3",region_name="ap-south-1"))
        except Exception as exc:
            return {"status":"BLOCKED","reason":type(exc).__name__,"publication_authorized":False}
    if action=="hawkeye_ingest_s3_package" and set(event) in ({"action","day","manifest_key"},{"action","day","manifest_key","manifest_version_id"}):
        try:
            return ingest_s3_content_package(table,day,now,boto3.client("s3",region_name="ap-south-1"),event["manifest_key"],event.get("manifest_version_id"))
        except Exception as exc:
            return {"status":"BLOCKED","reason":type(exc).__name__,"publication_authorized":False}
    if action=="hawkeye_reconcile_native" and set(event)=={"action","day"}:
        try:
            return reconcile_scheduled_queue(table,boto3.client("ssm"),day,now,allow_publish=False)
        except Exception as exc:
            return {"status":"UNAVAILABLE","reason":type(exc).__name__,"publication_authorized":False}
    if action=="hawkeye_run_scheduler":
        try:
            disabled=boto3.client("events").describe_rule(Name="launchlayer-friday").get("State")=="DISABLED"
        except Exception:
            disabled=False
        res=run_scheduled_queue(table,boto3.client("ssm"),day,now,legacy_disabled=disabled,s3=boto3.client("s3",region_name="ap-south-1"))
        print(json.dumps({"status":res.get("status"),"action":action,"published":res.get("published",0),
                          "channels":{ch:v.get("status") for ch,v in res.get("channels",{}).items() if isinstance(v,dict)}}))
        return res
    if action=="hawkeye_native_campaign_status" and set(event)=={"action","day"}:
        try:
            return native_campaign_status(table,now)
        except Exception as exc:
            return {"status":"UNAVAILABLE","reason":type(exc).__name__,"publication_authorized":False}
    if action=="hawkeye_ingest_reviewed_native" and set(event)=={"action","day","assets","assets_sha256"}:
        try:
            return ingest_reviewed_native(table,event["day"],now,event["assets"],event["assets_sha256"],boto3.client("s3"))
        except Exception as exc:
            return {"status":"BLOCKED","reason":type(exc).__name__,"publication_authorized":False}
    if action=="hawkeye_stage_approved_reserve" and set(event)=={"action","day"}:
        try:
            return stage_approved_reserve(table,event["day"],now)
        except Exception as exc:
            return {"status":"BLOCKED","reason":type(exc).__name__,"publication_authorized":False}
    if action=="hawkeye_stage_native_campaign":
        if set(event)!={"action","day","assets","assets_sha256"}:
            return {"status":"REJECTED"}
        try:
            return stage_native_campaign(table,event["day"],now,event["assets"],event["assets_sha256"])
        except Exception as exc:
            return {"status":"BLOCKED","reason":type(exc).__name__,"publication_authorized":False}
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
    if action=="hawkeye_auto_publish" and set(event)=={"action","day"}:
        try:
            disabled=boto3.client("events").describe_rule(Name="launchlayer-friday").get("State")=="DISABLED"
        except Exception:
            disabled=False
        res=auto_publish(table,boto3.client("ssm"),event["day"],now,legacy_disabled=disabled)
        print(json.dumps({"status":res.get("status"),"action":action,"published":res.get("published",0),
                          "channels":{ch:v.get("status") for ch,v in res.get("channels",{}).items()
                                      if isinstance(v,dict)}}))
        try:
            observation=native_campaign_status(table,now)
            record_native_observation(table,now,observation,disabled)
            if observation.get("status")=="OBSERVED":
                print(json.dumps({"action":"native_campaign_observation","counts":observation["counts"],
                                  "budget_fresh":observation["budget_fresh"]}))
        except Exception as exc:
            print(json.dumps({"action":"native_campaign_observation","status":"UNAVAILABLE","reason":type(exc).__name__}))
        return res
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



NATIVE_CAMPAIGN_KEY="nickfury#delivery#native-campaign-v1"
NATIVE_INTAKE_KEY="nickfury#delivery#native-reviewed-intake-v1"
NATIVE_BUCKET="launchlayer-sales-dev-197517025619-ap-south-1"
NATIVE_ACCOUNT="197517025619"
NATIVE_PREFIX="hawkeye-campaign/"

def stage_native_campaign(table,day,now,assets,assets_sha256):
    if digest(assets)!=assets_sha256:
        raise ValueError("campaign digest mismatch")
    rows=validate_approved_assets(assets)
    if not rows or len(rows)>40 or any("native_payload" not in a for a in rows):
        raise ValueError("only fully reviewed native campaign assets")
    slots={(a["channel"],datetime.fromisoformat(a["native_payload"]["publish_at"]).astimezone(IST).date()) for a in rows}
    if len(slots)!=len(rows):
        raise ValueError("one campaign asset per channel per day")
    times=[datetime.fromisoformat(a["native_payload"]["publish_at"]) for a in rows]
    data={"schema":1,"assets":rows,"assets_sha256":digest(rows),"staged_at":now.isoformat()}
    raw=json.dumps(data,ensure_ascii=False)
    if len(raw.encode())>160000:
        raise ValueError("campaign exceeds ledger capacity")
    old=table.get_item(Key={"pk":NATIVE_CAMPAIGN_KEY},ConsistentRead=True).get("Item",{})
    if old:
        prior=json.loads(old["data"])
        if prior.get("assets_sha256")==data["assets_sha256"]:
            return {"status":"STAGED","count":len(rows),"assets_sha256":data["assets_sha256"],"publication_authorized":False}
        if any(datetime.fromisoformat(a["native_payload"]["publish_at"])+timedelta(hours=24)>now for a in prior["assets"]):
            raise ValueError("existing campaign still active; reconcile first")
        raise ValueError("prior campaign requires explicit reconciliation before replacement")
    if min(times)<=now or max(times)>now+timedelta(days=14):
        raise ValueError("campaign slot must be future within 14 days")
    table.put_item(Item={"pk":NATIVE_CAMPAIGN_KEY,"data":raw,"expires":int(max(times).timestamp())+TTL},
                   ConditionExpression="attribute_not_exists(pk)")
    return {"status":"STAGED","count":len(rows),"assets_sha256":data["assets_sha256"],"publication_authorized":False}

def load_reviewed_native_intake(table):
    row=table.get_item(Key={"pk":NATIVE_INTAKE_KEY},ConsistentRead=True).get("Item",{})
    if not row:
        return row,[]
    data=json.loads(row["data"])
    if data.get("schema")!=1 or data.get("kind")!="reviewed_native_intake" or not isinstance(data.get("assets"),list):
        raise ValueError("invalid native intake")
    assets=validate_approved_assets(data["assets"])
    if any("native_payload" not in a for a in assets) or digest(assets)!=data.get("assets_sha256"):
        raise ValueError("native intake integrity failed")
    return row,assets

def ingest_reviewed_native(table,day,now,assets,assets_sha256,s3):
    """Register a bounded, independently reviewed private native pair. Never publish."""
    if digest(assets)!=assets_sha256 or not isinstance(assets,list) or not 1<=len(assets)<=2:
        raise ValueError("invalid native intake batch")
    rows=validate_approved_assets(assets)
    if any("native_payload" not in a for a in rows):
        raise ValueError("native payload required")
    row,existing=load_reviewed_native_intake(table)
    by_fp={a["fingerprint"]:a for a in existing}
    # Reconcile legacy approved records and the immutable active campaign by
    # exact content identity. Never create alternate fingerprints for an
    # already queued or previously reserved native video.
    prior_native=[]
    for key in (APPROVED_ASSETS_KEY,NATIVE_CAMPAIGN_KEY):
        prior=table.get_item(Key={"pk":key},ConsistentRead=True).get("Item",{})
        if prior:
            data=json.loads(prior["data"])
            if data.get("schema")!=1 or not isinstance(data.get("assets"),list):
                raise ValueError("invalid prior native reserve")
            if any(isinstance(a,dict) and "native_payload" in a for a in data["assets"]):
                checked=validate_approved_assets(data["assets"])
                if digest(checked)!=data.get("assets_sha256"):
                    raise ValueError("prior native reserve integrity failed")
                prior_native.extend(a for a in checked if "native_payload" in a)
    additions=[]
    for a in rows:
        fp=a["fingerprint"]
        if fp in by_fp:
            if by_fp[fp]!=a:
                raise ValueError("review record changed")
            continue
        at=datetime.fromisoformat(a["native_payload"]["publish_at"])
        if not now<at<=now+timedelta(days=14):
            raise ValueError("native slot must be future within 14 days")
        # A new title, cover or publish time changes the full fingerprint; do not
        # let it silently requeue identical media on the same platform.
        if any(b["channel"]==a["channel"] and b["native_payload"]["video"]["sha256"]==a["native_payload"]["video"]["sha256"] for b in existing+prior_native+additions):
            raise ValueError("native video already registered for channel")
        receipt=table.get_item(Key={"pk":f"nickfury#autonomy#published-fp-v1#{fp}"},ConsistentRead=True).get("Item",{})
        if receipt and receipt.get("status")!="RELEASED":
            raise ValueError("native publication reconciliation required")
        additions.append(a)
    combined=existing+additions
    slots=[(a["channel"],datetime.fromisoformat(a["native_payload"]["publish_at"]).astimezone(IST).date()) for a in combined]
    prior_slots={(a["channel"],datetime.fromisoformat(a["native_payload"]["publish_at"]).astimezone(IST).date()) for a in prior_native}
    new_slots={(a["channel"],datetime.fromisoformat(a["native_payload"]["publish_at"]).astimezone(IST).date()) for a in additions}
    if len(set(slots))!=len(slots) or new_slots & prior_slots or len(combined)>200:
        raise ValueError("duplicate native slot or intake capacity")
    payload={"schema":1,"kind":"reviewed_native_intake","assets":combined,"assets_sha256":digest(combined)}
    if len(json.dumps(payload,ensure_ascii=False).encode())>160000:
        raise ValueError("native intake capacity")
    # Before accepting a new asset, verify exact private S3 versions and bytes.
    # Reuse the existing publisher's bounded read, without presigning or upload.
    verified=set()
    for a in additions:
        n=a["native_payload"]
        for kind,ext in (("video",".mp4"),("cover",".jpg")):
            media=n[kind]
            key=(ext,media["sha256"],media["version_id"],media["bytes"])
            if key in verified:
                continue
            raw,_=native_object(s3,media,ext)
            if kind=="cover" and not raw.startswith(b"\xff\xd8"):
                raise ValueError("JPEG cover required")
            verified.add(key)
    if additions:
        rev=int(row.get("rev",0))
        table.put_item(Item={"pk":NATIVE_INTAKE_KEY,"rev":rev+1,"data":json.dumps(payload,ensure_ascii=False),"expires":int(now.timestamp())+TTL},**cas_args(row,rev))
    return {"status":"REGISTERED" if additions else "ALREADY_REGISTERED","count":len(additions),"verified_objects":len(verified),"publication_authorized":False}

def stage_approved_reserve(table,day,now):
    """Promote exact reviewed future assets; append without rewriting approvals or slots."""
    result={"publication_authorized":False}
    current=table.get_item(Key={"pk":NATIVE_CAMPAIGN_KEY},ConsistentRead=True).get("Item",{})
    prior=[]
    if current:
        prior_data=json.loads(current["data"])
        prior=validate_approved_assets(prior_data["assets"])
        if (prior_data.get("schema")!=1 or not 1<=len(prior)<=40
                or any("native_payload" not in a for a in prior)
                or digest(prior)!=prior_data.get("assets_sha256")):
            raise ValueError("campaign integrity failed")
    _,intake=load_reviewed_native_intake(table)
    row=table.get_item(Key={"pk":APPROVED_ASSETS_KEY},ConsistentRead=True).get("Item",{})
    native=[]
    if row:
        data=json.loads(row["data"])
        if data.get("schema")!=1 or not isinstance(data.get("assets"),list):
            raise ValueError("invalid reserve")
        if any(isinstance(a,dict) and "native_payload" in a for a in data["assets"]):
            normalized=validate_approved_assets(data["assets"])
            if data.get("kind")!="approved_assets" or data.get("assets_sha256")!=digest(normalized):
                raise ValueError("reserve integrity failed")
            native=[a for a in normalized if "native_payload" in a]
    merged={a["fingerprint"]:a for a in native}
    for a in intake:
        if a["fingerprint"] in merged and merged[a["fingerprint"]]!=a:
            raise ValueError("conflicting native review record")
        merged[a["fingerprint"]]=a
    native=list(merged.values())
    prior_by_fp={a["fingerprint"]:a for a in prior}
    for a in native:
        if a["fingerprint"] in prior_by_fp and prior_by_fp[a["fingerprint"]]!=a:
            raise ValueError("existing campaign review record changed")
    future=[a for a in native if a["fingerprint"] not in prior_by_fp
            and datetime.fromisoformat(a["native_payload"]["publish_at"])>now]
    elapsed=sum(datetime.fromisoformat(a["native_payload"]["publish_at"])<=now for a in native)
    if not future:
        if current:
            observed=native_campaign_status(table,now)
            return {**result,"status":"ALREADY_STAGED","counts":observed["counts"],"assets_sha256":observed["campaign_sha256"]}
        if not native:
            return {**result,"status":"NO_APPROVED_NATIVE_ASSETS"}
        return {**result,"status":"NO_FUTURE_APPROVED_NATIVE_ASSETS","elapsed":elapsed}
    combined=prior+future
    media_ids=[(a["channel"],a["native_payload"]["video"]["sha256"]) for a in combined]
    if len(set(media_ids))!=len(media_ids):
        raise ValueError("duplicate native video in campaign")
    if not native_budget_ok(table,now):
        return {**result,"status":"BLOCKED","reason":"fresh verified budget required"}
    if not current:
        staged=stage_native_campaign(table,day,now,future,digest(future))
        return {**staged,"elapsed":elapsed}

    # Append only: the original exact reviewed entries and their receipts
    # remain unchanged. Never replace, retime, or remove an existing slot.
    # The whole previous ledger value is a compare-and-swap precondition.
    times=[datetime.fromisoformat(a["native_payload"]["publish_at"]) for a in combined]
    slots={(a["channel"],at.astimezone(IST).date()) for a,at in zip(combined,times)}
    if len(combined)>40 or len(slots)!=len(combined):
        raise ValueError("campaign capacity or duplicate channel/day")
    if any(datetime.fromisoformat(a["native_payload"]["publish_at"])>now+timedelta(days=14) for a in future):
        raise ValueError("new campaign slot must be within 14 days")
    for a in future:
        receipt=table.get_item(Key={"pk":f'nickfury#autonomy#published-fp-v1#{a["fingerprint"]}'},ConsistentRead=True).get("Item",{})
        if receipt and receipt.get("status")!="RELEASED":
            raise ValueError("native publication reconciliation required")
    updated=dict(prior_data,assets=combined,assets_sha256=digest(combined))
    raw=json.dumps(updated,ensure_ascii=False)
    if len(raw.encode())>160000:
        raise ValueError("campaign exceeds ledger capacity")
    try:
        table.put_item(Item={"pk":NATIVE_CAMPAIGN_KEY,"data":raw,
                             "expires":max(int(current.get("expires",0)),int(max(times).timestamp())+TTL)},
                       ConditionExpression="#d = :previous",ExpressionAttributeNames={"#d":"data"},
                       ExpressionAttributeValues={":previous":current["data"]})
    except ClientError as exc:
        if exc.response.get("Error",{}).get("Code")!="ConditionalCheckFailedException":
            raise
        return {**result,"status":"BLOCKED","reason":"campaign changed concurrently; re-read on next tick"}
    return {**result,"status":"STAGED","count":len(combined),"appended":len(future),
            "assets_sha256":updated["assets_sha256"],"elapsed":elapsed}


def native_campaign_assets(table,now):
    row=table.get_item(Key={"pk":NATIVE_CAMPAIGN_KEY},ConsistentRead=True).get("Item",{})
    if not row:
        return None
    data=json.loads(row["data"])
    assets=validate_approved_assets(data["assets"])
    if data.get("schema")!=1 or digest(assets)!=data.get("assets_sha256") or not assets:
        raise ValueError("campaign integrity failed")
    days=[datetime.fromisoformat(a["native_payload"]["publish_at"]).astimezone(IST).date() for a in assets]
    if min(days)<=now.astimezone(IST).date()<=max(days):
        return assets
    return None

def native_campaign_status(table,now):
    """Read-only per-fingerprint ledger reconciliation, including elapsed slots.

    A stored provider ID is not fresh provider readback. No calls to publish,
    replace campaigns, release locks or rewrite fingerprints are made here.
    """
    row=table.get_item(Key={"pk":NATIVE_CAMPAIGN_KEY},ConsistentRead=True).get("Item",{})
    if not row:
        return {"status":"NOT_STAGED","budget_fresh":native_budget_ok(table,now),"publication_authorized":False}
    data=json.loads(row["data"])
    assets=validate_approved_assets(data["assets"])
    if data.get("schema")!=1 or digest(assets)!=data.get("assets_sha256") or not 1<=len(assets)<=40:
        raise ValueError("campaign integrity failed")
    slots=[]; counts={}
    for a in assets:
        fp=a["fingerprint"]; channel=a["channel"]
        due=datetime.fromisoformat(a["native_payload"]["publish_at"])
        receipt=table.get_item(Key={"pk":f"nickfury#autonomy#published-fp-v1#{fp}"},
                               ConsistentRead=True).get("Item",{})
        raw_status=receipt.get("status")
        provider_id=receipt.get("provider_post_id")
        if receipt and receipt.get("channel")!=channel:
            state="RECONCILIATION_REQUIRED"
        elif raw_status=="PUBLISHED" and isinstance(provider_id,str) and provider_id:
            state="RECEIPT_RECORDED"
        elif raw_status in ("RESERVED","SUBMITTED","UNCERTAIN","CONTAINER_PENDING","PUBLISHED"):
            state="RECONCILIATION_REQUIRED"
        elif raw_status not in (None,"RELEASED"):
            state="RECONCILIATION_REQUIRED"
        elif now<due:
            state="FUTURE"
        elif native_due(a,now):
            state="DUE_UNCONFIRMED"
        else:
            state="MISSED_OR_UNCONFIRMED"
        counts[state]=counts.get(state,0)+1
        slots.append({"channel":channel,"fingerprint":fp,"publish_at":due.isoformat(),
                      "state":state,"provider_receipt":state=="RECEIPT_RECORDED",
                      "provider_readback_verified":False,
                      **({"provider_post_id":provider_id,"experiment":a["native_payload"].get("experiment")} if state=="RECEIPT_RECORDED" else {})})
    return {"status":"OBSERVED","campaign_sha256":data["assets_sha256"],"slots":slots,"counts":counts,
            "budget_fresh":native_budget_ok(table,now),"publication_authorized":False}


def record_native_observation(table,now,observation,legacy_disabled):
    """Keep one sanitized daily observation using existing delivery-key permissions."""
    day=now.astimezone(IST).date().isoformat()
    data={"schema":1,"day":day,"observed_at":now.isoformat(),
          "campaign_state":observation["status"],"counts":observation.get("counts",{}),
          "budget_fresh":observation.get("budget_fresh") is True,
          "legacy_disabled":legacy_disabled is True,"provider_readback_verified":False}
    # Exact campaign/receipt identity only. This is not provider readback.
    receipts=[]
    for slot in observation.get("slots",[])[:40]:
        if slot.get("state")!="RECEIPT_RECORDED" or slot.get("channel") not in ("YouTube","Instagram") or not valid_fp(slot.get("fingerprint")):continue
        ident=slot.get("provider_post_id")
        if not isinstance(ident,str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}",ident):continue
        receipts.append({"channel":slot["channel"],"provider_post_id":ident,"fingerprint":slot["fingerprint"],"publish_at":slot["publish_at"],"experiment":slot.get("experiment")})
    if receipts:
        data.update(producer="Hawkeye",receipts=receipts,receipts_sha256=digest(receipts))
    table.put_item(Item={"pk":"nickfury#delivery#"+day+"#r14-native-observation",
                         "data":json.dumps(data),"expires":int(now.timestamp())+TTL})
    return data


def native_due(asset,now):
    at=datetime.fromisoformat(asset["native_payload"]["publish_at"])
    return timedelta(0)<=now-at<timedelta(minutes=30)

def native_budget_ok(table,now):
    try:
        r=table.get_item(Key={"pk":BUDGET_CHECK_KEY},ConsistentRead=True).get("Item",{})
        d=json.loads(r["data"]); obs=datetime.fromisoformat(d["observed_at"])
        return d.get("schema")==1 and d.get("kind")=="budget_check" and d.get("budget_ok") is True and timedelta(0)<=now-obs<=timedelta(hours=24)
    except (KeyError,TypeError,ValueError):
        return False

def native_object(s3,ref,extension):
    key=NATIVE_PREFIX+ref["sha256"]+extension
    args={"Bucket":NATIVE_BUCKET,"Key":key,"VersionId":ref["version_id"]}
    obj=s3.get_object(**args,ExpectedBucketOwner=NATIVE_ACCOUNT)
    if obj.get("ContentLength")!=ref["bytes"]:
        raise ValueError("native media size mismatch")
    body=obj["Body"]
    try:
        raw=body.read(ref["bytes"]+1)
    finally:
        body.close()
    if len(raw)!=ref["bytes"] or hashlib.sha256(raw).hexdigest()!=ref["sha256"]:
        raise ValueError("native media hash mismatch")
    return raw,args

def hydrate_native_asset(asset,s3):
    import base64
    n=normalize_native_payload(asset)
    video,video_args=native_object(s3,n["video"],".mp4")
    cover,cover_args=native_object(s3,n["cover"],".jpg")
    if not cover.startswith(b"\xff\xd8"):
        raise ValueError("JPEG cover required")
    out=dict(asset,title=n["title"],copy=n["copy"],tags=n["tags"],synthetic_media=True,
             synthetic_disclosure=n["synthetic_disclosure"])
    if asset["channel"]=="YouTube":
        out["video_bytes_b64"]=base64.b64encode(video).decode("ascii")
    else:
        out["media_url"]=s3.generate_presigned_url("get_object",Params=video_args,ExpiresIn=3600)
        out["cover_url"]=s3.generate_presigned_url("get_object",Params=cover_args,ExpiresIn=3600)
    return out

YT_UPLOAD_URL="https://www.googleapis.com/upload/youtube/v3/videos?uploadType=multipart&part=snippet,status"
YT_VIDEO_LIST="https://www.googleapis.com/youtube/v3/videos"
IG_GRAPH_BASE="https://graph.instagram.com/v25.0/"
IG_FB_BASE="https://graph.facebook.com/v25.0/"
YT_CHANNEL_ID="UCOafZATka7QRig0GFKX9n6w"
IG_ACTOR_ID="17841476097716229"
OPENING_DIMS=("specificity","curiosity","visible_proof","truthfulness","audience_fit")

def _autonomy_log(table,now,*,idempotency_key,channel,action,target_hash,status,detail="",cost_mp=0):
    day=now.astimezone(IST).date().isoformat()
    pk="nickfury#autonomy#log-v1#"+day
    for _ in range(3):
        row=table.get_item(Key={"pk":pk},ConsistentRead=True).get("Item") or {}
        rev=int(row.get("rev",0))
        entries=json.loads(row["data"]) if row.get("data") else []
        if len(entries)>=300:return
        entries.append({"seq":len(entries)+1,"ts":now.astimezone(IST).isoformat(),"idempotency_key":str(idempotency_key)[:64],
                        "lane":"social","channel":channel,"action":action,"target_hash":str(target_hash)[:64],
                        "status":status,"detail":str(detail)[:240],"cost_millipaise":int(max(0,cost_mp))})
        args={"Item":{"pk":pk,"rev":rev+1,"data":json.dumps(entries,ensure_ascii=False),"expires":int(now.timestamp())+90*86400},
              "ConditionExpression":"attribute_not_exists(pk)" if rev==0 else "rev = :rev"}
        if rev:args["ExpressionAttributeValues"]={":rev":rev}
        try:
            table.put_item(**args);return
        except ClientError as exc:
            if exc.response.get("Error",{}).get("Code")=="ConditionalCheckFailedException":continue
            raise

def _autonomy_spend(table,now):
    month=now.astimezone(IST).strftime("%Y-%m")
    pk="nickfury#autonomy#spend-v1#"+month
    try:
        row=table.get_item(Key={"pk":pk},ConsistentRead=True).get("Item") or {}
        rev=int(row.get("rev",0))
        rec=json.loads(row["data"]) if row.get("data") else {"schema":1,"month":month,"lambda_invocations":0,"ddb_reads":0,"ddb_writes":0,"bedrock_calls":0,"bedrock_input_tokens":0,"bedrock_output_tokens":0,"gemini_free_calls":0,"ce_calls":0,"millipaise":0}
        rec["lambda_invocations"]=rec.get("lambda_invocations",0)+1
        rec["ddb_reads"]=rec.get("ddb_reads",0)+3
        rec["ddb_writes"]=rec.get("ddb_writes",0)+2
        rec["millipaise"]=rec.get("millipaise",0)+39
        args={"Item":{"pk":pk,"rev":rev+1,"data":json.dumps(rec,ensure_ascii=False),"expires":int(now.timestamp())+120*86400},
              "ConditionExpression":"attribute_not_exists(pk)" if rev==0 else "rev = :rev"}
        if rev:args["ExpressionAttributeValues"]={":rev":rev}
        table.put_item(**args)
    except Exception:
        pass

def _reserve_channel_quota(table,day,channel,daily_cap,now):
    pk=f"nickfury#autonomy#social-quota#{day}#{channel}"
    row=table.get_item(Key={"pk":pk},ConsistentRead=True).get("Item") or {}
    used=int(row.get("count",0))
    if used>=daily_cap:
        return False
    args={"Item":{"pk":pk,"count":used+1,"expires":int(now.timestamp())+7*86400},
          "ConditionExpression":"attribute_not_exists(pk)" if not row else "count = :c"}
    if row:args["ExpressionAttributeValues"]={":c":used}
    try:
        table.put_item(**args)
        return True
    except ClientError:
        return False

def _official_http(url,headers=None,data=None,method=None):
    req=urllib.request.Request(url,headers=headers or {},data=data,method=method)
    with urllib.request.build_opener(NoRedirect()).open(req,timeout=20) as res:
        raw=res.read(500001)
    if len(raw)>500000:raise ValueError("provider response exceeds cap")
    return json.loads(raw)

def community_auth_status(ssm,http_fn=_official_http):
    """Read-only capability probe via the existing Hawkeye secure role.
    No comment endpoint, queue changes, token echoes, or credential writes.
    """
    from urllib.parse import urlencode
    scope="https://www.googleapis.com/auth/youtube.force-ssl"
    def status(value):
        return {"status":value,"publication_authorized":False,"comment_write_attempted":False}
    try:
        p=ssm.get_parameter(Name="/launchlayer/youtube/oauth",WithDecryption=True)["Parameter"]
        if p.get("Type")!="SecureString":
            return status("SECURESTRING_REQUIRED")
        cfg=json.loads(p["Value"])
        scopes=set(str(cfg.get("scope","")).split())|set(cfg.get("scopes") or [])
        if scope not in scopes:
            return status("COMMENT_SCOPE_NOT_CONFIGURED")
        if any(not isinstance(cfg.get(k),str) or not cfg[k] for k in ("client_id","client_secret","refresh_token")):
            return status("OAUTH_CONFIGURATION_INCOMPLETE")
    except Exception:
        return status("EXISTING_SSM_CREDENTIAL_UNAVAILABLE")
    try:
        token=http_fn("https://oauth2.googleapis.com/token",{"Content-Type":"application/x-www-form-urlencoded"},
            urlencode({k:cfg[k] for k in ("client_id","client_secret","refresh_token")} |
                      {"grant_type":"refresh_token"}).encode())
        if not token.get("access_token") or scope not in str(token.get("scope","")).split():
            return status("COMMENT_SCOPE_NOT_PROVIDER_VERIFIED")
        ch=http_fn("https://www.googleapis.com/youtube/v3/channels?part=id&mine=true",
            {"Authorization":"Bearer "+token["access_token"],"Accept":"application/json"})
        if [x.get("id") for x in ch.get("items",[])]!=[YT_CHANNEL_ID]:
            return status("WRONG_BRAND_CHANNEL")
        return status("VERIFIED_BRAND_AND_SCOPE")
    except Exception:
        return status("PROVIDER_AUTH_CHECK_UNAVAILABLE")


def _asset_eligible(asset,channel):
    fp=asset.get("fingerprint")
    if not isinstance(fp,str) or len(fp)!=64 or any(c not in "0123456789abcdef" for c in fp):
        return False,"invalid_fingerprint"
    if asset.get("channel")!=channel or asset.get("rights_clear") is not True:
        return False,"missing_rights_or_channel"
    if asset.get("technical_review")!=fp or asset.get("owner_approval")!=fp:
        return False,"missing_review_or_approval"
    synth=asset.get("synthetic_media")
    if synth is True:
        disc=asset.get("synthetic_disclosure")
        if not isinstance(disc,str) or len(disc.strip())<10:
            return False,"SYNTHETIC_DISCLOSURE_REQUIRED"
    elif synth is False:
        if asset.get("disclosure_verified") is not True:
            return False,"SYNTHETIC_DISCLOSURE_REQUIRED"
    else:
        return False,"SYNTHETIC_DISCLOSURE_REQUIRED"
    kind=asset.get("kind")
    if kind=="video":
        if asset.get("thor_final_review")!=fp or type(asset.get("thor_score")) is not int or not 95<=asset["thor_score"]<=100:
            return False,"thor_final_review_required"
        opening=asset.get("thor_opening_review")
        if (not isinstance(opening,dict) or opening.get("fingerprint")!=fp or opening.get("reviewer")!="THOR"
            or opening.get("stage")!="FINAL_MEDIA" or opening.get("critical_defects") is not False):
            return False,"thor_opening_review_required"
        scores=opening.get("scores")
        if (not isinstance(scores,dict) or set(scores)!=set(OPENING_DIMS)
            or any(type(scores[k]) is not int or not 0<=scores[k]<=4 for k in OPENING_DIMS)
            or sum(scores.values())<18):
            return False,"thor_opening_score_below_18"
    elif kind!="text" or channel!="LinkedIn":
        return False,"unsupported_asset_kind"
    return True,None

def _with_disclosure(text,asset):
    t=str(text or "").strip()
    if asset.get("synthetic_media") is True:
        disc=asset["synthetic_disclosure"].strip()
        if disc.casefold() not in t.casefold():
            t=f"{t}\n\n{disc}" if t else disc
    return t

def _compose_platform_text(copy,asset,limit,*,suffix=""):
    """Keep mandatory synthetic disclosure (and optional suffix like #Shorts) intact within platform cap."""
    body=str(copy or "").strip()
    extras=[]
    if asset.get("synthetic_media") is True:
        disc=str(asset.get("synthetic_disclosure","")).strip()
        if disc and disc.casefold() not in body.casefold():
            extras.append(disc)
    if suffix and suffix.casefold() not in body.casefold():
        extras.append(suffix)
    tail=("\n\n"+"\n\n".join(extras)) if extras else ""
    if len(tail)>=limit:
        return tail.strip()[:limit]
    max_body=limit-len(tail)
    if len(body)>max_body:
        body=body[:max_body].rstrip()
    return (body+tail) if body else tail.strip()

def _publish_youtube_official(ssm,asset,now,http_fn=_official_http):
    try:
        param=ssm.get_parameter(Name="/launchlayer/youtube/oauth",WithDecryption=True)["Parameter"]
        if param["Type"]!="SecureString":return {"status":"MISSING_CREDENTIALS","reason":"SecureString required"}
        cfg=json.loads(param["Value"])
    except Exception:
        return {"status":"MISSING_CREDENTIALS","reason":"youtube oauth parameter missing"}
    scopes=set(str(cfg.get("scope","")).split())|set(cfg.get("scopes") or [])
    if "https://www.googleapis.com/auth/youtube.upload" not in scopes:
        return {"status":"MISSING_CREDENTIALS","reason":"youtube.upload OAuth scope not configured"}
    if not asset.get("video_bytes_b64"):
        return {"status":"MISSING_MEDIA","reason":"rendered video bytes required for YouTube Data API upload"}
    import base64,urllib.parse
    token_res=http_fn(
        "https://oauth2.googleapis.com/token",
        {"Content-Type":"application/x-www-form-urlencoded"},
        urllib.parse.urlencode({"client_id":cfg["client_id"],"client_secret":cfg["client_secret"],
                                "refresh_token":cfg["refresh_token"],"grant_type":"refresh_token"}).encode(),
    )
    access_token=token_res.get("access_token")
    if not access_token:return {"status":"MISSING_CREDENTIALS","reason":"token exchange failed"}
    ch=http_fn(f"{YT_VIDEO_LIST[:-6]}channels?part=id&mine=true",{"Authorization":"Bearer "+access_token,"Accept":"application/json"})
    if [x.get("id") for x in ch.get("items",[])]!=[YT_CHANNEL_ID]:
        raise PermissionError("wrong YouTube channel")
    meta={
        "snippet":{
            "title":str(asset.get("title","LaunchLayer Engineering Short"))[:95],
            "description":_with_disclosure(asset.get("copy",""),asset)[:4500],
            "categoryId":"28",
            **({"tags":asset["tags"]} if asset.get("native_payload") else {}),
        },
        "status":{
            "privacyStatus":asset.get("privacy_status") if asset.get("privacy_status") in ("public","unlisted","private") else "public",
            "selfDeclaredMadeForKids":False,
            "containsSyntheticMedia":bool(asset.get("synthetic_media") is True),
        },
    }
    boundary="launchlayer-"+asset["fingerprint"][:16]
    video_raw=base64.b64decode(asset["video_bytes_b64"])
    body=(f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n"
          +json.dumps(meta,ensure_ascii=False)
          +f"\r\n--{boundary}\r\nContent-Type: video/mp4\r\n\r\n").encode("utf-8")+video_raw+f"\r\n--{boundary}--\r\n".encode("utf-8")
    res=http_fn(YT_UPLOAD_URL,{"Authorization":"Bearer "+access_token,"Content-Type":f"multipart/related; boundary={boundary}"},body)
    vid=res.get("id")
    if not isinstance(vid,str) or not re.fullmatch(r"[A-Za-z0-9_-]{11}",vid):
        raise ValueError("missing YouTube video id")
    if asset.get("native_payload"):
        try:
            v=http_fn(f"{YT_VIDEO_LIST}?part=snippet,status,processingDetails&id={vid}",{"Authorization":"Bearer "+access_token,"Accept":"application/json"})
            items=v.get("items",[])
            if len(items)==1 and items[0].get("id")==vid and items[0].get("snippet",{}).get("channelId")==YT_CHANNEL_ID and items[0].get("status",{}).get("privacyStatus")=="public" and items[0].get("status",{}).get("uploadStatus")=="processed":
                return {"status":"PUBLISHED","provider_post_id":vid}
        except Exception:
            pass
        return {"status":"SUBMITTED","provider_post_id":vid}
    return {"status":"PUBLISHED","provider_post_id":vid}

def reconcile_native_youtube(table,ssm,day,now,state,http_fn):
    """Read back the exact provider ID; never upload again or infer publication from submission."""
    import urllib.parse
    vid=state.get("provider_post_id")
    fp=state.get("fingerprint")
    if not valid_fp(fp) or not isinstance(vid,str) or not re.fullmatch(r"[A-Za-z0-9_-]{11}",vid):
        return {"status":"RECONCILIATION_REQUIRED","reason":"missing native YouTube receipt"}
    try:
        p=ssm.get_parameter(Name="/launchlayer/youtube/oauth",WithDecryption=True)["Parameter"]
        if p.get("Type")!="SecureString":
            raise ValueError("invalid credential")
        cfg=json.loads(p["Value"])
        token=http_fn("https://oauth2.googleapis.com/token",{"Content-Type":"application/x-www-form-urlencoded"},
            urllib.parse.urlencode({"client_id":cfg["client_id"],"client_secret":cfg["client_secret"],
                 "refresh_token":cfg["refresh_token"],"grant_type":"refresh_token"}).encode()).get("access_token")
        if not token:
            raise ValueError("missing token")
        headers={"Authorization":"Bearer "+token,"Accept":"application/json"}
        channel=http_fn("https://www.googleapis.com/youtube/v3/channels?part=id&mine=true",headers)
        if [a.get("id") for a in channel.get("items",[])]!=[YT_CHANNEL_ID]:
            raise PermissionError("wrong YouTube channel")
        data=http_fn(f"{YT_VIDEO_LIST}?part=snippet,status,processingDetails&id={vid}",headers)
        items=data.get("items",[])
        if len(items)!=1 or items[0].get("id")!=vid or items[0].get("snippet",{}).get("channelId")!=YT_CHANNEL_ID:
            return {"status":"RECONCILIATION_REQUIRED","reason":"exact native receipt not observed"}
        status=items[0].get("status",{})
        if status.get("uploadStatus")=="processed" and status.get("privacyStatus")=="public":
            expires=int(now.timestamp())+TTL
            table.put_item(Item={"pk":f"nickfury#autonomy#published-fp-v1#{fp}","status":"PUBLISHED","channel":"YouTube","provider_post_id":vid,"day":state.get("day",day)})
            table.put_item(Item={**state,"status":"PUBLISHED","expires":expires},ConditionExpression="#s = :s AND fingerprint = :f",
                           ExpressionAttributeNames={"#s":"status"},ExpressionAttributeValues={":s":"SUBMITTED",":f":fp})
            return {"status":"PUBLISHED","provider_post_id":vid}
        return {"status":"SUBMITTED","provider_post_id":vid,"reason":"not yet observed processed and public"}
    except Exception as exc:
        return {"status":"RECONCILIATION_REQUIRED","reason":type(exc).__name__}

def _instagram_credential(value):
    """(token, base, graph). A raw string is an Instagram Login token (graph.instagram.com); JSON schema 2 is a
    Unified or Facebook Login credential used on graph.facebook.com with the account id in the path."""
    v=str(value or "").strip()
    if not v.startswith("{"):return v,IG_GRAPH_BASE,False
    try:c=json.loads(v)
    except ValueError:return "",IG_GRAPH_BASE,False
    if (not isinstance(c,dict) or c.get("schema")!=2 or c.get("login") not in ("unified","facebook") or c.get("api_host")!="graph.facebook.com"
            or str(c.get("ig_user_id"))!=IG_ACTOR_ID or not isinstance(c.get("access_token"),str) or not c["access_token"].strip()):
        return "",IG_GRAPH_BASE,False
    return c["access_token"].strip(),IG_FB_BASE,True

def _publish_instagram_official(ssm,asset,now,http_fn=_official_http,sleep=time.sleep):
    try:
        param=ssm.get_parameter(Name="/launchlayer/instagram/access-token",WithDecryption=True)["Parameter"]
        if param["Type"]!="SecureString":
            return {"status":"MISSING_CREDENTIALS","reason":"instagram token missing"}
        token,base,graph=_instagram_credential(param["Value"])
        if not token:
            return {"status":"MISSING_CREDENTIALS","reason":"instagram token missing"}
    except Exception:
        return {"status":"MISSING_CREDENTIALS","reason":"instagram token missing"}
    if not isinstance(asset.get("media_url"),str) or not asset["media_url"].startswith("https://"):
        return {"status":"MISSING_MEDIA","reason":"public HTTPS video_url required for Instagram Graph API"}
    import urllib.parse
    if graph:
        actor=http_fn(f"{base}{IG_ACTOR_ID}?fields=id,username",{"Authorization":"Bearer "+token,"Accept":"application/json"})
        actor_id=actor.get("id")
    else:
        actor=http_fn(f"{IG_GRAPH_BASE}me?fields=user_id,username",{"Authorization":"Bearer "+token,"Accept":"application/json"})
        actor_id=actor.get("user_id")
    if str(actor_id)!=IG_ACTOR_ID or str(actor.get("username","")).casefold()!="launchlayer.tech":
        raise PermissionError("wrong Instagram account")
    caption=_with_disclosure(asset.get("copy",""),asset)[:2100]
    container=http_fn(
        f"{base}{IG_ACTOR_ID}/media",
        {"Content-Type":"application/x-www-form-urlencoded","Authorization":"Bearer "+token},
        urllib.parse.urlencode({"media_type":"REELS","video_url":asset["media_url"],"caption":caption,"share_to_feed":"true",**({"cover_url":asset["cover_url"]} if asset.get("native_payload") else {})}).encode(),
    )
    cid=str(container.get("id",""))
    if not IG_CONTAINER_ID.fullmatch(cid):raise ValueError("instagram container id missing")
    return _instagram_finish(token,cid,http_fn,sleep,base=base)

IG_CONTAINER_ID=re.compile(r"[A-Za-z0-9_]{1,64}")
IG_STATUS_ATTEMPTS=4
IG_STATUS_INTERVAL=3
IG_CONTAINER_TTL=timedelta(hours=24)

def _instagram_container_status(token,cid,http_fn,base=IG_GRAPH_BASE):
    res=http_fn(f"{base}{cid}?fields=status_code",{"Authorization":"Bearer "+token,"Accept":"application/json"})
    code=res.get("status_code") if isinstance(res,dict) else None
    return code if code in ("FINISHED","IN_PROGRESS","ERROR","EXPIRED","PUBLISHED") else "UNKNOWN"

def _instagram_finish(token,cid,http_fn,sleep,attempts=IG_STATUS_ATTEMPTS,base=IG_GRAPH_BASE):
    """Publish an existing Reel container only once Meta reports FINISHED; never re-create it."""
    import urllib.parse
    code="UNKNOWN"
    for attempt in range(attempts):
        if attempt:sleep(IG_STATUS_INTERVAL)
        try:code=_instagram_container_status(token,cid,http_fn,base)
        except Exception:code="UNKNOWN"
        if code not in ("IN_PROGRESS","UNKNOWN"):break
    if code in ("ERROR","EXPIRED"):
        return {"status":"CONTAINER_FAILED","reason":"instagram container "+code,"container_id":cid}
    if code=="PUBLISHED":
        raise ValueError("instagram container already published; reconcile manually")
    if code!="FINISHED":
        return {"status":"CONTAINER_PENDING","reason":"instagram container still processing; publish deferred","container_id":cid}
    pub=http_fn(
        f"{base}{IG_ACTOR_ID}/media_publish",
        {"Content-Type":"application/x-www-form-urlencoded","Authorization":"Bearer "+token},
        urllib.parse.urlencode({"creation_id":cid}).encode(),
    )
    pid=str(pub.get("id",""))
    if not pid:raise ValueError("instagram publish id missing")
    return {"status":"PUBLISHED","provider_post_id":pid}

def _instagram_token(ssm):
    """(token, base); token is "" when the credential is missing or malformed."""
    try:
        p=ssm.get_parameter(Name="/launchlayer/instagram/access-token",WithDecryption=True)["Parameter"]
        return _instagram_credential(p["Value"])[:2] if p.get("Type")=="SecureString" else ("",IG_GRAPH_BASE)
    except Exception:
        return "",IG_GRAPH_BASE

def _settle_instagram(table,day,now,fp,out,idemp_key,created_at=None,publish_at=None):
    """Only a published Reel consumes the fingerprint; pending keeps the lock, failure releases it."""
    channel="Instagram";expires=int(now.timestamp())+TTL
    fp_pk=f"nickfury#autonomy#published-fp-v1#{fp}";state_pk=f"nickfury#autonomy#delivery-state-v1#{channel}"
    status=out["status"]
    if status=="PUBLISHED":
        table.put_item(Item={"pk":fp_pk,"status":"PUBLISHED","channel":channel,"provider_post_id":out.get("provider_post_id"),"day":day})
        table.put_item(Item={"pk":state_pk,"status":"PUBLISHED","channel":channel,"fingerprint":fp,"day":day,"expires":expires})
        try:save_used_fingerprint(table,channel,fp,now)
        except Exception:pass
        _autonomy_log(table,now,idempotency_key=idemp_key,channel=channel,action="reserve_published",target_hash=fp,status="EXECUTED",detail="Published Instagram reserve asset")
    elif status=="CONTAINER_PENDING":
        table.put_item(Item={"pk":fp_pk,"status":"CONTAINER_PENDING","channel":channel,"day":day})
        table.put_item(Item={"pk":state_pk,"status":"CONTAINER_PENDING","channel":channel,"fingerprint":fp,"container_id":out["container_id"],
                             "container_created_at":created_at or now.isoformat(),"day":day,"expires":expires,**({"publish_at":publish_at} if publish_at else {})})
        _autonomy_log(table,now,idempotency_key=idemp_key,channel=channel,action="publish_deferred",target_hash=fp,status="DEFERRED",detail=out["reason"])
    else:
        table.put_item(Item={"pk":fp_pk,"status":"RELEASED","channel":channel,"day":day,"expires":expires})
        table.put_item(Item={"pk":state_pk,"status":"CONTAINER_FAILED","channel":channel,"fingerprint":fp,"day":day,"expires":expires})
        _autonomy_log(table,now,idempotency_key=idemp_key,channel=channel,action="publish_failed",target_hash=fp,status="FAILED",detail=out["reason"])
    return out

def _resume_instagram(table,ssm,day,now,ch_state,http_fn,sleep):
    fp=ch_state.get("fingerprint");cid=ch_state.get("container_id")
    if ch_state.get("publish_at"):
        try:
            approved=native_campaign_assets(table,now) or []
            valid=any(a["fingerprint"]==fp and a["channel"]=="Instagram" and a["native_payload"]["publish_at"]==ch_state["publish_at"] for a in approved)
        except Exception:
            valid=False
        if not valid or not native_budget_ok(table,now) or not timedelta(0)<=now-datetime.fromisoformat(ch_state["publish_at"])<timedelta(minutes=30):
            return {"status":"RECONCILIATION_REQUIRED","reason":"native slot elapsed or budget unavailable; no late publication"}
    if not valid_fp(fp) or not isinstance(cid,str) or not IG_CONTAINER_ID.fullmatch(cid):
        return {"status":"RECONCILIATION_REQUIRED","reason":"invalid pending container record"}
    idemp_key=digest({"lane":"social_publish","channel":"Instagram","fingerprint":fp})
    created=ch_state.get("container_created_at")
    try:
        created_at=datetime.fromisoformat(created)
        expired=created_at.utcoffset() is None or now-created_at>=IG_CONTAINER_TTL
    except (TypeError,ValueError):
        expired=True
    if expired:
        return _settle_instagram(table,day,now,fp,{"status":"CONTAINER_FAILED","reason":"instagram container EXPIRED","container_id":cid},idemp_key)
    token,base=_instagram_token(ssm)
    if not token:
        return {"status":"MISSING_CREDENTIALS","reason":"instagram token missing","container_id":cid}
    try:
        out=_instagram_finish(token,cid,http_fn,sleep,base=base)
    except Exception as exc:
        expires=int(now.timestamp())+TTL
        try:
            table.put_item(Item={"pk":f"nickfury#autonomy#published-fp-v1#{fp}","status":"UNCERTAIN","channel":"Instagram","day":day})
            table.put_item(Item={"pk":"nickfury#autonomy#delivery-state-v1#Instagram","status":"UNCERTAIN","channel":"Instagram","fingerprint":fp,"day":day})
        except Exception:
            pass
        _autonomy_log(table,now,idempotency_key=idemp_key,channel="Instagram",action="publish_uncertain",target_hash=fp,status="UNCERTAIN",detail=type(exc).__name__)
        return {"status":"UNCERTAIN","reason":type(exc).__name__}
    return _settle_instagram(table,day,now,fp,out,idemp_key,created_at=created,publish_at=ch_state.get("publish_at"))

def auto_publish(table,ssm,day,now,*,publora_api=None,http_request=None,legacy_disabled=False,config=None,sleep=None,s3=None):
    """Scheduled auto-publish from owner-approved reserve (single writer per channel, default OFF)."""
    if os.environ.get("AUTONOMY_ENABLED")!="true" or os.environ.get("AUTO_PUBLISH_ENABLED")!="true":
        return {"status":"DISABLED","published":0,"channels":{}}
    if not legacy_disabled:
        return {"status":"BLOCKED","reason":"legacy publisher must be disabled (single-writer rule)","published":0,"channels":{}}
    if config is None:
        cfg_row=table.get_item(Key={"pk":"nickfury#autonomy#config-v1"},ConsistentRead=True).get("Item") or {}
        if not cfg_row.get("data"):
            return {"status":"DISABLED","reason":"autonomy config missing","published":0,"channels":{}}
        config=json.loads(cfg_row["data"])
    if not config.get("global_enabled") or config.get("kill_switch") or not config.get("social",{}).get("auto_publish_enabled"):
        return {"status":"BLOCKED" if config.get("kill_switch") else "DISABLED","published":0,"channels":{}}

    # Load approved reserve assets (Pepper approved-assets ledger).
    arow=table.get_item(Key={"pk":"nickfury#delivery#approved-assets-v1"},ConsistentRead=True).get("Item") or {}
    assets=[]
    if arow.get("data"):
        try:
            adata=json.loads(arow["data"])
            if adata.get("schema")==1 and isinstance(adata.get("assets"),list):
                assets=adata["assets"]
        except (ValueError,TypeError):
            assets=[]

    # Promote approved future slots to the immutable campaign before delivery.
    # Failed promotion never permits a timed native reserve fallback.
    try:
        stage_approved_reserve(table,day,now)
    except Exception as exc:
        print(json.dumps({"action":"native_reserve_staging","status":"BLOCKED","reason":type(exc).__name__}))
    try:
        campaign=native_campaign_assets(table,now)
    except Exception:
        return {"status":"BLOCKED","reason":"native campaign ledger invalid","published":0,"channels":{}}
    # Reconcile pending LinkedIn delivery first; uncertain channels stay isolated.
    li_row=table.get_item(Key={"pk":delivery_key(day)},ConsistentRead=True).get("Item") or {}
    linkedin_reconciliation_failed=False
    if li_row.get("status")=="SUBMITTED":
        try:
            api=publora_api or provider(ssm)
            reconcile(table,day,now,api)
        except Exception:
            # An unavailable legacy LinkedIn integration must not halt native channels.
            linkedin_reconciliation_failed=True

    used_assets,_=load_used_assets(table,now)
    results={};published=0
    if linkedin_reconciliation_failed:
        results["LinkedIn"]={"status":"RECONCILIATION_REQUIRED"}
    http_fn=http_request or _official_http
    sleep=sleep or time.sleep
    for channel in ("LinkedIn","Instagram","YouTube"):
        if channel=="LinkedIn" and linkedin_reconciliation_failed:
            continue
        ch_cfg=config.get("social",{}).get("channels",{}).get(channel,{})
        if ch_cfg.get("paused") is True:
            results[channel]={"status":"PAUSED"};continue
        if not ch_cfg.get("enabled"):
            results[channel]={"status":"DISABLED"};continue
        ch_state=table.get_item(Key={"pk":f"nickfury#autonomy#delivery-state-v1#{channel}"},ConsistentRead=True).get("Item") or {}
        if channel=="YouTube" and ch_state.get("status")=="SUBMITTED" and ch_state.get("provider_post_id"):
            results[channel]=reconcile_native_youtube(table,ssm,day,now,ch_state,http_fn)
            if results[channel].get("status")!="PUBLISHED":
                continue
            ch_state={"status":"PUBLISHED"}
        if ch_state.get("status") in ("SUBMITTED","UNCERTAIN"):
            results[channel]={"status":"RECONCILIATION_REQUIRED","reason":"uncertain prior delivery"};continue
        if channel=="Instagram" and ch_state.get("status")=="CONTAINER_PENDING":
            results[channel]=_resume_instagram(table,ssm,day,now,ch_state,http_fn,sleep)
            if results[channel].get("status")=="PUBLISHED":published+=1
            continue
        if channel=="LinkedIn" and li_row.get("status") in ("RESERVED","SUBMITTED","UNCERTAIN"):
            results[channel]={"status":"RECONCILIATION_REQUIRED","reason":"prior LinkedIn delivery unresolved"};continue

        # Select oldest unused eligible asset with mandatory synthetic disclosure.
        chosen=None;reject_reasons=[]
        candidates=campaign if campaign is not None and channel in ("Instagram","YouTube") else assets
        for asset in candidates:
            if asset.get("channel")!=channel:continue
            if asset.get("native_payload") and (campaign is None or not native_due(asset,now)):continue
            fp=asset.get("fingerprint","")
            if fp and (fp in used_assets.get(channel,()) or (table.get_item(Key={"pk":f"nickfury#autonomy#published-fp-v1#{fp}"},ConsistentRead=True).get("Item") or {"status":"RELEASED"}).get("status")!="RELEASED"):
                continue
            ok,why=_asset_eligible(asset,channel)
            if ok:chosen=asset;break
            reject_reasons.append(why)
        if not chosen:
            results[channel]={"status":"BLOCKED" if reject_reasons else "NO_ELIGIBLE_ASSET",
                              "reason":reject_reasons[0] if reject_reasons else "no approved unused asset"}
            continue

        if chosen.get("native_payload"):
            if not native_budget_ok(table,now):
                results[channel]={"status":"BLOCKED","reason":"fresh verified budget required"}
                continue
            try:
                if s3 is None:
                    import boto3
                    s3=boto3.client("s3",region_name="ap-south-1")
                chosen=hydrate_native_asset(chosen,s3)
            except Exception as exc:
                results[channel]={"status":"MISSING_MEDIA","reason":type(exc).__name__}
                continue
        # Verify required credentials/media exist BEFORE claiming quota or fingerprint lock.
        if channel=="YouTube":
            try:
                yp=ssm.get_parameter(Name="/launchlayer/youtube/oauth",WithDecryption=True)["Parameter"]
                ycfg=json.loads(yp["Value"]) if yp.get("Type")=="SecureString" else {}
            except Exception:
                ycfg={}
            yscopes=set(str(ycfg.get("scope","")).split())|set(ycfg.get("scopes") or [])
            if "https://www.googleapis.com/auth/youtube.upload" not in yscopes:
                out={"status":"MISSING_CREDENTIALS","reason":"youtube.upload OAuth scope not configured"}
                results[channel]=out
                _autonomy_log(table,now,idempotency_key=chosen["fingerprint"],channel=channel,action="publish_blocked",target_hash=chosen["fingerprint"],status="BLOCKED",detail=out["reason"])
                continue
            if not chosen.get("video_bytes_b64"):
                out={"status":"MISSING_MEDIA","reason":"rendered video bytes required for YouTube Data API upload"}
                results[channel]=out
                _autonomy_log(table,now,idempotency_key=chosen["fingerprint"],channel=channel,action="publish_blocked",target_hash=chosen["fingerprint"],status="BLOCKED",detail=out["reason"])
                continue
        elif channel=="Instagram":
            try:
                ip=ssm.get_parameter(Name="/launchlayer/instagram/access-token",WithDecryption=True)["Parameter"]
                itok=_instagram_credential(ip["Value"])[0] if ip.get("Type")=="SecureString" else ""
            except Exception:
                itok=""
            if not itok:
                out={"status":"MISSING_CREDENTIALS","reason":"instagram token missing"}
                results[channel]=out
                _autonomy_log(table,now,idempotency_key=chosen["fingerprint"],channel=channel,action="publish_blocked",target_hash=chosen["fingerprint"],status="BLOCKED",detail=out["reason"])
                continue
            if not isinstance(chosen.get("media_url"),str) or not chosen["media_url"].startswith("https://"):
                out={"status":"MISSING_MEDIA","reason":"public HTTPS video_url required for Instagram Graph API"}
                results[channel]=out
                _autonomy_log(table,now,idempotency_key=chosen["fingerprint"],channel=channel,action="publish_blocked",target_hash=chosen["fingerprint"],status="BLOCKED",detail=out["reason"])
                continue

        fp=chosen["fingerprint"]
        daily_cap=min(3,max(1,int(ch_cfg.get("daily_cap",1))))
        if not _reserve_channel_quota(table,day,channel,daily_cap,now):
            results[channel]={"status":"DAILY_CAP_REACHED"}
            _autonomy_log(table,now,idempotency_key=fp,channel=channel,action="blocked_daily_cap",target_hash=fp,status="BLOCKED",detail=f"Daily cap {daily_cap} reached")
            continue

        idemp_key=digest({"lane":"social_publish","channel":channel,"fingerprint":fp})
        fp_pk=f"nickfury#autonomy#published-fp-v1#{fp}"
        released=(table.get_item(Key={"pk":fp_pk},ConsistentRead=True).get("Item") or {}).get("status")=="RELEASED"
        lock={"ConditionExpression":"#s = :s","ExpressionAttributeNames":{"#s":"status"},"ExpressionAttributeValues":{":s":"RELEASED"}} if released else {"ConditionExpression":"attribute_not_exists(pk)"}
        try:
            table.put_item(Item={"pk":fp_pk,"status":"RESERVED","channel":channel,"day":day},**lock)
        except ClientError:
            results[channel]={"status":"ALREADY_RESERVED"};continue
        if channel!="Instagram":
            try:
                save_used_fingerprint(table,channel,fp,now)
            except Exception:
                pass

        state_pk=f"nickfury#autonomy#delivery-state-v1#{channel}"
        try:
            if channel=="LinkedIn":
                api=publora_api or provider(ssm)
                copy=_with_disclosure(chosen.get("copy",""),chosen)
                created=api("create-post",{"content":copy,"platforms":[LINKEDIN],"publishNow":True},idemp_key)
                group=created.get("postGroupId","")
                if not isinstance(group,str) or not GROUP.fullmatch(group):
                    raise ValueError("missing provider postGroupId")
                out=inspect(api,group,copy)
                if out.get("status") not in ("PUBLISHED","SUBMITTED"):
                    raise ValueError(out.get("reason","unconfirmed"))
            elif channel=="YouTube":
                out=_publish_youtube_official(ssm,chosen,now,http_fn=http_fn)
            else:
                out=_publish_instagram_official(ssm,chosen,now,http_fn=http_fn,sleep=sleep)
                results[channel]=_settle_instagram(table,day,now,fp,out,idemp_key,publish_at=chosen.get("native_payload",{}).get("publish_at"))
                if out["status"]=="PUBLISHED":published+=1
                continue

            final_status=out["status"]
            fp_item={"pk":fp_pk,"status":final_status,"channel":channel,"provider_post_id":out.get("provider_post_id"),"day":day}
            if final_status=="RELEASED":
                fp_item["expires"]=int(now.timestamp())+TTL
            table.put_item(Item=fp_item)
            table.put_item(Item={"pk":state_pk,"status":final_status,"channel":channel,"fingerprint":fp,"provider_post_id":out.get("provider_post_id"),"day":day,"expires":int(now.timestamp())+TTL})
            _autonomy_log(table,now,idempotency_key=idemp_key,channel=channel,action="reserve_published",target_hash=fp,status="EXECUTED" if final_status=="PUBLISHED" else final_status,detail=f"Published {channel} reserve asset")
            if final_status=="PUBLISHED":published+=1
            results[channel]=out
        except Exception as exc:
            try:
                table.put_item(Item={"pk":fp_pk,"status":"UNCERTAIN","channel":channel,"day":day})
                table.put_item(Item={"pk":state_pk,"status":"UNCERTAIN","channel":channel,"fingerprint":fp,"day":day,"expires":int(now.timestamp())+TTL})
            except Exception:
                pass
            _autonomy_log(table,now,idempotency_key=idemp_key,channel=channel,action="publish_uncertain",target_hash=fp,status="UNCERTAIN",detail=type(exc).__name__)
            results[channel]={"status":"UNCERTAIN","reason":type(exc).__name__}
    if table.get_item(Key={"pk":SCHEDULE_INDEX_KEY},ConsistentRead=True).get("Item"):
        sched_res=run_scheduled_queue(table,ssm,day,now,http_request=http_fn,legacy_disabled=legacy_disabled,config=config,sleep=sleep,s3=s3)
        published+=sched_res.get("published",0)
        results["scheduled_queue"]=sched_res
    _autonomy_spend(table,now)
    return {"status":"EXECUTED","day":day,"published":published,"channels":results}


# ---------------------------------------------------------------------------
# Hawkeye P0 Autonomous Scheduling Engine (Schema 3, S3 Package Ingestion,
# Asia/Kolkata -> UTC Scheduling, Missed-Schedule Recovery, Bounded Backoff,
# Durable Duplicate Prevention, Native Resumable/Thumbnail Upload & Reconciliation)
# ---------------------------------------------------------------------------

YT_RESUMABLE_UPLOAD_URL="https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status"
YT_THUMBNAIL_UPLOAD_URL="https://www.googleapis.com/upload/youtube/v3/thumbnails/set"
YT_CHANNELS_URL="https://www.googleapis.com/youtube/v3/channels"
YT_PLAYLIST_ITEMS_URL="https://www.googleapis.com/youtube/v3/playlistItems"
PACKAGE_SCHEMA="launchlayer-hawkeye-package-v1"
YOUTUBE_CHUNK_SIZE=8*1024*1024

class PublishFailure(Exception):
    def __init__(self,code,detail="",*,retryable=False,uncertain=False,provider_post_id=None,container_id=None):
        super().__init__(detail or code)
        self.code=code
        self.detail=str(detail or code)[:240]
        self.retryable=bool(retryable)
        self.uncertain=bool(uncertain)
        self.provider_post_id=provider_post_id
        self.container_id=container_id


def _release_channel_quota(table,day,channel,now):
    """Release a reserved daily quota unit ONLY on verified pre-submission failure."""
    pk=f"nickfury#autonomy#social-quota#{day}#{channel}"
    try:
        row=table.get_item(Key={"pk":pk},ConsistentRead=True).get("Item") or {}
        used=int(row.get("count",0))
        if used<=0:
            return
        table.put_item(
            Item={"pk":pk,"count":used-1,"expires":int(now.timestamp())+7*86400},
            ConditionExpression="count = :c",
            ExpressionAttributeValues={":c":used},
        )
    except Exception:
        pass


def _parse_provider_ts(raw):
    s=str(raw or "").strip()
    if s.endswith("Z"):
        s=s[:-1]+"+00:00"
    elif re.search(r"[+-]\d{4}$",s):
        s=s[:-2]+":"+s[-2:]
    return datetime.fromisoformat(s).astimezone(timezone.utc)


def _next_backoff_seconds(attempt,base=RETRY_BASE_BACKOFF_SECONDS,cap=RETRY_MAX_BACKOFF_SECONDS):
    return min(cap,int(base)*(2**max(0,int(attempt)-1)))


def _safe_http_error_info(exc):
    code=getattr(exc,"code",None)
    body={}
    try:
        raw=exc.read(4096) if hasattr(exc,"read") else b""
        if raw:
            parsed=json.loads(raw.decode("utf-8",errors="replace"))
            if isinstance(parsed,dict):
                body=parsed
    except Exception:
        body={}
    return code,body


def _classify_http_error(exc,*,stage="pre_submit",platform="generic"):
    if isinstance(exc,PublishFailure):
        return exc
    if isinstance(exc,PermissionError):
        return PublishFailure("INSUFFICIENT_PERMISSIONS",str(exc),retryable=False,uncertain=False)
    if isinstance(exc,urllib.error.HTTPError):
        status,body=_safe_http_error_info(exc)
        err=body.get("error")
        err_code=err.get("code") if isinstance(err,dict) else None
        err_str=str(err if isinstance(err,str) else (err.get("status") if isinstance(err,dict) else "")).lower()
        if status==401 or err_str=="invalid_grant" or (platform=="Instagram" and err_code==190):
            return PublishFailure("CREDENTIALS_EXPIRED",f"{platform} credentials expired (HTTP {status})",retryable=False,uncertain=False)
        if status==403 or (platform=="Instagram" and err_code in (10,200,294)):
            return PublishFailure("INSUFFICIENT_PERMISSIONS",f"{platform} insufficient permissions (HTTP {status})",retryable=False,uncertain=False)
        transient_meta=platform=="Instagram" and err_code in (4,17,32,613)
        if status in (408,429) or (isinstance(status,int) and 500<=status<=599) or transient_meta:
            if stage=="post_submit":
                return PublishFailure("POST_SUBMIT_UNCERTAIN",f"{platform} uncertain after submission (HTTP {status})",retryable=False,uncertain=True)
            return PublishFailure("TRANSIENT_PRE_SUBMIT",f"{platform} transient error (HTTP {status})",retryable=True,uncertain=False)
        if stage=="post_submit":
            return PublishFailure("POST_SUBMIT_UNCERTAIN",f"{platform} ambiguous post-submit HTTP {status}",retryable=False,uncertain=True)
        return PublishFailure("PLATFORM_REJECTED",f"{platform} rejected request (HTTP {status})",retryable=False,uncertain=False)
    if isinstance(exc,(urllib.error.URLError,TimeoutError,OSError)):
        if stage=="post_submit":
            return PublishFailure("POST_SUBMIT_UNCERTAIN",f"{platform} timeout/network error after submission: {type(exc).__name__}",retryable=False,uncertain=True)
        return PublishFailure("TRANSIENT_PRE_SUBMIT",f"{platform} network error before submission: {type(exc).__name__}",retryable=True,uncertain=False)
    if stage=="post_submit":
        return PublishFailure("POST_SUBMIT_UNCERTAIN",f"{platform} unexpected post-submit error: {type(exc).__name__}",retryable=False,uncertain=True)
    return PublishFailure("PLATFORM_REJECTED",f"{platform} error: {type(exc).__name__}",retryable=False,uncertain=False)


def _official_http_raw(url,headers=None,data=None,method=None,timeout=30):
    req=urllib.request.Request(url,headers=headers or {},data=data,method=method)
    try:
        with urllib.request.build_opener(NoRedirect()).open(req,timeout=timeout) as res:
            raw=res.read(500001)
            resp_headers={k.lower():v for k,v in res.headers.items()}
            status=getattr(res,"status",200)
    except urllib.error.HTTPError as exc:
        # YouTube Resumable Upload API responds with HTTP 308 Resume Incomplete for non-final chunks.
        if exc.code==308:
            raw=exc.read(500001)
            resp_headers={k.lower():v for k,v in (exc.headers.items() if exc.headers else [])}
            status=308
        else:
            raise
    if len(raw)>500000:
        raise ValueError("provider response exceeds cap")
    return status,resp_headers,raw


def record_alert(table,now,*,code,severity,channel,fingerprint=None,detail="",metadata=None):
    """Persist bounded structured alert in DynamoDB and emit alarmable CloudWatch JSON."""
    day=now.astimezone(IST).date().isoformat()
    pk=ALERT_PREFIX+day
    entry={
        "ts":now.astimezone(IST).isoformat(),
        "ts_utc":now.astimezone(timezone.utc).isoformat(),
        "code":str(code)[:64],
        "severity":severity if severity in ("INFO","WARNING","CRITICAL") else "WARNING",
        "channel":str(channel)[:32],
        "fingerprint":fingerprint if valid_fp(fingerprint) else None,
        "detail":str(detail)[:240],
        **({"metadata":metadata} if isinstance(metadata,dict) else {}),
    }
    print(json.dumps({"alert":entry["code"],"severity":entry["severity"],"channel":entry["channel"],
                      "fingerprint":entry["fingerprint"],"detail":entry["detail"]}))
    for _ in range(3):
        row=table.get_item(Key={"pk":pk},ConsistentRead=True).get("Item") or {}
        rev=int(row.get("rev",0))
        alerts=json.loads(row["data"]) if row.get("data") else []
        if len(alerts)>=200:
            return entry
        alerts.append(entry)
        args={"Item":{"pk":pk,"rev":rev+1,"data":json.dumps(alerts,ensure_ascii=False),"expires":int(now.timestamp())+90*86400},
              "ConditionExpression":"attribute_not_exists(pk)" if rev==0 else "rev = :rev"}
        if rev:
            args["ExpressionAttributeValues"]={":rev":rev}
        try:
            table.put_item(**args)
            return entry
        except ClientError as exc:
            if exc.response.get("Error",{}).get("Code")=="ConditionalCheckFailedException":
                continue
            raise
    return entry


def _cover_mime(header_bytes):
    if header_bytes.startswith(b"\xff\xd8"):
        return "image/jpeg"
    if header_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    raise ValueError("JPEG or PNG cover required")


def _media_key_for_ref(ref,kind,*,cover_ext=None):
    if kind=="video":
        return NATIVE_PREFIX+ref["sha256"]+".mp4"
    ext=cover_ext or ".jpg"
    return NATIVE_PREFIX+ref["sha256"]+ext


def native_object_stream_verify(s3,ref,kind):
    """Stream-verify exact private S3 object size and SHA-256 without loading huge files into RAM."""
    exts=(".mp4",) if kind=="video" else (".jpg",".png")
    last_exc=None
    for ext in exts:
        key=NATIVE_PREFIX+ref["sha256"]+ext
        args={"Bucket":NATIVE_BUCKET,"Key":key,"VersionId":ref["version_id"]}
        try:
            obj=s3.get_object(**args,ExpectedBucketOwner=NATIVE_ACCOUNT)
        except Exception as exc:
            last_exc=exc
            continue
        if obj.get("ContentLength")!=ref["bytes"]:
            raise ValueError("native media size mismatch")
        body=obj["Body"]
        h=hashlib.sha256()
        total=0
        header=b""
        try:
            while True:
                chunk=body.read(1024*1024)
                if not chunk:
                    break
                if len(header)<16:
                    header+=chunk[:16-len(header)]
                total+=len(chunk)
                if total>ref["bytes"]:
                    raise ValueError("native media size mismatch")
                h.update(chunk)
        finally:
            body.close()
        if total!=ref["bytes"] or h.hexdigest()!=ref["sha256"]:
            raise ValueError("native media hash mismatch")
        if kind=="cover":
            _cover_mime(header)
        return args,header,ext
    raise last_exc or ValueError("native media object unavailable")


def _read_verified_cover(s3,ref):
    exts=(".jpg",".png")
    last_exc=None
    for ext in exts:
        key=NATIVE_PREFIX+ref["sha256"]+ext
        args={"Bucket":NATIVE_BUCKET,"Key":key,"VersionId":ref["version_id"]}
        try:
            obj=s3.get_object(**args,ExpectedBucketOwner=NATIVE_ACCOUNT)
        except Exception as exc:
            last_exc=exc
            continue
        if obj.get("ContentLength")!=ref["bytes"]:
            raise ValueError("native cover size mismatch")
        body=obj["Body"]
        try:
            raw=body.read(ref["bytes"]+1)
        finally:
            body.close()
        if len(raw)!=ref["bytes"] or hashlib.sha256(raw).hexdigest()!=ref["sha256"]:
            raise ValueError("native cover hash mismatch")
        mime=_cover_mime(raw[:16])
        return raw,mime,args
    raise last_exc or ValueError("native cover object unavailable")


def _schedule_item_key(fp):
    return SCHEDULE_ITEM_PREFIX+fp


def _media_claim_key(channel,video_sha256):
    return f"{MEDIA_CLAIM_PREFIX}{channel.lower()}#{video_sha256}"


def _load_schedule_index(table):
    row=table.get_item(Key={"pk":SCHEDULE_INDEX_KEY},ConsistentRead=True).get("Item") or {}
    if not row.get("data"):
        return row,[]
    data=json.loads(row["data"])
    if data.get("schema")!=1 or not isinstance(data.get("fingerprints"),list):
        raise ValueError("invalid schedule index")
    return row,[fp for fp in data["fingerprints"] if valid_fp(fp)]


def _save_schedule_index(table,row,fingerprints,now):
    rev=int(row.get("rev",0)) if row else 0
    payload={"schema":1,"fingerprints":list(dict.fromkeys(fingerprints)),"updated_at":now.astimezone(timezone.utc).isoformat()}
    args={"Item":{"pk":SCHEDULE_INDEX_KEY,"rev":rev+1,"data":json.dumps(payload,ensure_ascii=False)},**cas_args(row,rev)}
    table.put_item(**args)


def _load_schedule_record(table,fp):
    row=table.get_item(Key={"pk":_schedule_item_key(fp)},ConsistentRead=True).get("Item") or {}
    if not row.get("data"):
        return row,None
    return row,json.loads(row["data"])


def _save_schedule_record(table,fp,record,*,expected_rev=None):
    rev=int(record.get("rev",0))+1
    record["rev"]=rev
    item={"pk":_schedule_item_key(fp),"rev":rev,"status":record["state"],"channel":record["channel"],
          "publish_at_utc":record["publish_at_utc"],"data":json.dumps(record,ensure_ascii=False)}
    if expected_rev is None:
        table.put_item(Item=item,ConditionExpression="attribute_not_exists(pk)")
    elif expected_rev==0:
        table.put_item(Item=item)
    else:
        table.put_item(Item=item,ConditionExpression="rev = :r",ExpressionAttributeValues={":r":expected_rev})
    return record


def _check_durable_duplicate(table,channel,fp,video_sha256):
    fp_row=table.get_item(Key={"pk":f"nickfury#autonomy#published-fp-v1#{fp}"},ConsistentRead=True).get("Item") or {}
    if fp_row.get("status") not in (None,"RELEASED"):
        return fp_row.get("status")
    media_row=table.get_item(Key={"pk":_media_claim_key(channel,video_sha256)},ConsistentRead=True).get("Item") or {}
    if media_row.get("status") not in (None,"RELEASED") and media_row.get("fingerprint")!=fp:
        return "MEDIA_"+str(media_row.get("status"))
    if media_row.get("status") not in (None,"RELEASED"):
        return media_row.get("status")
    return None


def _claim_durable_locks(table,channel,fp,video_sha256,day,now):
    fp_pk=f"nickfury#autonomy#published-fp-v1#{fp}"
    media_pk=_media_claim_key(channel,video_sha256)
    existing_fp=table.get_item(Key={"pk":fp_pk},ConsistentRead=True).get("Item") or {}
    fp_cond={"ConditionExpression":"#s = :s","ExpressionAttributeNames":{"#s":"status"},"ExpressionAttributeValues":{":s":"RELEASED"}} if existing_fp.get("status")=="RELEASED" else {"ConditionExpression":"attribute_not_exists(pk)"}
    try:
        table.put_item(Item={"pk":fp_pk,"status":"RESERVED","channel":channel,"video_sha256":video_sha256,"day":day,"claimed_at":now.astimezone(timezone.utc).isoformat()},**fp_cond)
    except ClientError:
        return False,"ALREADY_RESERVED"
    existing_media=table.get_item(Key={"pk":media_pk},ConsistentRead=True).get("Item") or {}
    m_cond={"ConditionExpression":"#s = :s","ExpressionAttributeNames":{"#s":"status"},"ExpressionAttributeValues":{":s":"RELEASED"}} if existing_media.get("status")=="RELEASED" else {"ConditionExpression":"attribute_not_exists(pk)"}
    try:
        table.put_item(Item={"pk":media_pk,"status":"RESERVED","channel":channel,"fingerprint":fp,"day":day,"claimed_at":now.astimezone(timezone.utc).isoformat()},**m_cond)
    except ClientError:
        try:
            table.put_item(Item={"pk":fp_pk,"status":"RELEASED","channel":channel,"video_sha256":video_sha256,"day":day})
        except Exception:
            pass
        return False,"DUPLICATE_MEDIA_BLOCKED"
    return True,None


def _set_durable_locks(table,channel,fp,video_sha256,day,now,status,*,provider_post_id=None,container_id=None):
    """Write permanent (non-expiring) claims for PUBLISHED/UNCERTAIN/SUBMITTED/CONTAINER_PENDING or RELEASED for pre-submit failures."""
    fp_pk=f"nickfury#autonomy#published-fp-v1#{fp}"
    media_pk=_media_claim_key(channel,video_sha256)
    extra={}
    if provider_post_id:
        extra["provider_post_id"]=provider_post_id
    if container_id:
        extra["container_id"]=container_id
    # Deliberately omit DynamoDB TTL (`expires`) on durable claims so duplicate protection never expires.
    table.put_item(Item={"pk":fp_pk,"status":status,"channel":channel,"video_sha256":video_sha256,"day":day,"updated_at":now.astimezone(timezone.utc).isoformat(),**extra})
    table.put_item(Item={"pk":media_pk,"status":status,"channel":channel,"fingerprint":fp,"day":day,"updated_at":now.astimezone(timezone.utc).isoformat(),**extra})


def schedule_approved_assets(table,day,now,assets,assets_sha256,*,s3=None,verify_media=True):
    """Persistently schedule multi-day, multi-platform approved native assets. Never publishes."""
    if digest(assets)!=assets_sha256 or not isinstance(assets,list) or not 1<=len(assets)<=100:
        raise ValueError("invalid approved schedule batch")
    rows=validate_approved_assets(assets)
    if any("native_payload" not in a for a in rows):
        raise ValueError("native payload required for scheduled assets")
    now_utc=now.astimezone(timezone.utc)
    index_row,existing_fps=_load_schedule_index(table)
    existing_records={}
    for fp in existing_fps:
        _,rec=_load_schedule_record(table,fp)
        if rec:
            existing_records[fp]=rec
    scheduled=[]; already=[]; verified_media=set(); pending=[]
    seen_media={(r["channel"],r["video_sha256"]) for r in existing_records.values() if r.get("state") not in ("FAILED_TERMINAL","MISSED_EXPIRED")}
    seen_slots={(r["channel"],r["content_type"],r["publish_at_utc"]) for r in existing_records.values() if r.get("state") not in ("FAILED_TERMINAL","MISSED_EXPIRED")}
    # Phase 1: Validate every asset, slot, duplicate claim, and S3 media object before writing anything.
    for a in rows:
        fp=a["fingerprint"]; channel=a["channel"]; n=a["native_payload"]
        if fp in existing_records:
            if existing_records[fp].get("asset")!=a:
                raise ValueError("existing scheduled asset differs from incoming review record")
            already.append(fp)
            continue
        tz_name=n.get("timezone",IST_ZONE_NAME)
        utc_at,ist_at=parse_ist_schedule(n["publish_at"],tz_name)
        if utc_at<now_utc-timedelta(minutes=5):
            raise ValueError("cannot schedule already-elapsed slot")
        if utc_at>now_utc+timedelta(days=SCHEDULE_HORIZON_DAYS):
            raise ValueError("slot exceeds 30-day scheduling horizon")
        ctype=n.get("content_type") or ("reel" if channel=="Instagram" else "short")
        video_sha=n["video"]["sha256"]
        dup=_check_durable_duplicate(table,channel,fp,video_sha)
        if dup:
            raise ValueError("asset or media already claimed: "+str(dup))
        if (channel,video_sha) in seen_media:
            raise ValueError("duplicate video already scheduled for channel")
        if (channel,ctype,utc_at.isoformat()) in seen_slots:
            raise ValueError("duplicate schedule slot for channel and content_type")
        if verify_media:
            if s3 is None:
                raise ValueError("s3 client required for media verification")
            for kind in ("video","cover"):
                ref=n[kind]
                mkey=(kind,ref["sha256"],ref["version_id"],ref["bytes"])
                if mkey not in verified_media:
                    native_object_stream_verify(s3,ref,kind)
                    verified_media.add(mkey)
        rw=int(n.get("recovery_window_minutes",DEFAULT_RECOVERY_WINDOW_MINUTES))
        recovery_deadline=utc_at+timedelta(minutes=rw)
        rec={
            "schema":1,
            "rev":0,
            "fingerprint":fp,
            "channel":channel,
            "content_type":ctype,
            "asset_id":n.get("asset_id") or fp[:12],
            "package_id":n.get("package_id"),
            "timezone":IST_ZONE_NAME,
            "publish_at_ist":ist_at.isoformat(),
            "publish_at_utc":utc_at.isoformat(),
            "recovery_window_minutes":rw,
            "recovery_deadline_utc":recovery_deadline.isoformat(),
            "video_sha256":video_sha,
            "cover_sha256":n["cover"]["sha256"],
            "state":"DUE" if utc_at<=now_utc else "SCHEDULED",
            "attempt_count":0,
            "max_attempts":DEFAULT_MAX_RETRY_ATTEMPTS,
            "next_retry_at_utc":None,
            "last_attempt_at_utc":None,
            "last_error_code":None,
            "last_error_detail":None,
            "provider_post_id":None,
            "thumbnail_applied":None,
            "container_id":None,
            "container_created_at_utc":None,
            "recovered_from_missed":False,
            "reconciled_at_utc":None,
            "created_at_utc":now_utc.isoformat(),
            "updated_at_utc":now_utc.isoformat(),
            "asset":a,
        }
        seen_media.add((channel,video_sha))
        seen_slots.add((channel,ctype,utc_at.isoformat()))
        pending.append((fp,rec))
    # Phase 2: Persist validated records (recovering cleanly if an identical unindexed orphan exists).
    for fp,rec in pending:
        try:
            _save_schedule_record(table,fp,rec,expected_rev=None)
        except ClientError as exc:
            if exc.response.get("Error",{}).get("Code")!="ConditionalCheckFailedException":
                raise
            _,orphan=_load_schedule_record(table,fp)
            if not orphan or orphan.get("asset")!=rec["asset"]:
                raise ValueError("existing unindexed schedule record conflicts with incoming asset")
        scheduled.append(fp)
    if scheduled:
        _save_schedule_index(table,index_row,existing_fps+scheduled,now)
    return {
        "status":"SCHEDULED" if scheduled else "ALREADY_SCHEDULED",
        "day":day,
        "scheduled_count":len(scheduled),
        "already_scheduled_count":len(already),
        "verified_media_objects":len(verified_media),
        "fingerprints":scheduled+already,
        "publication_authorized":False,
    }


def ingest_s3_content_package(table,day,now,s3,manifest_key,manifest_version_id=None):
    """Ingest and persistently schedule a complete approved content package manifest from private S3."""
    if not isinstance(manifest_key,str) or not manifest_key.startswith(NATIVE_PREFIX) or not manifest_key.endswith(".json") or ".." in manifest_key or len(manifest_key)>256:
        raise ValueError("invalid S3 package manifest key")
    args={"Bucket":NATIVE_BUCKET,"Key":manifest_key,"ExpectedBucketOwner":NATIVE_ACCOUNT}
    if manifest_version_id is not None:
        if not isinstance(manifest_version_id,str) or not 1<=len(manifest_version_id)<=1024 or manifest_version_id=="null":
            raise ValueError("invalid manifest version_id")
        args["VersionId"]=manifest_version_id
    obj=s3.get_object(**args)
    if obj.get("ContentLength",0)<=0 or obj["ContentLength"]>500_000:
        raise ValueError("package manifest exceeds bounded size")
    body=obj["Body"]
    try:
        raw=body.read(500_001)
    finally:
        body.close()
    if len(raw)>500_000:
        raise ValueError("package manifest exceeds bounded size")
    manifest=json.loads(raw.decode("utf-8"))
    if (not isinstance(manifest,dict) or manifest.get("schema")!=PACKAGE_SCHEMA
            or manifest.get("native_only") is not True or manifest.get("publora_fallback") is not False
            or manifest.get("timezone")!=IST_ZONE_NAME):
        raise ValueError("invalid native package manifest contract")
    bindings=manifest.get("account_bindings") or {}
    if (bindings.get("youtube_channel_id")!=YT_CHANNEL_ID
            or str(bindings.get("instagram_account_id"))!=IG_ACTOR_ID
            or str(bindings.get("instagram_handle","")).casefold()!="launchlayer.tech"):
        raise ValueError("package account binding mismatch")
    assets=manifest.get("assets")
    if not isinstance(assets,list) or not 1<=len(assets)<=100:
        raise ValueError("package requires 1..100 approved assets")
    if "assets_sha256" in manifest and manifest["assets_sha256"]!=digest(assets):
        raise ValueError("package manifest assets_sha256 mismatch")
    out=schedule_approved_assets(table,day,now,assets,digest(assets),s3=s3,verify_media=True)
    out["package_id"]=manifest.get("package_id")
    out["manifest_sha256"]=hashlib.sha256(raw).hexdigest()
    return out


def _youtube_access_token(ssm,http_fn,*,require_upload=True):
    try:
        param=ssm.get_parameter(Name="/launchlayer/youtube/oauth",WithDecryption=True)["Parameter"]
        if param.get("Type")!="SecureString":
            raise PublishFailure("CREDENTIALS_EXPIRED","YouTube SecureString credential required",retryable=False,uncertain=False)
        cfg=json.loads(param["Value"])
    except PublishFailure:
        raise
    except Exception:
        raise PublishFailure("CREDENTIALS_EXPIRED","YouTube OAuth credential unavailable",retryable=False,uncertain=False)
    scopes=set(str(cfg.get("scope","")).split())|set(cfg.get("scopes") or [])
    if require_upload and "https://www.googleapis.com/auth/youtube.upload" not in scopes:
        raise PublishFailure("INSUFFICIENT_PERMISSIONS","youtube.upload OAuth scope not configured",retryable=False,uncertain=False)
    if any(not isinstance(cfg.get(k),str) or not cfg[k] for k in ("client_id","client_secret","refresh_token")):
        raise PublishFailure("CREDENTIALS_EXPIRED","YouTube OAuth configuration incomplete",retryable=False,uncertain=False)
    try:
        token_res=http_fn(
            "https://oauth2.googleapis.com/token",
            {"Content-Type":"application/x-www-form-urlencoded"},
            urllib.parse.urlencode({"client_id":cfg["client_id"],"client_secret":cfg["client_secret"],
                                    "refresh_token":cfg["refresh_token"],"grant_type":"refresh_token"}).encode(),
        )
    except Exception as exc:
        raise _classify_http_error(exc,stage="pre_submit",platform="YouTube")
    access_token=token_res.get("access_token") if isinstance(token_res,dict) else None
    if not access_token:
        raise PublishFailure("CREDENTIALS_EXPIRED","YouTube token exchange returned no access_token",retryable=False,uncertain=False)
    try:
        ch=http_fn(f"{YT_CHANNELS_URL}?part=id&mine=true",{"Authorization":"Bearer "+access_token,"Accept":"application/json"})
    except Exception as exc:
        raise _classify_http_error(exc,stage="pre_submit",platform="YouTube")
    if [x.get("id") for x in (ch.get("items") or [])]!=[YT_CHANNEL_ID]:
        raise PublishFailure("INSUFFICIENT_PERMISSIONS","wrong YouTube brand channel",retryable=False,uncertain=False)
    return access_token


def _youtube_upload_thumbnail(access_token,vid,cover_bytes,cover_mime,raw_http_fn):
    try:
        url=f"{YT_THUMBNAIL_UPLOAD_URL}?videoId={urllib.parse.quote(vid)}&uploadType=media"
        status,_,raw=raw_http_fn(url,headers={"Authorization":"Bearer "+access_token,"Content-Type":cover_mime},data=cover_bytes,method="POST")
        parsed=json.loads(raw.decode("utf-8")) if raw else {}
        return 200<=status<300 and bool(parsed.get("items"))
    except Exception:
        return False


def _publish_youtube_scheduled(ssm,s3,asset,now,*,http_fn=None,raw_http_fn=None):
    """Native YouTube Data API v3 resumable upload + custom thumbnail upload + status readback."""
    http_fn=http_fn or _official_http
    raw_http_fn=raw_http_fn or _official_http_raw
    n=normalize_native_payload(asset)
    access_token=_youtube_access_token(ssm,http_fn,require_upload=True)
    try:
        cover_bytes,cover_mime,_=_read_verified_cover(s3,n["cover"])
        video_args,_,_=native_object_stream_verify(s3,n["video"],"video")
    except Exception as exc:
        if isinstance(exc,ClientError):
            code=exc.response.get("Error",{}).get("Code","")
            if code in ("AccessDenied","403"):
                raise PublishFailure("INSUFFICIENT_PERMISSIONS","S3 read denied for YouTube media",retryable=False,uncertain=False)
            if code in ("NoSuchKey","NoSuchVersion","404"):
                raise PublishFailure("INVALID_MEDIA","S3 media object missing",retryable=False,uncertain=False)
            raise PublishFailure("TRANSIENT_PRE_SUBMIT","S3 transient error: "+code,retryable=True,uncertain=False)
        raise PublishFailure("INVALID_MEDIA","YouTube media verification failed: "+type(exc).__name__,retryable=False,uncertain=False)
    ctype=n.get("content_type","short")
    description=_compose_platform_text(n["copy"],asset,5000,suffix="#Shorts" if ctype=="short" else "")
    meta={
        "snippet":{
            "title":n["title"].strip()[:100],
            "description":description,
            "categoryId":"28",
            "tags":n["tags"],
        },
        "status":{
            "privacyStatus":"public",
            "selfDeclaredMadeForKids":False,
            "containsSyntheticMedia":True,
        },
    }
    meta_bytes=json.dumps(meta,ensure_ascii=False).encode("utf-8")
    total_size=n["video"]["bytes"]
    try:
        status,resp_headers,_=raw_http_fn(
            YT_RESUMABLE_UPLOAD_URL,
            headers={
                "Authorization":"Bearer "+access_token,
                "Content-Type":"application/json; charset=UTF-8",
                "X-Upload-Content-Length":str(total_size),
                "X-Upload-Content-Type":"video/mp4",
            },
            data=meta_bytes,
            method="POST",
        )
    except Exception as exc:
        raise _classify_http_error(exc,stage="pre_submit",platform="YouTube")
    upload_uri=resp_headers.get("location")
    parsed_uri=urllib.parse.urlparse(upload_uri or "")
    if parsed_uri.scheme!="https" or parsed_uri.hostname not in ("www.googleapis.com","upload.googleapis.com"):
        raise PublishFailure("TRANSIENT_PRE_SUBMIT",f"YouTube resumable session missing valid Google Location (HTTP {status})",retryable=True,uncertain=False)

    # Stream exact 256 KiB-aligned (8 MiB) chunks from S3 to YouTube resumable upload URI.
    # Non-final chunks expect HTTP 308 Resume Incomplete; final chunk transitions into post_submit.
    obj=s3.get_object(**video_args,ExpectedBucketOwner=NATIVE_ACCOUNT)
    body=obj["Body"]
    offset=0
    final_raw=b""
    try:
        while offset<total_size:
            target_len=min(YOUTUBE_CHUNK_SIZE,total_size-offset)
            parts=[]; got=0
            while got<target_len:
                part=body.read(target_len-got)
                if not part:
                    break
                parts.append(part); got+=len(part)
            chunk=b"".join(parts)
            if len(chunk)!=target_len:
                raise PublishFailure("INVALID_MEDIA","unexpected EOF reading video from S3",retryable=False,uncertain=False)
            end=offset+len(chunk)-1
            is_final=(offset+len(chunk))>=total_size
            stage="post_submit" if is_final else "pre_submit"
            try:
                ustatus,_,uraw=raw_http_fn(
                    upload_uri,
                    headers={
                        "Authorization":"Bearer "+access_token,
                        "Content-Type":"video/mp4",
                        "Content-Length":str(len(chunk)),
                        "Content-Range":f"bytes {offset}-{end}/{total_size}",
                    },
                    data=chunk,
                    method="PUT",
                )
            except Exception as exc:
                raise _classify_http_error(exc,stage=stage,platform="YouTube")
            offset+=len(chunk)
            if is_final:
                final_raw=uraw
                if ustatus not in (200,201):
                    raise PublishFailure("POST_SUBMIT_UNCERTAIN",f"YouTube final upload status {ustatus}",retryable=False,uncertain=True)
            elif ustatus!=308:
                raise PublishFailure("TRANSIENT_PRE_SUBMIT",f"YouTube chunk upload unexpected status {ustatus}",retryable=True,uncertain=False)
    finally:
        body.close()

    try:
        uploaded=json.loads(final_raw.decode("utf-8")) if final_raw else {}
    except Exception:
        raise PublishFailure("POST_SUBMIT_UNCERTAIN","YouTube upload returned non-JSON response",retryable=False,uncertain=True)
    vid=uploaded.get("id")
    if not isinstance(vid,str) or not re.fullmatch(r"[A-Za-z0-9_-]{11}",vid):
        raise PublishFailure("POST_SUBMIT_UNCERTAIN","YouTube upload response missing video id",retryable=False,uncertain=True)

    thumb_ok=_youtube_upload_thumbnail(access_token,vid,cover_bytes,cover_mime,raw_http_fn)
    try:
        v=http_fn(f"{YT_VIDEO_LIST}?part=snippet,status,processingDetails&id={vid}",{"Authorization":"Bearer "+access_token,"Accept":"application/json"})
        items=v.get("items") or []
        if (len(items)==1 and items[0].get("id")==vid
                and items[0].get("snippet",{}).get("channelId")==YT_CHANNEL_ID
                and items[0].get("status",{}).get("privacyStatus")=="public"
                and items[0].get("status",{}).get("uploadStatus")=="processed"):
            return {"status":"PUBLISHED","provider_post_id":vid,"thumbnail_applied":thumb_ok}
    except Exception:
        pass
    return {"status":"SUBMITTED","provider_post_id":vid,"thumbnail_applied":thumb_ok}


def _instagram_auth_and_verify(ssm,http_fn):
    try:
        param=ssm.get_parameter(Name="/launchlayer/instagram/access-token",WithDecryption=True)["Parameter"]
        if param.get("Type")!="SecureString":
            raise PublishFailure("CREDENTIALS_EXPIRED","Instagram SecureString credential required",retryable=False,uncertain=False)
        token,base,graph=_instagram_credential(param["Value"])
        if not token:
            raise PublishFailure("CREDENTIALS_EXPIRED","Instagram access token missing or malformed",retryable=False,uncertain=False)
    except PublishFailure:
        raise
    except Exception:
        raise PublishFailure("CREDENTIALS_EXPIRED","Instagram credential unavailable",retryable=False,uncertain=False)
    try:
        if graph:
            actor=http_fn(f"{base}{IG_ACTOR_ID}?fields=id,username",{"Authorization":"Bearer "+token,"Accept":"application/json"})
            actor_id=actor.get("id")
        else:
            actor=http_fn(f"{IG_GRAPH_BASE}me?fields=user_id,username",{"Authorization":"Bearer "+token,"Accept":"application/json"})
            actor_id=actor.get("user_id")
    except Exception as exc:
        raise _classify_http_error(exc,stage="pre_submit",platform="Instagram")
    if str(actor_id)!=IG_ACTOR_ID or str(actor.get("username","")).casefold()!="launchlayer.tech":
        raise PublishFailure("INSUFFICIENT_PERMISSIONS","wrong Instagram account binding",retryable=False,uncertain=False)
    return token,base,graph


def _publish_instagram_scheduled(ssm,s3,asset,now,*,http_fn=None,sleep=time.sleep):
    """Native Instagram Reels container creation, polling, and publication with uncertainty safety."""
    http_fn=http_fn or _official_http
    n=normalize_native_payload(asset)
    token,base,_=_instagram_auth_and_verify(ssm,http_fn)
    try:
        video_args,_,_=native_object_stream_verify(s3,n["video"],"video")
        cover_args,_,_=native_object_stream_verify(s3,n["cover"],"cover")
        media_url=s3.generate_presigned_url("get_object",Params=video_args,ExpiresIn=3600)
        cover_url=s3.generate_presigned_url("get_object",Params=cover_args,ExpiresIn=3600)
    except Exception as exc:
        if isinstance(exc,ClientError):
            code=exc.response.get("Error",{}).get("Code","")
            if code in ("AccessDenied","403"):
                raise PublishFailure("INSUFFICIENT_PERMISSIONS","S3 read denied for Instagram media",retryable=False,uncertain=False)
            if code in ("NoSuchKey","NoSuchVersion","404"):
                raise PublishFailure("INVALID_MEDIA","S3 media object missing",retryable=False,uncertain=False)
            raise PublishFailure("TRANSIENT_PRE_SUBMIT","S3 transient error: "+code,retryable=True,uncertain=False)
        raise PublishFailure("INVALID_MEDIA","Instagram media verification failed: "+type(exc).__name__,retryable=False,uncertain=False)
    if not isinstance(media_url,str) or not media_url.startswith("https://") or not isinstance(cover_url,str) or not cover_url.startswith("https://"):
        raise PublishFailure("INVALID_MEDIA","presigned HTTPS URLs required",retryable=False,uncertain=False)
    caption=_compose_platform_text(n["copy"],asset,2200)
    try:
        container=http_fn(
            f"{base}{IG_ACTOR_ID}/media",
            {"Content-Type":"application/x-www-form-urlencoded","Authorization":"Bearer "+token},
            urllib.parse.urlencode({"media_type":"REELS","video_url":media_url,"cover_url":cover_url,"caption":caption,"share_to_feed":"true"}).encode(),
        )
    except Exception as exc:
        raise _classify_http_error(exc,stage="pre_submit",platform="Instagram")
    cid=str(container.get("id","")) if isinstance(container,dict) else ""
    if not IG_CONTAINER_ID.fullmatch(cid):
        raise PublishFailure("TRANSIENT_PRE_SUBMIT","Instagram container id missing",retryable=True,uncertain=False)
    return _instagram_finish_scheduled(token,base,cid,http_fn,sleep)


def _instagram_finish_scheduled(token,base,cid,http_fn,sleep):
    code="UNKNOWN"
    for attempt in range(IG_STATUS_ATTEMPTS):
        if attempt:
            sleep(IG_STATUS_INTERVAL)
        try:
            code=_instagram_container_status(token,cid,http_fn,base)
        except Exception:
            code="UNKNOWN"
        if code not in ("IN_PROGRESS","UNKNOWN"):
            break
    if code in ("ERROR","EXPIRED"):
        raise PublishFailure("TRANSIENT_PRE_SUBMIT","Instagram container "+code,retryable=True,uncertain=False,container_id=cid)
    if code=="PUBLISHED":
        raise PublishFailure("POST_SUBMIT_UNCERTAIN","Instagram container already published; reconcile receipt",retryable=False,uncertain=True,container_id=cid)
    if code!="FINISHED":
        return {"status":"CONTAINER_PENDING","container_id":cid,"reason":"Instagram container processing"}
    try:
        pub=http_fn(
            f"{base}{IG_ACTOR_ID}/media_publish",
            {"Content-Type":"application/x-www-form-urlencoded","Authorization":"Bearer "+token},
            urllib.parse.urlencode({"creation_id":cid}).encode(),
        )
    except Exception as exc:
        pf=_classify_http_error(exc,stage="post_submit",platform="Instagram")
        pf.container_id=cid
        raise pf
    pid=str(pub.get("id","")) if isinstance(pub,dict) else ""
    if not pid:
        raise PublishFailure("POST_SUBMIT_UNCERTAIN","Instagram media_publish response missing id",retryable=False,uncertain=True,container_id=cid)
    return {"status":"PUBLISHED","provider_post_id":pid,"container_id":cid}


def _set_channel_delivery_state(table,channel,status,fp,day,now,*,provider_post_id=None):
    """Synchronize channel-level delivery-state-v1#<Channel> so legacy and scheduled lanes share uncertainty freezes."""
    item={"pk":f"nickfury#autonomy#delivery-state-v1#{channel}","status":status,"channel":channel,"fingerprint":fp,"day":day,"updated_at":now.astimezone(timezone.utc).isoformat()}
    if provider_post_id:
        item["provider_post_id"]=provider_post_id
    if status!="UNCERTAIN":
        item["expires"]=int(now.timestamp())+TTL
    table.put_item(Item=item)


def reconcile_scheduled_item(table,ssm,record,day,now,*,http_fn=None,sleep=time.sleep,allow_publish=False):
    """Read-only reconciliation for SUBMITTED, CONTAINER_PENDING, or UNCERTAIN scheduled items.
    Never publishes when allow_publish=False; never blindly replays an uncertain submission."""
    http_fn=http_fn or _official_http
    state=record["state"]; channel=record["channel"]; fp=record["fingerprint"]; vsha=record["video_sha256"]
    now_utc=now.astimezone(timezone.utc)
    if state not in ("SUBMITTED","CONTAINER_PENDING","UNCERTAIN"):
        return {"status":state,"reconciled":False}
    expected_rev=int(record["rev"])
    if channel=="YouTube":
        try:
            token=_youtube_access_token(ssm,http_fn,require_upload=False)
        except PublishFailure as pf:
            record_alert(table,now,code=pf.code,severity="CRITICAL",channel=channel,fingerprint=fp,detail=pf.detail)
            return {"status":"RECONCILIATION_REQUIRED","reason":pf.code}
        headers={"Authorization":"Bearer "+token,"Accept":"application/json"}
        vid=record.get("provider_post_id")
        if not vid and state=="UNCERTAIN":
            # Look up recent uploads on the exact brand channel to recover genuine receipt without re-uploading.
            try:
                ch=http_fn(f"{YT_CHANNELS_URL}?part=contentDetails&mine=true",headers)
                uploads=ch["items"][0]["contentDetails"]["relatedPlaylists"]["uploads"]
                pl=http_fn(f"{YT_PLAYLIST_ITEMS_URL}?part=snippet&playlistId={urllib.parse.quote(uploads)}&maxResults=10",headers)
                expected_title=record["asset"]["native_payload"]["title"].strip()[:100]
                ref_ts=_parse_provider_ts(record.get("last_attempt_at_utc") or record["publish_at_utc"])
                for item in pl.get("items") or []:
                    sn=item.get("snippet") or {}
                    pub_raw=sn.get("publishedAt","")
                    cand_vid=(sn.get("resourceId") or {}).get("videoId")
                    if sn.get("title")==expected_title and isinstance(cand_vid,str) and re.fullmatch(r"[A-Za-z0-9_-]{11}",cand_vid):
                        pub_dt=_parse_provider_ts(pub_raw)
                        if ref_ts-timedelta(minutes=5)<=pub_dt<=ref_ts+timedelta(minutes=60):
                            vid=cand_vid
                            break
            except Exception:
                return {"status":"RECONCILIATION_REQUIRED","reason":"youtube uploads lookup unavailable"}
        if not vid:
            return {"status":"RECONCILIATION_REQUIRED","reason":"uncertain YouTube upload not found on channel; manual verification required"}
        try:
            data=http_fn(f"{YT_VIDEO_LIST}?part=snippet,status,processingDetails&id={vid}",headers)
        except Exception:
            return {"status":"RECONCILIATION_REQUIRED","reason":"youtube status readback unavailable"}
        items=data.get("items") or []
        if len(items)!=1 or items[0].get("id")!=vid or items[0].get("snippet",{}).get("channelId")!=YT_CHANNEL_ID:
            return {"status":"RECONCILIATION_REQUIRED","reason":"youtube video receipt mismatch"}
        st=items[0].get("status") or {}
        up=st.get("uploadStatus")
        if up=="processed" and st.get("privacyStatus")=="public":
            record["state"]="PUBLISHED"
            record["provider_post_id"]=vid
            record["reconciled_at_utc"]=now_utc.isoformat()
            record["updated_at_utc"]=now_utc.isoformat()
            _set_durable_locks(table,channel,fp,vsha,day,now,"PUBLISHED",provider_post_id=vid)
            _set_channel_delivery_state(table,channel,"PUBLISHED",fp,day,now,provider_post_id=vid)
            _save_schedule_record(table,fp,record,expected_rev=expected_rev)
            try:save_used_fingerprint(table,channel,fp,now)
            except Exception:pass
            return {"status":"PUBLISHED","provider_post_id":vid,"reconciled":True}
        if up in ("failed","rejected","deleted"):
            record["state"]="FAILED_TERMINAL"
            record["provider_post_id"]=vid
            record["last_error_code"]="YOUTUBE_UPLOAD_"+str(up).upper()
            record["reconciled_at_utc"]=now_utc.isoformat()
            record["updated_at_utc"]=now_utc.isoformat()
            _save_schedule_record(table,fp,record,expected_rev=expected_rev)
            record_alert(table,now,code="TERMINAL_FAILURE",severity="CRITICAL",channel=channel,fingerprint=fp,detail=f"YouTube upload status {up}")
            return {"status":"FAILED_TERMINAL","provider_post_id":vid,"reconciled":True}
        if state=="UNCERTAIN":
            record["state"]="SUBMITTED"
            record["provider_post_id"]=vid
            record["reconciled_at_utc"]=now_utc.isoformat()
            record["updated_at_utc"]=now_utc.isoformat()
            _set_durable_locks(table,channel,fp,vsha,day,now,"SUBMITTED",provider_post_id=vid)
            _set_channel_delivery_state(table,channel,"SUBMITTED",fp,day,now,provider_post_id=vid)
            _save_schedule_record(table,fp,record,expected_rev=expected_rev)
        return {"status":"SUBMITTED","provider_post_id":vid,"reconciled":True}

    # Instagram reconciliation
    cid=record.get("container_id")
    if not isinstance(cid,str) or not IG_CONTAINER_ID.fullmatch(cid):
        return {"status":"RECONCILIATION_REQUIRED","reason":"missing Instagram container_id"}
    try:
        token,base,_=_instagram_auth_and_verify(ssm,http_fn)
    except PublishFailure as pf:
        record_alert(table,now,code=pf.code,severity="CRITICAL",channel=channel,fingerprint=fp,detail=pf.detail)
        return {"status":"RECONCILIATION_REQUIRED","reason":pf.code}
    try:
        code=_instagram_container_status(token,cid,http_fn,base)
    except Exception:
        return {"status":"RECONCILIATION_REQUIRED","reason":"instagram container lookup unavailable"}
    if code=="PUBLISHED":
        # Recover exact media post ID via recent IG account media readback.
        try:
            recent=http_fn(f"{base}{IG_ACTOR_ID}/media?fields=id,caption,timestamp,media_type&limit=10",{"Authorization":"Bearer "+token,"Accept":"application/json"})
            expected_caption=_compose_platform_text(record["asset"]["native_payload"]["copy"],record["asset"],2200)
            ref_ts=_parse_provider_ts(record.get("container_created_at_utc") or record["publish_at_utc"])
            matched_id=None
            for item in recent.get("data") or []:
                cap=str(item.get("caption",""))
                ts_raw=str(item.get("timestamp",""))
                if cap==expected_caption and item.get("id"):
                    if ts_raw:
                        ts_dt=_parse_provider_ts(ts_raw)
                        if not (ref_ts-timedelta(minutes=5)<=ts_dt<=now_utc+timedelta(minutes=5)):
                            continue
                    matched_id=str(item["id"])
                    break
            if matched_id:
                record["state"]="PUBLISHED"
                record["provider_post_id"]=matched_id
                record["reconciled_at_utc"]=now_utc.isoformat()
                record["updated_at_utc"]=now_utc.isoformat()
                _set_durable_locks(table,channel,fp,vsha,day,now,"PUBLISHED",provider_post_id=matched_id,container_id=cid)
                _set_channel_delivery_state(table,channel,"PUBLISHED",fp,day,now,provider_post_id=matched_id)
                _save_schedule_record(table,fp,record,expected_rev=expected_rev)
                try:save_used_fingerprint(table,channel,fp,now)
                except Exception:pass
                return {"status":"PUBLISHED","provider_post_id":matched_id,"reconciled":True}
        except Exception:
            pass
        return {"status":"RECONCILIATION_REQUIRED","reason":"instagram container published; post id not yet matched"}
    if state=="UNCERTAIN":
        return {"status":"RECONCILIATION_REQUIRED","reason":f"uncertain Instagram publish (container={code}); manual verification required"}
    # state == CONTAINER_PENDING
    created_raw=record.get("container_created_at_utc")
    expired=False
    created_day=None
    try:
        created_dt=_parse_provider_ts(created_raw)
        created_day=created_dt.astimezone(IST).date().isoformat()
        expired=now_utc-created_dt>=IG_CONTAINER_TTL
    except Exception:
        expired=True
    if expired or code in ("ERROR","EXPIRED"):
        record["attempt_count"]=int(record.get("attempt_count",0))+1
        record["container_id"]=None
        record["container_created_at_utc"]=None
        record["updated_at_utc"]=now_utc.isoformat()
        _set_durable_locks(table,channel,fp,vsha,day,now,"RELEASED")
        if created_day==day:
            _release_channel_quota(table,day,channel,now)
        if record["attempt_count"]>=int(record.get("max_attempts",DEFAULT_MAX_RETRY_ATTEMPTS)):
            record["state"]="FAILED_TERMINAL"
            record["last_error_code"]="RETRY_EXHAUSTED"
            record["last_error_detail"]="Instagram container "+("EXPIRED" if expired else code)
            _save_schedule_record(table,fp,record,expected_rev=expected_rev)
            record_alert(table,now,code="RETRY_EXHAUSTED",severity="CRITICAL",channel=channel,fingerprint=fp,detail=record["last_error_detail"])
            return {"status":"FAILED_TERMINAL","reason":"RETRY_EXHAUSTED","reconciled":True}
        backoff=_next_backoff_seconds(record["attempt_count"])
        record["state"]="RETRY_SCHEDULED"
        record["next_retry_at_utc"]=(now_utc+timedelta(seconds=backoff)).isoformat()
        record["last_error_code"]="CONTAINER_"+("EXPIRED" if expired else code)
        _save_schedule_record(table,fp,record,expected_rev=expected_rev)
        return {"status":"RETRY_SCHEDULED","next_retry_at_utc":record["next_retry_at_utc"],"reconciled":True}
    if code=="FINISHED":
        if not allow_publish:
            return {"status":"CONTAINER_FINISHED_HOLD","container_id":cid,"reconciled":False,"publication_authorized":False}
        try:
            out=_instagram_finish_scheduled(token,base,cid,http_fn,sleep)
            record["state"]="PUBLISHED"
            record["provider_post_id"]=out["provider_post_id"]
            record["reconciled_at_utc"]=now_utc.isoformat()
            record["updated_at_utc"]=now_utc.isoformat()
            _set_durable_locks(table,channel,fp,vsha,day,now,"PUBLISHED",provider_post_id=out["provider_post_id"],container_id=cid)
            _set_channel_delivery_state(table,channel,"PUBLISHED",fp,day,now,provider_post_id=out["provider_post_id"])
            _save_schedule_record(table,fp,record,expected_rev=expected_rev)
            try:save_used_fingerprint(table,channel,fp,now)
            except Exception:pass
            return {"status":"PUBLISHED","provider_post_id":out["provider_post_id"],"reconciled":True}
        except PublishFailure as pf:
            if pf.uncertain:
                record["state"]="UNCERTAIN"
                record["last_error_code"]=pf.code
                record["last_error_detail"]=pf.detail
                record["updated_at_utc"]=now_utc.isoformat()
                _set_durable_locks(table,channel,fp,vsha,day,now,"UNCERTAIN",container_id=cid)
                _set_channel_delivery_state(table,channel,"UNCERTAIN",fp,day,now)
                _save_schedule_record(table,fp,record,expected_rev=expected_rev)
                record_alert(table,now,code="UNCERTAIN_OUTCOME",severity="CRITICAL",channel=channel,fingerprint=fp,detail=pf.detail)
                return {"status":"UNCERTAIN","reason":pf.detail,"reconciled":True}
            return {"status":"RECONCILIATION_REQUIRED","reason":pf.detail}
    return {"status":"CONTAINER_PENDING","container_id":cid,"reconciled":False}


def reconcile_scheduled_queue(table,ssm,day,now,*,http_fn=None,sleep=time.sleep,allow_publish=False):
    _,fps=_load_schedule_index(table)
    outcomes={}
    for fp in fps:
        _,rec=_load_schedule_record(table,fp)
        if not rec or rec.get("state") not in ("SUBMITTED","CONTAINER_PENDING","UNCERTAIN"):
            continue
        outcomes[fp]=reconcile_scheduled_item(table,ssm,rec,day,now,http_fn=http_fn,sleep=sleep,allow_publish=allow_publish)
    return {"status":"RECONCILED","day":day,"checked":len(outcomes),"outcomes":outcomes,"publication_authorized":False}


def schedule_status(table,now):
    """Read-only view of persistent multi-day schedule records, platform readiness, and recent alerts."""
    _,fps=_load_schedule_index(table)
    counts={}; items=[]
    for fp in fps:
        _,rec=_load_schedule_record(table,fp)
        if not rec:
            continue
        st=rec["state"]
        counts[st]=counts.get(st,0)+1
        items.append({
            "fingerprint":fp,
            "asset_id":rec.get("asset_id"),
            "package_id":rec.get("package_id"),
            "channel":rec["channel"],
            "content_type":rec.get("content_type"),
            "timezone":rec.get("timezone",IST_ZONE_NAME),
            "publish_at_ist":rec["publish_at_ist"],
            "publish_at_utc":rec["publish_at_utc"],
            "recovery_deadline_utc":rec.get("recovery_deadline_utc"),
            "state":st,
            "attempt_count":rec.get("attempt_count",0),
            "max_attempts":rec.get("max_attempts",DEFAULT_MAX_RETRY_ATTEMPTS),
            "next_retry_at_utc":rec.get("next_retry_at_utc"),
            "provider_post_id":rec.get("provider_post_id"),
            "thumbnail_applied":rec.get("thumbnail_applied"),
            "recovered_from_missed":rec.get("recovered_from_missed",False),
            "last_error_code":rec.get("last_error_code"),
        })
    day=now.astimezone(IST).date().isoformat()
    arow=table.get_item(Key={"pk":ALERT_PREFIX+day},ConsistentRead=True).get("Item") or {}
    alerts=json.loads(arow["data"]) if arow.get("data") else []
    return {
        "status":"OBSERVED",
        "day":day,
        "timezone":IST_ZONE_NAME,
        "budget_fresh":native_budget_ok(table,now),
        "counts":counts,
        "items":items,
        "alerts_today":alerts,
        "publication_authorized":False,
    }


def run_scheduled_queue(table,ssm,day,now,*,http_request=None,raw_http_request=None,legacy_disabled=False,config=None,sleep=None,s3=None):
    """Execute due, missed-recoverable, and backoff-ready scheduled items independently per platform."""
    if os.environ.get("AUTONOMY_ENABLED")!="true" or os.environ.get("AUTO_PUBLISH_ENABLED")!="true":
        return {"status":"DISABLED","published":0,"channels":{}}
    if not legacy_disabled:
        return {"status":"BLOCKED","reason":"legacy publisher must be disabled (single-writer rule)","published":0,"channels":{}}
    if config is None:
        cfg_row=table.get_item(Key={"pk":"nickfury#autonomy#config-v1"},ConsistentRead=True).get("Item") or {}
        if not cfg_row.get("data"):
            return {"status":"DISABLED","reason":"autonomy config missing","published":0,"channels":{}}
        config=json.loads(cfg_row["data"])
    if not config.get("global_enabled") or config.get("kill_switch") or not config.get("social",{}).get("auto_publish_enabled"):
        return {"status":"BLOCKED" if config.get("kill_switch") else "DISABLED","published":0,"channels":{}}

    now_utc=now.astimezone(timezone.utc)
    http_fn=http_request or _official_http
    raw_http_fn=raw_http_request or _official_http_raw
    sleep=sleep or time.sleep
    _,fps=_load_schedule_index(table)
    by_channel={"YouTube":[],"Instagram":[]}
    for fp in fps:
        _,rec=_load_schedule_record(table,fp)
        if rec and rec.get("channel") in by_channel:
            by_channel[rec["channel"]].append(rec)

    published=0
    channel_results={}
    platform_outcomes={}

    for channel in ("YouTube","Instagram"):
        ch_cfg=config.get("social",{}).get("channels",{}).get(channel,{})
        if ch_cfg.get("paused") is True:
            channel_results[channel]={"status":"PAUSED","items":[]}; continue
        if not ch_cfg.get("enabled"):
            channel_results[channel]={"status":"DISABLED","items":[]}; continue
        records=sorted(by_channel[channel],key=lambda r:(r["publish_at_utc"],r["fingerprint"]))
        outcomes=[]
        channel_failed=False
        channel_published=0
        channel_frozen=False
        ch_state=table.get_item(Key={"pk":f"nickfury#autonomy#delivery-state-v1#{channel}"},ConsistentRead=True).get("Item") or {}
        if ch_state.get("status")=="UNCERTAIN" and not any(r["fingerprint"]==ch_state.get("fingerprint") for r in records):
            channel_results[channel]={"status":"RECONCILIATION_REQUIRED","published":0,"items":[],"reason":"external uncertain channel delivery"}
            platform_outcomes[channel]={"published":0,"failed":True}
            continue
        # Pass 1: Reconcile all in-flight / uncertain items on this channel before publishing any new slot.
        for rec in records:
            fp=rec["fingerprint"]; st=rec["state"]
            if st not in ("SUBMITTED","CONTAINER_PENDING","UNCERTAIN"):
                continue
            can_finish=False
            if st=="CONTAINER_PENDING":
                try:
                    deadline_utc=_parse_provider_ts(rec["recovery_deadline_utc"])
                    validated=validate_approved_assets([rec["asset"]])[0]
                    can_finish=(validated["fingerprint"]==fp and now_utc<=deadline_utc and native_budget_ok(table,now))
                except Exception:
                    can_finish=False
            r_out=reconcile_scheduled_item(table,ssm,rec,day,now,http_fn=http_fn,sleep=sleep,allow_publish=can_finish)
            outcomes.append({"fingerprint":fp,**r_out})
            if r_out.get("status")=="PUBLISHED":
                published+=1; channel_published+=1
            elif r_out.get("status") in ("UNCERTAIN","RECONCILIATION_REQUIRED"):
                channel_frozen=True; channel_failed=True
        if channel_frozen:
            channel_results[channel]={"status":"RECONCILIATION_REQUIRED","published":channel_published,"items":outcomes}
            platform_outcomes[channel]={"published":channel_published,"failed":True}
            continue
        # Pass 2: Execute due, recovering, or backoff-ready slots on this channel.
        for rec in records:
            fp=rec["fingerprint"]; st=rec["state"]; vsha=rec["video_sha256"]
            if st in ("PUBLISHED","FAILED_TERMINAL","MISSED_EXPIRED","SUBMITTED","CONTAINER_PENDING","UNCERTAIN"):
                continue
            due_utc=datetime.fromisoformat(rec["publish_at_utc"].replace("Z","+00:00"))
            deadline_utc=datetime.fromisoformat(rec["recovery_deadline_utc"].replace("Z","+00:00"))
            if now_utc<due_utc:
                continue
            if now_utc>deadline_utc:
                expected_rev=int(rec["rev"])
                rec["state"]="MISSED_EXPIRED"
                rec["last_error_code"]="MISSED_SCHEDULE"
                rec["last_error_detail"]="Recovery window elapsed without publication"
                rec["updated_at_utc"]=now_utc.isoformat()
                try:
                    _save_schedule_record(table,fp,rec,expected_rev=expected_rev)
                except ClientError:
                    continue
                record_alert(table,now,code="MISSED_SCHEDULE",severity="CRITICAL",channel=channel,fingerprint=fp,
                             detail=f"Scheduled slot {rec['publish_at_ist']} missed past recovery deadline")
                outcomes.append({"fingerprint":fp,"status":"MISSED_EXPIRED"})
                channel_failed=True
                continue
            if st=="RETRY_SCHEDULED":
                retry_at=datetime.fromisoformat(rec["next_retry_at_utc"].replace("Z","+00:00"))
                if now_utc<retry_at:
                    outcomes.append({"fingerprint":fp,"status":"RETRY_WAITING","next_retry_at_utc":rec["next_retry_at_utc"]})
                    continue

            # Re-verify approval, fingerprint integrity, and fresh budget immediately before execution.
            try:
                validated=validate_approved_assets([rec["asset"]])[0]
                if validated["fingerprint"]!=fp:
                    raise ValueError("approval fingerprint mismatch")
            except ValueError as exc:
                expected_rev=int(rec["rev"])
                rec["state"]="FAILED_TERMINAL"
                rec["last_error_code"]="AUTHORIZATION_REJECTED"
                rec["last_error_detail"]=str(exc)[:240]
                rec["updated_at_utc"]=now_utc.isoformat()
                _save_schedule_record(table,fp,rec,expected_rev=expected_rev)
                record_alert(table,now,code="TERMINAL_FAILURE",severity="CRITICAL",channel=channel,fingerprint=fp,detail=rec["last_error_detail"])
                outcomes.append({"fingerprint":fp,"status":"FAILED_TERMINAL","reason":"AUTHORIZATION_REJECTED"})
                channel_failed=True
                continue

            if not native_budget_ok(table,now):
                outcomes.append({"fingerprint":fp,"status":"BLOCKED","reason":"fresh verified budget required"})
                continue

            dup=_check_durable_duplicate(table,channel,fp,vsha)
            if dup:
                outcomes.append({"fingerprint":fp,"status":"DUPLICATE_BLOCKED","reason":dup})
                continue

            daily_cap=min(5,max(1,int(ch_cfg.get("daily_cap",2))))
            if not _reserve_channel_quota(table,day,channel,daily_cap,now):
                outcomes.append({"fingerprint":fp,"status":"DAILY_CAP_REACHED"})
                break

            claimed,claim_err=_claim_durable_locks(table,channel,fp,vsha,day,now)
            if not claimed:
                _release_channel_quota(table,day,channel,now)
                outcomes.append({"fingerprint":fp,"status":claim_err})
                continue

            if s3 is None:
                import boto3
                s3=boto3.client("s3",region_name="ap-south-1")

            expected_rev=int(rec["rev"])
            is_recovery=(now_utc-due_utc)>=timedelta(minutes=30)
            rec["last_attempt_at_utc"]=now_utc.isoformat()
            rec["recovered_from_missed"]=bool(rec.get("recovered_from_missed") or is_recovery)
            idemp_key=digest({"lane":"social_publish","channel":channel,"fingerprint":fp})
            try:
                if channel=="YouTube":
                    out=_publish_youtube_scheduled(ssm,s3,validated,now,http_fn=http_fn,raw_http_fn=raw_http_fn)
                else:
                    out=_publish_instagram_scheduled(ssm,s3,validated,now,http_fn=http_fn,sleep=sleep)
                final_st=out["status"]
                rec["state"]=final_st
                rec["provider_post_id"]=out.get("provider_post_id")
                rec["thumbnail_applied"]=out.get("thumbnail_applied")
                rec["container_id"]=out.get("container_id")
                if final_st=="CONTAINER_PENDING":
                    rec["container_created_at_utc"]=now_utc.isoformat()
                rec["last_error_code"]=None
                rec["last_error_detail"]=None
                rec["updated_at_utc"]=now_utc.isoformat()
                _set_durable_locks(table,channel,fp,vsha,day,now,final_st,
                                   provider_post_id=out.get("provider_post_id"),container_id=out.get("container_id"))
                _set_channel_delivery_state(table,channel,final_st,fp,day,now,provider_post_id=out.get("provider_post_id"))
                _save_schedule_record(table,fp,rec,expected_rev=expected_rev)
                if final_st=="PUBLISHED":
                    published+=1; channel_published+=1
                    try:save_used_fingerprint(table,channel,fp,now)
                    except Exception:pass
                _autonomy_log(table,now,idempotency_key=idemp_key,channel=channel,action="scheduled_publish",
                              target_hash=fp,status="EXECUTED" if final_st=="PUBLISHED" else final_st,
                              detail=f"{channel} {rec.get('content_type')} {final_st}")
                outcomes.append({"fingerprint":fp,"recovered":is_recovery,**out})
            except PublishFailure as pf:
                rec["last_error_code"]=pf.code
                rec["last_error_detail"]=pf.detail
                rec["updated_at_utc"]=now_utc.isoformat()
                if pf.uncertain:
                    # NEVER retry uncertain post-submission outcomes until reconciled!
                    rec["state"]="UNCERTAIN"
                    if pf.container_id:
                        rec["container_id"]=pf.container_id
                        rec["container_created_at_utc"]=rec.get("container_created_at_utc") or now_utc.isoformat()
                    _set_durable_locks(table,channel,fp,vsha,day,now,"UNCERTAIN",container_id=pf.container_id)
                    _set_channel_delivery_state(table,channel,"UNCERTAIN",fp,day,now)
                    _save_schedule_record(table,fp,rec,expected_rev=expected_rev)
                    record_alert(table,now,code="UNCERTAIN_OUTCOME",severity="CRITICAL",channel=channel,fingerprint=fp,detail=pf.detail)
                    _autonomy_log(table,now,idempotency_key=idemp_key,channel=channel,action="publish_uncertain",target_hash=fp,status="UNCERTAIN",detail=pf.detail)
                    outcomes.append({"fingerprint":fp,"status":"UNCERTAIN","reason":pf.code})
                    channel_failed=True
                    break
                elif pf.retryable:
                    # Verified pre-submission transient error: release claim & quota and apply bounded exponential backoff.
                    _set_durable_locks(table,channel,fp,vsha,day,now,"RELEASED")
                    _release_channel_quota(table,day,channel,now)
                    rec["attempt_count"]=int(rec.get("attempt_count",0))+1
                    if rec["attempt_count"]>=int(rec.get("max_attempts",DEFAULT_MAX_RETRY_ATTEMPTS)):
                        rec["state"]="FAILED_TERMINAL"
                        rec["last_error_code"]="RETRY_EXHAUSTED"
                        _save_schedule_record(table,fp,rec,expected_rev=expected_rev)
                        record_alert(table,now,code="RETRY_EXHAUSTED",severity="CRITICAL",channel=channel,fingerprint=fp,detail=pf.detail)
                        outcomes.append({"fingerprint":fp,"status":"FAILED_TERMINAL","reason":"RETRY_EXHAUSTED"})
                        channel_failed=True
                    else:
                        backoff=_next_backoff_seconds(rec["attempt_count"])
                        next_retry=now_utc+timedelta(seconds=backoff)
                        if next_retry>deadline_utc:
                            rec["state"]="MISSED_EXPIRED"
                            _save_schedule_record(table,fp,rec,expected_rev=expected_rev)
                            record_alert(table,now,code="MISSED_SCHEDULE",severity="CRITICAL",channel=channel,fingerprint=fp,detail="Backoff exceeds recovery deadline")
                            outcomes.append({"fingerprint":fp,"status":"MISSED_EXPIRED","reason":"BACKOFF_EXCEEDS_WINDOW"})
                            channel_failed=True
                        else:
                            rec["state"]="RETRY_SCHEDULED"
                            rec["next_retry_at_utc"]=next_retry.isoformat()
                            _save_schedule_record(table,fp,rec,expected_rev=expected_rev)
                            outcomes.append({"fingerprint":fp,"status":"RETRY_SCHEDULED","attempt":rec["attempt_count"],"next_retry_at_utc":rec["next_retry_at_utc"],"reason":pf.code})
                else:
                    # Terminal pre-submission failure (expired creds, insufficient permissions, invalid media).
                    _set_durable_locks(table,channel,fp,vsha,day,now,"RELEASED")
                    _release_channel_quota(table,day,channel,now)
                    rec["state"]="FAILED_TERMINAL"
                    _save_schedule_record(table,fp,rec,expected_rev=expected_rev)
                    record_alert(table,now,code=pf.code,severity="CRITICAL",channel=channel,fingerprint=fp,detail=pf.detail)
                    _autonomy_log(table,now,idempotency_key=idemp_key,channel=channel,action="publish_failed_terminal",target_hash=fp,status="FAILED",detail=pf.detail)
                    outcomes.append({"fingerprint":fp,"status":"FAILED_TERMINAL","reason":pf.code})
                    channel_failed=True
                    if pf.code in ("CREDENTIALS_EXPIRED","INSUFFICIENT_PERMISSIONS"):
                        break
            except Exception as exc:
                # Unknown failure: fail closed to UNCERTAIN and preserve durable lock.
                rec["state"]="UNCERTAIN"
                rec["last_error_code"]=type(exc).__name__
                rec["last_error_detail"]="Unexpected execution error; reconcile before any retry"
                rec["updated_at_utc"]=now_utc.isoformat()
                _set_durable_locks(table,channel,fp,vsha,day,now,"UNCERTAIN")
                _set_channel_delivery_state(table,channel,"UNCERTAIN",fp,day,now)
                _save_schedule_record(table,fp,rec,expected_rev=expected_rev)
                record_alert(table,now,code="UNCERTAIN_OUTCOME",severity="CRITICAL",channel=channel,fingerprint=fp,detail=rec["last_error_detail"])
                outcomes.append({"fingerprint":fp,"status":"UNCERTAIN","reason":type(exc).__name__})
                channel_failed=True
                break
        channel_results[channel]={"status":"OK" if not channel_failed else ("PARTIAL" if channel_published else "FAILED"),"published":channel_published,"items":outcomes}
        platform_outcomes[channel]={"published":channel_published,"failed":channel_failed}

    if any(v["failed"] for v in platform_outcomes.values()) and any(v["published"]>0 for v in platform_outcomes.values()):
        record_alert(table,now,code="PARTIAL_PLATFORM_FAILURE",severity="WARNING",channel="ALL",
                     detail="One platform published while another failed; check per-channel receipts",
                     metadata=platform_outcomes)
    return {"status":"EXECUTED","day":day,"published":published,"channels":channel_results}


