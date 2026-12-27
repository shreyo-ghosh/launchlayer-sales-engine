"""Hawkeye: exact company-page delivery with private readiness and explicit owner action."""
import hashlib
import json
import os
import re
import time
import urllib.request
from datetime import datetime,timedelta,timezone
from botocore.exceptions import ClientError
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

IST=timezone(timedelta(hours=5,minutes=30))
TTL=45*86400
MAX_PROOF_AGE_SECONDS=14*86400
REVIEWER_ROLES=("technical_review","owner_approval","pepper_review","thor_final_review")
TRUSTED_REVIEWER_KEYS={role:{} for role in REVIEWER_ROLES}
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

def approval_signing_message(payload):
    """Build canonical Ed25519 signing bytes for a reviewer approval proof."""
    return b"HAWKEYE-APPROVAL-V1:"+json.dumps(payload,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode("utf-8")

# Enroll only by protected release after independent custody review. Never read
# pins or public keys from an invocation, uploaded bundle or producer account.
MANAGED_ENROLLMENT = {}

def managed_only():
    return os.environ.get("HAWKEYE_MANAGED_ONLY")=="true"

def native_media_key(asset):
    return "nickfury#autonomy#native-media-v1#"+asset["channel"]+"#"+asset["native_payload"]["video"]["sha256"]

def require_managed_pair(rows):
    if (len(rows)!=2 or {a["channel"] for a in rows}!={"Instagram","YouTube"}
            or not all(a.get("managed_review") for a in rows)
            or rows[0]["managed_review"]!=rows[1]["managed_review"]
            or any(a["native_payload"]["video"]["sha256"]!=os.environ.get("HAWKEYE_MEDIA_SHA256") for a in rows)):
        raise ValueError("expected one enrolled native pair")

def managed_pair(record,now):
    import managed_review as custody
    w=custody.worker
    if set(record)!={"bundle","proofs","slot","version"}:
        raise ValueError("invalid managed record")
    bundle,proofs=record["bundle"],record["proofs"]
    slot,pin=record["slot"],custody.version(record["version"])
    enrolled=MANAGED_ENROLLMENT.get(slot)
    if not enrolled or enrolled["proofs"]!=custody.sha(proofs) or enrolled["version"]!=pin or enrolled["bundle"]!=custody.sha(bundle):
        raise ValueError("unregistered managed review")
    if set(bundle["candidates"])!=set(w.CHANNELS) or set(bundle["fingerprints"])!=set(w.CHANNELS):
        raise ValueError("two native channels required")
    votes=custody.verify(enrolled["keys"],slot,pin,bundle,proofs,w.ROLES,int(now.timestamp()),lambda_runtime=True)
    rows=w.approved(bundle["packet"],bundle["candidates"],votes,{r:custody.sha(proofs[r]) for r in w.REVIEWERS})
    for row in rows:
        n=row["native_payload"]
        earliest=min(p["message"]["issued"] for p in proofs.values())
        due=datetime.fromisoformat(n["publish_at"])
        if due.utcoffset() is None or not proofs["owner"]["message"]["issued"]<due.timestamp()<earliest+custody.TTL:
            raise ValueError("managed slot outside approval lifetime")
        if n["schema"]!=1 or any(n[k]!=rows[0]["native_payload"][k] for k in ("cover","video")):
            raise ValueError("managed media mismatch")
        row.update(managed_review=record,synthetic_media=True,synthetic_disclosure=n["synthetic_disclosure"])
        for role in REVIEWER_ROLES:
            del row[role]
    return rows

def verify_reviewer_proof(asset,role,*,expected_scope="native_campaign",now=None,trusted_keys=None):
    """Independently verify an Ed25519 reviewer proof against the trusted enrolled key registry."""
    if "managed_review" in asset:
        if expected_scope!="native_campaign" or role not in REVIEWER_ROLES:
            raise ValueError("managed scope mismatch")
        rows=managed_pair(asset["managed_review"],now or datetime.now(IST))
        if not any(digest(row)==digest(asset) for row in rows):
            raise ValueError("managed asset substitution")
        return asset["managed_review"]["proofs"][dict(zip(REVIEWER_ROLES,("iron_man","owner","pepper","thor")))[role]]
    proof=asset.get(role)
    if not isinstance(proof,dict):
        raise ValueError(f"cryptographic approval proof required for {role}")
    if "public_key" in proof or "trust_root" in proof:
        raise ValueError("caller-supplied trust root forbidden")
    fp=asset.get("fingerprint")
    ch=asset.get("channel")
    kind=asset.get("kind")
    required={"schema","role","key_id","fingerprint","channel","kind","scope","rights_clear","issued_at","expires_at","ballot_digest","signature"}
    if kind=="video" and "native_payload" in asset:
        required|={"publish_at","media"}
    if role=="thor_final_review" or kind=="video":
        required|={"thor_score"}
    if set(proof)!=required or proof.get("schema")!=1:
        raise ValueError(f"invalid proof schema for {role}")
    if proof.get("role")!=role:
        raise ValueError(f"wrong reviewer role for {role}")
    if proof.get("scope")!=expected_scope:
        raise ValueError(f"wrong approval scope for {role}")
    if proof.get("fingerprint")!=fp or proof.get("channel")!=ch or proof.get("kind")!=kind or proof.get("rights_clear") is not True:
        raise ValueError(f"proof binding mismatch for {role}")
    if not valid_fp(proof.get("ballot_digest")):
        raise ValueError(f"invalid ballot digest for {role}")
    if "native_payload" in asset and kind=="video":
        n=asset["native_payload"]
        expected_media={
            "video_sha256":n["video"]["sha256"],"video_version_id":n["video"]["version_id"],"video_bytes":n["video"]["bytes"],
            "cover_sha256":n["cover"]["sha256"],"cover_version_id":n["cover"]["version_id"],"cover_bytes":n["cover"]["bytes"],
        }
        if proof.get("publish_at")!=n["publish_at"] or proof.get("media")!=expected_media:
            raise ValueError(f"proof media or slot mismatch for {role}")
    if "thor_score" in required:
        ts=asset.get("thor_score")
        if type(ts) is not int or not 95<=ts<=100 or proof.get("thor_score")!=ts:
            raise ValueError(f"proof thor_score mismatch for {role}")
    ref_now=now if now is not None else datetime.now(IST)
    try:
        issued=datetime.fromisoformat(proof["issued_at"])
        expires=datetime.fromisoformat(proof["expires_at"])
    except (ValueError,TypeError):
        raise ValueError(f"invalid proof timestamp for {role}")
    if issued.utcoffset() is None or expires.utcoffset() is None:
        raise ValueError(f"timezone required in proof timestamp for {role}")
    if issued>ref_now or expires<=issued or (ref_now-issued).total_seconds()>MAX_PROOF_AGE_SECONDS or expires<=ref_now:
        raise ValueError(f"stale or expired approval proof for {role}")
    registry=TRUSTED_REVIEWER_KEYS if trusted_keys is None else trusted_keys
    key_id=proof.get("key_id")
    role_keys=registry.get(role,{}) if isinstance(registry,dict) else {}
    pub_hex=role_keys.get(key_id) if isinstance(key_id,str) else None
    if not isinstance(pub_hex,str) or len(pub_hex)!=64:
        raise ValueError(f"untrusted reviewer key for {role}")
    for other in REVIEWER_ROLES:
        if other!=role and any(str(key).lower()==pub_hex.lower() for key in registry.get(other,{}).values()):
            raise ValueError("reviewer keys must be role-distinct")
    sig_hex=proof.get("signature")
    if not isinstance(sig_hex,str) or len(sig_hex)!=128:
        raise ValueError(f"invalid approval signature format for {role}")
    canonical={k:v for k,v in proof.items() if k!="signature"}
    try:
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(pub_hex)).verify(bytes.fromhex(sig_hex),approval_signing_message(canonical))
    except (ValueError,InvalidSignature):
        raise ValueError(f"invalid approval signature for {role}")
    return dict(proof)


