"""Owner-side native campaign staging. Default is offline validation; no publication or IAM writes."""
import argparse
import hashlib
import json
import os
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
import zipfile

ACCOUNT="197517025619"
REGION="ap-south-1"
BUCKET="launchlayer-sales-dev-"+ACCOUNT+"-"+REGION
PREFIX="hawkeye-campaign/"
MANIFEST="Hawkeye_EP01_Campaign_Manifest.json"
FUNCTION="launchlayer-hawkeye"
IST=timezone(timedelta(hours=5,minutes=30))
DISCLOSURE="Visual illustrations generated with AI; narration recorded by LaunchLayer."

def digest(obj):
    return hashlib.sha256(json.dumps(obj,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()

def load_pack(path):
    out=[]
    with zipfile.ZipFile(path) as z:
        if len(z.namelist())!=len(set(z.namelist())) or len(z.namelist())>100:
            raise ValueError("duplicate or excessive archive members")
        if z.getinfo(MANIFEST).file_size>150000:
            raise ValueError("manifest exceeds limit")
        m=json.loads(z.read(MANIFEST))
        if m.get("schema")!="launchlayer-campaign-handoff-v1" or m.get("native_only") is not True or m.get("publora_fallback") is not False:
            raise ValueError("native campaign manifest required")
        if not 1<=len(m["items"])<=20:
            raise ValueError("campaign size")
        seen=set()
        for item in m["items"]:
            at=datetime.fromisoformat(item["publish_at_ist"])
            if at.utcoffset() is None or at!=datetime.fromisoformat(item["publish_at_utc"]) or at.second or at.microsecond:
                raise ValueError("invalid campaign timestamp")
            day=at.astimezone(IST).date()
            if day in seen:raise ValueError("duplicate campaign day")
            seen.add(day)
            media={}
            for kind,ext,cap in (("video",".mp4",12000000),("cover",".jpg",2000000)):
                ref=item[kind]; name=ref["file"]
                if Path(name).name!=name or not name.endswith(ext):
                    raise ValueError("unsafe media filename")
                info=z.getinfo(name)
                if not 1<=info.file_size<=cap:raise ValueError("media size")
                raw=z.read(info)
                sha=hashlib.sha256(raw).hexdigest()
                if sha!=ref["sha256"] or ("bytes" in ref and len(raw)!=ref["bytes"]):
                    raise ValueError("media checksum mismatch")
                media[kind]={"sha256":sha,"bytes":len(raw),"raw":raw}
            if item["youtube"]["channel_id"]!="UCOafZATka7QRig0GFKX9n6w" or item["instagram"]["account_id"]!="17841476097716229" or item["instagram"]["handle"]!="launchlayer.tech":
                raise ValueError("wrong publishing account")
            out.append((item,media))
    return out

def aws():
    import boto3
    session=boto3.Session(region_name=REGION)
    if session.client("sts").get_caller_identity()["Account"]!=ACCOUNT:
        raise PermissionError("wrong AWS account")
    return session

def preflight(session):
    s3=session.client("s3")
    if s3.get_bucket_versioning(Bucket=BUCKET,ExpectedBucketOwner=ACCOUNT).get("Status")!="Enabled":
        raise ValueError("private versioned bucket required")
    block=s3.get_public_access_block(Bucket=BUCKET,ExpectedBucketOwner=ACCOUNT)["PublicAccessBlockConfiguration"]
    if not all(block.get(k) is True for k in ("BlockPublicAcls","IgnorePublicAcls","BlockPublicPolicy","RestrictPublicBuckets")):
        raise ValueError("private bucket required")
    if session.client("events").describe_rule(Name="launchlayer-friday").get("State")!="DISABLED":
        raise ValueError("legacy publisher is not disabled")
    for fn in (FUNCTION,"launchlayer-nick-fury"):
        env=session.client("lambda").get_function_configuration(FunctionName=fn).get("Environment",{}).get("Variables",{})
        if env.get("AUTO_PUBLISH_ENABLED")!="true" or env.get("AUTONOMY_ENABLED")!="true":
            raise ValueError(fn+" autonomy is not enabled")
    # Do not read or display credential values in this script.
    return s3

def prepare(pack,s3):
    assets=[]; versions={}
    for item,media in pack:
        refs={}
        for kind,ext,ctype in (("video",".mp4","video/mp4"),("cover",".jpg","image/jpeg")):
            ref=media[kind]; sha=ref["sha256"]; key=PREFIX+sha+ext
            if key not in versions:
                res=s3.put_object(Bucket=BUCKET,Key=key,Body=ref["raw"],ContentType=ctype,ServerSideEncryption="AES256",ExpectedBucketOwner=ACCOUNT)
                ver=res.get("VersionId")
                if not ver or ver=="null":raise ValueError("missing S3 version")
                versions[key]=ver
            refs[kind]={"sha256":sha,"bytes":ref["bytes"],"version_id":versions[key]}
        for channel in ("Instagram","YouTube"):
            p={"schema":1,"publish_at":item["publish_at_ist"],**refs,
               "title":item["youtube"]["title"],
               "copy":item["youtube"]["description"] if channel=="YouTube" else item["instagram"]["caption"],
               "tags":item["youtube"]["tags"] if channel=="YouTube" else [],
               "synthetic_disclosure":DISCLOSURE}
            experiment=item.get("experiments",{}).get(channel)
            if experiment is not None:
                if not isinstance(experiment,dict) or set(experiment)!={"brief_sha256","topic","variable","baseline_video_id"}:
                    raise ValueError("invalid experiment contract")
                p.update(schema=2,experiment=experiment)
            binding={"channel":channel,"kind":"video","native_payload":p}
            assets.append({**binding,"fingerprint":digest(binding)})
    return {"schema":1,"assets":assets,"status":"PENDING_INDEPENDENT_REVIEWS"}

def approved(candidate,reviews):
    if candidate.get("schema")!=1 or reviews.get("schema")!=1:
        raise ValueError("invalid review document")
    approvals=reviews["reviews"]; assets=[]
    if not isinstance(approvals,dict) or set(approvals)!={a["fingerprint"] for a in candidate["assets"]}:
        raise ValueError("exact review fingerprint set required")
    for a in candidate["assets"]:
        fp=a["fingerprint"]
        if digest({k:a[k] for k in ("channel","kind","native_payload")})!=fp:
            raise ValueError("candidate modified after preparation")
        r=approvals[fp]
        for field in ("technical_review","owner_approval","pepper_review","thor_final_review"):
            if r.get(field)!=fp:raise ValueError("missing fingerprint-bound "+field)
        if r.get("rights_clear") is not True or type(r.get("thor_score")) is not int or not 95<=r["thor_score"]<=100:
            raise ValueError("rights and THOR final score required")
        opening=r.get("thor_opening_review",{})
        scores=opening.get("scores",{})
        if opening.get("fingerprint")!=fp or opening.get("reviewer")!="THOR" or opening.get("stage")!="FINAL_MEDIA" or opening.get("critical_defects") is not False or set(scores)!={"specificity","curiosity","visible_proof","truthfulness","audience_fit"} or any(type(x) is not int or not 0<=x<=4 for x in scores.values()) or sum(scores.values())<18:
            raise ValueError("THOR opening review required")
        validated={**a,**{k:r[k] for k in ("technical_review","owner_approval","pepper_review","thor_final_review","rights_clear","thor_score","thor_opening_review")}}
        if a["native_payload"].get("schema")==2:
            er=r.get("thor_experiment_review",{})
            if (er.get("fingerprint")!=fp or er.get("experiment_sha256")!=digest(a["native_payload"]["experiment"])
                or er.get("reviewer")!="THOR" or er.get("stage")!="FINAL_MEDIA" or er.get("conforms") is not True
                or not isinstance(er.get("evidence"),str) or not 12<=len(er["evidence"].strip())<=500):
                raise ValueError("independent final-media experiment review required")
            validated["thor_experiment_review"]=er
        assets.append(validated)
    return assets

NATIVE_INTAKE_ENDPOINT="https://p42hd7ku10.execute-api.ap-south-1.amazonaws.com/nick-fury"

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        raise ValueError("redirect forbidden")

def register_reviewed_native(assets,token,*,opener=None):
    """Authenticated handoff from a private worker; no AWS CLI or provider write."""
    if not isinstance(token,str) or not 1<=len(token)<=16000:
        raise ValueError("current owner session required")
    if not isinstance(assets,list) or not 1<=len(assets)<=2:
        raise ValueError("register a single reviewed platform pair per call")
    body={"action":"nick_fury_ingest_reviewed_native","assets":assets,"confirm":True}
    req=urllib.request.Request(NATIVE_INTAKE_ENDPOINT,data=json.dumps(body,ensure_ascii=False).encode(),
                               headers={"Authorization":"Bearer "+token,"Content-Type":"application/json"},method="POST")
    opener=opener or urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
    with opener.open(req,timeout=35) as response:
        raw=response.read(65537)
    if len(raw)>65536:
        raise ValueError("oversized intake response")
    out=json.loads(raw)
    if not isinstance(out,dict) or out.get("status") not in ("REGISTERED","ALREADY_REGISTERED") or out.get("publication_authorized") is not False:
        raise ValueError("native intake not confirmed")
    return out

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--pack",type=Path)
    p.add_argument("--prepare",action="store_true",help="Upload private media only; never stage or publish")
    p.add_argument("--candidate",type=Path,default=Path("hawkeye-native-candidates.json"))
    p.add_argument("--reviews",type=Path,help="Genuine independently supplied, fingerprint-bound review records")
    p.add_argument("--stage",action="store_true",help="Stage previously reviewed candidates; no immediate publication")
    p.add_argument("--register",action="store_true",help="Privately register a fully reviewed future pair for autonomous scheduling")
    args=p.parse_args()
    if sum((args.prepare,args.stage,args.register))>1:p.error("choose prepare, register, or stage")
    if args.register:
        if not args.reviews:p.error("--reviews is required")
        assets=approved(json.loads(args.candidate.read_text(encoding="utf-8")),json.loads(args.reviews.read_text(encoding="utf-8")))
        if any(datetime.fromisoformat(a["native_payload"]["publish_at"])<=datetime.now(IST) for a in assets):
            raise ValueError("campaign contains elapsed slots; no catch-up")
        out=register_reviewed_native(assets,os.environ.get("FRIDAY_OWNER_ID_TOKEN",""))
        print(json.dumps({"status":out["status"],"count":out.get("count"),"verified_objects":out.get("verified_objects"),"publication_authorized":False}));return
    if args.stage:
        if not args.reviews:p.error("--reviews is required")
        assets=approved(json.loads(args.candidate.read_text(encoding="utf-8")),json.loads(args.reviews.read_text(encoding="utf-8")))
        if any(datetime.fromisoformat(a["native_payload"]["publish_at"])<=datetime.now(IST) for a in assets):
            raise ValueError("campaign contains elapsed slots; no catch-up")
        session=aws()
        preflight(session)
        event={"action":"hawkeye_stage_native_campaign","day":datetime.now(IST).date().isoformat(),"assets":assets,"assets_sha256":digest(assets)}
        result=session.client("lambda").invoke(FunctionName=FUNCTION,InvocationType="RequestResponse",Payload=json.dumps(event).encode())
        out=json.loads(result["Payload"].read())
        if result.get("FunctionError") or out.get("status")!="STAGED":raise RuntimeError("native campaign not staged: "+str(out.get("reason",out.get("status"))))
        print(json.dumps(out));return
    if not args.pack:p.error("--pack required for validation or preparation")
    pack=load_pack(args.pack)
    print(json.dumps({"validated_items":len(pack),"platform_slots":len(pack)*2,"native_only":True,"publication_authorized":False}))
    if args.prepare:
        if args.candidate.exists():raise ValueError("candidate exists; do not replace previously reviewed fingerprints")
        session=aws();s3=preflight(session)
        if any(datetime.fromisoformat(item["publish_at_ist"])<=datetime.now(IST) for item,_ in pack):raise ValueError("elapsed slot")
        out=prepare(pack,s3)
        with args.candidate.open("x",encoding="utf-8") as f:json.dump(out,f,indent=2,ensure_ascii=False)
        print("Private media prepared; review file required before staging.")

if __name__=="__main__":
    main()