def normalize_native_payload(asset,*,expected_scope="native_campaign",now=None,trusted_keys=None):
    """Keep only bounded, content-addressed metadata. No inline bytes or arbitrary URLs."""
    n=asset.get("native_payload")
    if n is None:
        return None
    if asset.get("channel") not in ("Instagram","YouTube") or asset.get("kind")!="video":
        raise ValueError("native payload requires a video channel")
    fields={"schema","publish_at","video","cover","title","copy","tags","synthetic_disclosure"}
    if not isinstance(n,dict) or n.get("schema") not in (1,2) or set(n)!=(fields if n["schema"]==1 else fields|{"experiment"}):
        raise ValueError("invalid native payload schema")
    if n["schema"]==2:
        e=n["experiment"]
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
    try:
        at=datetime.fromisoformat(n["publish_at"])
    except (ValueError,TypeError):
        raise ValueError("invalid native publication time")
    if at.utcoffset() is None or at.second or at.microsecond or at.minute not in (0,30):
        raise ValueError("native slot must align to half-hour scheduler")
    local=at.astimezone(IST)
    if not 7<=local.hour<=19 or (local.hour==19 and local.minute>30):
        raise ValueError("native slot outside existing scheduler")
    for name,maxbytes in (("video",12_000_000),("cover",2_000_000)):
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
    if not isinstance(n["title"],str) or not 1<=len(n["title"])<=95 or not isinstance(n["copy"],str) or not 1<=len(n["copy"])<=1900:
        raise ValueError("invalid native metadata")
    if not isinstance(n["tags"],list) or len(n["tags"])>20 or any(not isinstance(t,str) or not 1<=len(t)<=50 for t in n["tags"]) or len(",".join(n["tags"]))>450:
        raise ValueError("invalid native tags")
    if not isinstance(n["synthetic_disclosure"],str) or not 10<=len(n["synthetic_disclosure"])<=150:
        raise ValueError("synthetic disclosure required")
    if digest({"channel":asset["channel"],"kind":"video","native_payload":n})!=asset["fingerprint"]:
        raise ValueError("native metadata not bound to approval fingerprint")
    verify_reviewer_proof(asset,"pepper_review",expected_scope=expected_scope,now=now,trusted_keys=trusted_keys)
    return n

def validate_approved_assets(assets,*,expected_scope="native_campaign",now=None,trusted_keys=None):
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
        if asset.get("rights_clear") is not True:
            raise ValueError("asset missing required rights attestation")
        tech_proof=verify_reviewer_proof(asset,"technical_review",expected_scope=expected_scope,now=now,trusted_keys=trusted_keys)
        owner_proof=verify_reviewer_proof(asset,"owner_approval",expected_scope=expected_scope,now=now,trusted_keys=trusted_keys)
        item={"fingerprint":fp,"channel":ch,"kind":kind,"rights_clear":True,"technical_review":tech_proof,"owner_approval":owner_proof}
        if isinstance(asset.get("approved_at"),str) and asset["approved_at"].strip():
            item["approved_at"]=asset["approved_at"].strip()[:40]
        if kind=="video":
            ts=asset.get("thor_score");opening=asset.get("thor_opening_review")
            if type(ts) is not int or not 95<=ts<=100:
                raise ValueError("video asset requires THOR final score >=95")
            thor_proof=verify_reviewer_proof(asset,"thor_final_review",expected_scope=expected_scope,now=now,trusted_keys=trusted_keys)
            if (not isinstance(opening,dict) or opening.get("fingerprint")!=fp
                or opening.get("reviewer")!="THOR" or opening.get("stage")!="FINAL_MEDIA"
                or opening.get("critical_defects") is not False):
                raise ValueError("video asset requires THOR final-media opening review")
            scores=opening.get("scores")
            if (not isinstance(scores,dict) or set(scores)!=set(HOOK_RUBRIC)
                or any(type(scores[k]) is not int or not 0<=scores[k]<=4 for k in HOOK_RUBRIC)
                or sum(scores.values())<18):
                raise ValueError("video asset requires THOR opening rubric >=18/20")
            item["thor_final_review"]=thor_proof
            item["thor_score"]=ts
            item["thor_opening_review"]={"fingerprint":fp,"reviewer":"THOR","stage":"FINAL_MEDIA","critical_defects":False,"scores":{k:scores[k] for k in HOOK_RUBRIC}}
        native=normalize_native_payload(asset,expected_scope=expected_scope,now=now,trusted_keys=trusted_keys)
        if native is not None:
            pepper_proof=verify_reviewer_proof(asset,"pepper_review",expected_scope=expected_scope,now=now,trusted_keys=trusted_keys)
            item.update(native_payload=native,pepper_review=pepper_proof,synthetic_media=True,synthetic_disclosure=native['synthetic_disclosure'])
            if native["schema"]==2:item["thor_experiment_review"]=asset["thor_experiment_review"]
        if "managed_review" in asset:
            item["managed_review"]=asset["managed_review"]
            for role in REVIEWER_ROLES:
                del item[role]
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
    normalized=validate_approved_assets(assets,expected_scope="approved_assets",now=now)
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
        assets=validate_approved_assets(adata.get("assets"),expected_scope="approved_assets",now=now) if adata.get("schema")==1 else []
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
    # Manager dispatches reconcile for yesterday's still-SUBMITTED delivery; everything else is today only.
    days={today.isoformat(),(today-timedelta(days=1)).isoformat()} if isinstance(event,dict) and event.get("action")=="hawkeye_reconcile" else {today.isoformat()}
    if not isinstance(event,dict) or event.get("day") not in days:
        return {"status":"REJECTED"}
    action=event.get("action")
    if managed_only() and action not in ("hawkeye_native_campaign_status","hawkeye_stage_approved_reserve",
                                        "hawkeye_record_budget","hawkeye_auto_publish","hawkeye_community_auth_status"):
        return {"status":"REJECTED","publication_authorized":False}
    if action=="hawkeye_community_auth_status":
        if set(event)!={"action","day"}:
            return {"status":"REJECTED","publication_authorized":False}
        return community_auth_status(boto3.client("ssm"))
    if action in ("hawkeye_ingest_managed_pair","hawkeye_ingest_reviewed_native","hawkeye_stage_native_campaign","hawkeye_sync_approved_assets"):
        return {"status":"REJECTED","reason":"restricted_to_intake_entrypoint","publication_authorized":False}
    table=boto3.resource("dynamodb").Table(os.environ["WORKFLOW_TABLE"])
    if action=="hawkeye_native_campaign_status" and set(event)=={"action","day"}:
        try:
            return native_campaign_status(table,now)
        except Exception as exc:
            return {"status":"UNAVAILABLE","reason":type(exc).__name__,"publication_authorized":False}
    if action=="hawkeye_stage_approved_reserve" and set(event)=={"action","day"}:
        try:
            return stage_approved_reserve(table,event["day"],now)
        except Exception as exc:
            return {"status":"BLOCKED","reason":type(exc).__name__,"publication_authorized":False}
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

def intake_handler(event,context):
    """Restricted intake only. Staging belongs to the budget-gated publisher."""
    import boto3
    now=datetime.now(IST)
    today=now.astimezone(IST).date()
    if not isinstance(event,dict) or event.get("day")!=today.isoformat():
        return {"status":"REJECTED","publication_authorized":False}
    action=event.get("action")
    table=boto3.resource("dynamodb").Table(os.environ["WORKFLOW_TABLE"])
    if managed_only() and action!="hawkeye_ingest_managed_pair":
        return {"status":"REJECTED","publication_authorized":False}
    if action=="hawkeye_ingest_managed_pair" and set(event)=={"action","day","record"}:
        try:
            if not native_budget_ok(table,now):
                raise ValueError("fresh budget required")
            rows=managed_pair(event["record"],now)
            if managed_only():require_managed_pair(rows)
            return ingest_reviewed_native(table,event["day"],now,rows,digest(rows),boto3.client("s3"))
        except Exception as exc:
            return {"status":"BLOCKED","reason":type(exc).__name__,"publication_authorized":False}
    if action=="hawkeye_ingest_reviewed_native" and set(event)=={"action","day","assets","assets_sha256"}:
        try:
            if not native_budget_ok(table,now) or any("managed_review" in a for a in event["assets"]):
                raise ValueError("restricted intake")
            return ingest_reviewed_native(table,event["day"],now,event["assets"],event["assets_sha256"],boto3.client("s3"))
        except Exception as exc:
            return {"status":"BLOCKED","reason":type(exc).__name__,"publication_authorized":False}
    if action=="hawkeye_sync_approved_assets" and set(event)=={"action","day","assets","assets_sha256"}:
        try:
            return sync_approved_assets(table,event["day"],now,event["assets"],event["assets_sha256"])
        except Exception as exc:
            return {"status":"BLOCKED","reason":type(exc).__name__,"publication_authorized":False}
    return {"status":"REJECTED","publication_authorized":False}

def stage_native_campaign(table,day,now,assets,assets_sha256):
    if digest(assets)!=assets_sha256:
        raise ValueError("campaign digest mismatch")
    rows=validate_approved_assets(assets,now=now)
    if not rows or len(rows)>40 or any("native_payload" not in a for a in rows):
        raise ValueError("only fully reviewed native campaign assets")
    slots={(a["channel"],datetime.fromisoformat(a["native_payload"]["publish_at"]).astimezone(IST).date()) for a in rows}
    if len({(a["channel"],a["native_payload"]["video"]["sha256"]) for a in rows})!=len(rows):
        raise ValueError("duplicate native video in campaign")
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

def checked_ledger(rows,now):
    """Elapsed slots are evidence only. Verify at due time once delivery is closed."""
    if not isinstance(rows,list) or len(rows)>200:
        raise ValueError("invalid ledger")
    result=[]
    for row in rows:
        due=datetime.fromisoformat(row["native_payload"]["publish_at"]) if "native_payload" in row else now
        clock=due if now>=due+timedelta(minutes=30) else now
        result.extend(validate_approved_assets([row],now=clock))
    if len({a["fingerprint"] for a in result})!=len(result):
        raise ValueError("duplicate ledger fingerprint")
    return result

def load_reviewed_native_intake(table,now):
    row=table.get_item(Key={"pk":NATIVE_INTAKE_KEY},ConsistentRead=True).get("Item",{})
    if not row:
        return row,[]
    data=json.loads(row["data"])
    if data.get("schema")!=1 or data.get("kind")!="reviewed_native_intake" or not isinstance(data.get("assets"),list):
        raise ValueError("invalid native intake")
    assets=checked_ledger(data["assets"],now)
    if any("native_payload" not in a for a in assets) or digest(assets)!=data.get("assets_sha256"):
        raise ValueError("native intake integrity failed")
    return row,assets

def ingest_reviewed_native(table,day,now,assets,assets_sha256,s3):
    """Register a bounded, independently reviewed private native pair. Never publish."""
    if digest(assets)!=assets_sha256 or not isinstance(assets,list) or not 1<=len(assets)<=2:
        raise ValueError("invalid native intake batch")
    if any("managed_review" in a for a in assets):
        if assets!=managed_pair(assets[0]["managed_review"],now):
            raise ValueError("complete managed pair required")
    rows=validate_approved_assets(assets,now=now)
    if any("native_payload" not in a for a in rows):
        raise ValueError("native payload required")
    row,existing=load_reviewed_native_intake(table,now)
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
                checked=checked_ledger(data["assets"],now)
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
        if managed_only() and table.get_item(Key={"pk":native_media_key(a)},ConsistentRead=True).get("Item"):
            raise ValueError("prior native media claim requires reconciliation")
        additions.append(a)
    combined=existing+additions
    if managed_only():require_managed_pair(combined)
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
        prior=checked_ledger(prior_data["assets"],now)
        if (prior_data.get("schema")!=1 or not 1<=len(prior)<=40
                or any("native_payload" not in a for a in prior)
                or digest(prior)!=prior_data.get("assets_sha256")):
            raise ValueError("campaign integrity failed")
    _,intake=load_reviewed_native_intake(table,now)
    row=table.get_item(Key={"pk":APPROVED_ASSETS_KEY},ConsistentRead=True).get("Item",{})
    native=[]
    if row:
        data=json.loads(row["data"])
        if data.get("schema")!=1 or not isinstance(data.get("assets"),list):
            raise ValueError("invalid reserve")
        if any(isinstance(a,dict) and "native_payload" in a for a in data["assets"]):
            normalized=checked_ledger(data["assets"],now)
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
    if managed_only():require_managed_pair(combined)
    media_ids=[(a["channel"],a["native_payload"]["video"]["sha256"]) for a in combined]
    if len(set(media_ids))!=len(media_ids):
        raise ValueError("duplicate native video in campaign")
    if not native_budget_ok(table,now):
        return {**result,"status":"BLOCKED","reason":"fresh verified budget required"}
    if not current:
        for a in future:
            receipt=table.get_item(Key={"pk":"nickfury#autonomy#published-fp-v1#"+a["fingerprint"]},ConsistentRead=True).get("Item",{})
            if receipt and receipt.get("status")!="RELEASED":
                raise ValueError("native publication reconciliation required")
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
    assets=checked_ledger(data["assets"],now)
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
    assets=checked_ledger(data["assets"],now)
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
        if (d.get("schema")!=1 or d.get("kind")!="budget_check" or d.get("budget_ok") is not True
                or d.get("source")!="AWS Budgets DescribeBudget" or not timedelta(0)<=now-obs<=timedelta(hours=24)):
            return False
        from decimal import Decimal
        evidence=re.fullmatch(r"USD actual=([0-9]+(?:\.[0-9]+)?); limit=([0-9]+(?:\.[0-9]+)?); forecast=([0-9]+(?:\.[0-9]+)?)",d["spend_note"])
        if not evidence:
            return False
        spent,cap,forecast=map(Decimal,evidence.groups())
        # Existing USD 2.50 cap, with an all-in planning ceiling of INR 120/USD.
        return spent<cap and forecast<=cap and cap*120<=300
    except (KeyError,TypeError,ValueError):
        return False

def native_object(s3,ref,extension):
    key=NATIVE_PREFIX+ref["sha256"]+extension
    args={"Bucket":NATIVE_BUCKET,"Key":key,"VersionId":ref["version_id"]}
    obj=s3.get_object(**args,ExpectedBucketOwner=NATIVE_ACCOUNT)
    if obj.get("VersionId")!=ref["version_id"] or obj.get("ContentLength")!=ref["bytes"]:
        obj["Body"].close()
        raise ValueError("native media size mismatch")
    body=obj["Body"]
    try:
        raw=body.read(ref["bytes"]+1)
    finally:
        body.close()
    if len(raw)!=ref["bytes"] or hashlib.sha256(raw).hexdigest()!=ref["sha256"]:
        raise ValueError("native media hash mismatch")
    return raw,args

def hydrate_native_asset(asset,s3,now=None):
    import base64
    n=normalize_native_payload(asset,now=now)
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
          "ConditionExpression":"attribute_not_exists(pk)" if used==0 else "count = :c"}
    if used:args["ExpressionAttributeValues"]={":c":used}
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


def _asset_eligible(asset,channel,now=None,expected_scope="native_campaign"):
    fp=asset.get("fingerprint")
    if not isinstance(fp,str) or len(fp)!=64 or any(c not in "0123456789abcdef" for c in fp):
        return False,"invalid_fingerprint"
    if asset.get("channel")!=channel or asset.get("rights_clear") is not True:
        return False,"missing_rights_or_channel"
    try:
        verify_reviewer_proof(asset,"technical_review",expected_scope=expected_scope,now=now)
        verify_reviewer_proof(asset,"owner_approval",expected_scope=expected_scope,now=now)
        if "native_payload" in asset:
            verify_reviewer_proof(asset,"pepper_review",expected_scope=expected_scope,now=now)
    except ValueError:
        return False,"missing_or_invalid_cryptographic_approval"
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
        if type(asset.get("thor_score")) is not int or not 95<=asset["thor_score"]<=100:
            return False,"thor_final_review_required"
        try:
            verify_reviewer_proof(asset,"thor_final_review",expected_scope=expected_scope,now=now)
        except ValueError:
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
            table.put_item(Item={"pk":f"nickfury#autonomy#published-fp-v1#{fp}","status":"PUBLISHED","channel":"YouTube","provider_post_id":vid,"day":state.get("day",day),"expires":expires})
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
        table.put_item(Item={"pk":fp_pk,"status":"PUBLISHED","channel":channel,"provider_post_id":out.get("provider_post_id"),"day":day,"expires":expires})
        table.put_item(Item={"pk":state_pk,"status":"PUBLISHED","channel":channel,"fingerprint":fp,"day":day,"expires":expires})
        try:save_used_fingerprint(table,channel,fp,now)
        except Exception:pass
        _autonomy_log(table,now,idempotency_key=idemp_key,channel=channel,action="reserve_published",target_hash=fp,status="EXECUTED",detail="Published Instagram reserve asset")
    elif status=="CONTAINER_PENDING":
        table.put_item(Item={"pk":fp_pk,"status":"CONTAINER_PENDING","channel":channel,"day":day,"expires":expires})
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
            table.put_item(Item={"pk":f"nickfury#autonomy#published-fp-v1#{fp}","status":"UNCERTAIN","channel":"Instagram","day":day,"expires":expires})
            table.put_item(Item={"pk":"nickfury#autonomy#delivery-state-v1#Instagram","status":"UNCERTAIN","channel":"Instagram","fingerprint":fp,"day":day,"expires":expires})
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
        if managed_only():require_managed_pair(campaign or [])
    except Exception:
        return {"status":"BLOCKED","reason":"native campaign ledger invalid","published":0,"channels":{}}
    # Reconcile pending LinkedIn delivery first; uncertain channels stay isolated.
    li_row=table.get_item(Key={"pk":delivery_key(day)},ConsistentRead=True).get("Item") or {}
    linkedin_reconciliation_failed=False
    if not campaign and li_row.get("status")=="SUBMITTED":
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
        if campaign and channel=="LinkedIn":
            continue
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
        if managed_only() and ch_state.get("status")=="CONTAINER_PENDING" and not any(
                a["channel"]==channel and a["fingerprint"]==ch_state.get("fingerprint")
                and a["native_payload"]["publish_at"]==ch_state.get("publish_at") for a in campaign):
            results[channel]={"status":"RECONCILIATION_REQUIRED"};continue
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
            ok,why=_asset_eligible(asset,channel,now=now,expected_scope="native_campaign" if candidates is campaign else "approved_assets")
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
                chosen=hydrate_native_asset(chosen,s3,now)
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
            table.put_item(Item={"pk":fp_pk,"status":"RESERVED","channel":channel,"day":day,"expires":int(now.timestamp())+TTL},**lock)
        except ClientError:
            results[channel]={"status":"ALREADY_RESERVED"};continue
        if managed_only():
            # Durable per-channel media fence survives the expiring slot ledger.
            # Any ambiguous write freezes this channel before provider submission.
            try:
                table.put_item(Item={"pk":native_media_key(chosen),"fingerprint":fp,"day":day},
                               ConditionExpression="attribute_not_exists(pk)")
            except Exception:
                results[channel]={"status":"RECONCILIATION_REQUIRED","reason":"native media claim unconfirmed"}
                continue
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
            table.put_item(Item={"pk":fp_pk,"status":final_status,"channel":channel,"provider_post_id":out.get("provider_post_id"),"day":day,"expires":int(now.timestamp())+TTL})
            table.put_item(Item={"pk":state_pk,"status":final_status,"channel":channel,"fingerprint":fp,"provider_post_id":out.get("provider_post_id"),"day":day,"expires":int(now.timestamp())+TTL})
            _autonomy_log(table,now,idempotency_key=idemp_key,channel=channel,action="reserve_published",target_hash=fp,status="EXECUTED" if final_status=="PUBLISHED" else final_status,detail=f"Published {channel} reserve asset")
            if final_status=="PUBLISHED":published+=1
            results[channel]=out
        except Exception as exc:
            try:
                table.put_item(Item={"pk":fp_pk,"status":"UNCERTAIN","channel":channel,"day":day,"expires":int(now.timestamp())+TTL})
                table.put_item(Item={"pk":state_pk,"status":"UNCERTAIN","channel":channel,"fingerprint":fp,"day":day,"expires":int(now.timestamp())+TTL})
            except Exception:
                pass
            _autonomy_log(table,now,idempotency_key=idemp_key,channel=channel,action="publish_uncertain",target_hash=fp,status="UNCERTAIN",detail=type(exc).__name__)
            results[channel]={"status":"UNCERTAIN","reason":type(exc).__name__}
    _autonomy_spend(table,now)
    return {"status":"EXECUTED","day":day,"published":published,"channels":results}

