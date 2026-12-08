"""Captain America: read-only engagement review and private reply queue."""
import hashlib
import json
import os
import re
import urllib.request
from urllib.parse import urlencode
from datetime import datetime,timedelta,timezone
from concurrent.futures import ThreadPoolExecutor
from botocore.exceptions import ClientError

IST=timezone(timedelta(hours=5,minutes=30))
TTL=45*86400
CHANNEL="UCOafZATka7QRig0GFKX9n6w"
IG_ACTOR="17841476097716229"
BOOK="https://calendly.com/launchlayer-techh/30min"
YT_BASE="https://www.googleapis.com/youtube/v3/"
IG_BASE="https://graph.instagram.com/v25.0/"

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None

def request(url,token=None,form=None):
    if not (url.startswith(YT_BASE) or url.startswith(IG_BASE) or url=="https://oauth2.googleapis.com/token"):
        raise ValueError("unapproved URL")
    if form is not None and url!="https://oauth2.googleapis.com/token":
        raise ValueError("read-only engagement")
    headers={"Accept":"application/json"}
    if token:
        headers["Authorization"]="Bearer "+token
    if form is not None:
        headers["Content-Type"]="application/x-www-form-urlencoded"
    req=urllib.request.Request(url,headers=headers,data=urlencode(form).encode() if form is not None else None)
    with urllib.request.build_opener(NoRedirect()).open(req,timeout=5) as response:
        raw=response.read(750001)
    if len(raw)>750000:
        raise ValueError("response too large")
    return json.loads(raw)

def secure(ssm,name):
    p=ssm.get_parameter(Name=name,WithDecryption=True)["Parameter"]
    if p["Type"]!="SecureString" or not p["Value"].strip():
        raise ValueError("credential unavailable")
    return p["Value"].strip()

def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()

def recent(timestamp,now):
    try:
        at=datetime.fromisoformat(timestamp.replace("Z","+00:00"))
        return at.utcoffset() is not None and 0<=(now-at).total_seconds()<=7*86400
    except (AttributeError,TypeError,ValueError):
        return False

def classify(text):
    cleaned=" ".join(text.split())[:500]
    lower=cleaned.casefold()
    if not cleaned or re.search(r"https?://|www\.|telegram|whatsapp me|crypto|airdrop|giveaway|password|api[_ -]?key|secret key",lower):
        return "SKIP",None
    # Explicit commercial intent only, not a qualified opportunity.
    if re.search(r"\b(book (a |an )?(call|consultation)|hire (you|your team)|looking for (a |an )?(devops|cloud|aws|kubernetes|terraform|consultant)|need (a |an )?(devops|cloud|aws|kubernetes|terraform|consultant)|pricing|quote for|cost of your|work with (you|your team)|contact you|your services)\b",lower):
        return "BUYER_CANDIDATE","Thanks for reaching out. Could you share the broad scope and timeline for your project, without credentials or customer data? If useful, you can book a discovery call here: "+BOOK
    if "?" in cleaned or re.search(r"\b(how (do|can|to)|why|what is|can you|could you|any advice)\b",lower):
        return "TECHNICAL_REVIEW","Thanks for the question. Could you share a little more about the environment and the specific symptom, without sensitive data? We can review the relevant approach."
    if re.search(r"\b(thanks|thank you|helpful|great|useful|nice)\b",lower):
        return "GENERAL_ENGAGEMENT","Thanks for the feedback. Glad the explanation was useful."
    return "MANUAL_REVIEW",None

def candidate(channel,post,ident,text,posted):
    category,reply=classify(text)
    if category=="SKIP":
        return None
    return {"reference":digest({"channel":channel,"comment":ident}),"channel":channel,"post_id":post,
            "comment_id":ident,"posted":posted,"category":category,
            "excerpt":re.sub(r"(?i)\b[\w.+-]+@[\w.-]+\.[a-z]{2,}\b|\+?\d[\d ()-]{7,}\d","[redacted]"," ".join(text.split()))[:300],"reply_draft":reply,
            "state":"REVIEW_REQUIRED","note":"Unanswered at observation; recheck latest replies and identity before any response."}

def youtube(ssm,now,read=request):
    config=json.loads(secure(ssm,"/launchlayer/youtube/oauth"))
    form={k:config[k] for k in ("client_id","client_secret","refresh_token")}
    form["grant_type"]="refresh_token"
    token=read("https://oauth2.googleapis.com/token",form=form)["access_token"]
    def get(path,params):
        return read(YT_BASE+path+"?"+urlencode(params),token)
    channels=get("channels",{"part":"id","mine":"true"})["items"]
    if [x["id"] for x in channels]!=[CHANNEL]:
        raise ValueError("wrong YouTube account")
    page=get("commentThreads",{"part":"snippet","allThreadsRelatedToChannelId":CHANNEL,"maxResults":50,"textFormat":"plainText","order":"time","moderationStatus":"published"})
    items=page["items"];out=[]
    for item in items:
        try:
            thread=item["snippet"];top=thread["topLevelComment"];comment=top["snippet"]
            author=(comment.get("authorChannelId") or {}).get("value")
            post=thread["videoId"];ident=top["id"];posted=comment["publishedAt"];body=comment["textDisplay"]
            if not author or author==CHANNEL or thread.get("channelId")!=CHANNEL or comment.get("videoId")!=post or not thread.get("canReply") or thread.get("totalReplyCount")!=0:
                continue
            if not re.fullmatch(r"[A-Za-z0-9_-]{11}",post) or not re.fullmatch(r"[A-Za-z0-9_-]{5,150}",ident) or not recent(posted,now) or not isinstance(body,str):
                continue
            row=candidate("YouTube",post,ident,body,posted)
            if row:out.append(row)
        except (KeyError,TypeError,ValueError):
            continue
    return {"state":"PARTIAL" if page.get("nextPageToken") else "OBSERVED","scanned":len(items),"truncated":bool(page.get("nextPageToken")),"candidates":out}

def instagram(ssm,now,read=request):
    token=secure(ssm,"/launchlayer/instagram/access-token")
    def get(path,params):
        return read(IG_BASE+path+"?"+urlencode(params),token)
    actor=get("me",{"fields":"user_id,username"})
    if str(actor["user_id"])!=IG_ACTOR or actor["username"].casefold()!="launchlayer.tech":
        raise ValueError("wrong Instagram account")
    media=get(IG_ACTOR+"/media",{"fields":"id,username,timestamp,comments_count","limit":5})
    out=[];scanned=0;partial=bool(media.get("paging",{}).get("next"))
    rows=[x for x in media["data"] if x.get("username","").casefold()=="launchlayer.tech" and recent(x.get("timestamp"),now) and re.fullmatch(r"[0-9]+",str(x.get("id","")))]
    if len(rows)>2:partial=True
    reply_checks=0
    for item in rows[:2]:
        post=str(item["id"])
        try:
            page=get(post+"/comments",{"fields":"id,from,text,timestamp,hidden,parent_id,replies{id}","limit":25})
        except Exception:
            partial=True;continue
        partial=partial or bool(page.get("paging",{}).get("next"))
        scanned+=len(page["data"])
        for comment in page["data"]:
            try:
                author=comment.get("from") or {};ident=str(comment["id"]);posted=comment["timestamp"]
                if not author.get("id") or str(author["id"])==IG_ACTOR or author.get("username","").casefold()=="launchlayer.tech" or comment.get("hidden") or comment.get("parent_id") or (comment.get("replies") or {}).get("data") or not re.fullmatch(r"[0-9]+",ident) or not recent(posted,now):
                    continue
                # Bound reply lookups across both posts.
                if reply_checks>=6:
                    partial=True;break
                reply_checks+=1
                if get(ident+"/replies",{"fields":"id","limit":1})["data"]:
                    continue
                row=candidate("Instagram",post,ident,comment["text"],posted)
                if row:out.append(row)
            except Exception:
                partial=True
            if len(out)>=10:
                partial=True;break
        if len(out)>=10:break
    return {"state":"PARTIAL" if partial else "OBSERVED","scanned":scanned,"truncated":partial,"candidates":out}

def review(now,collectors):
    def one(item):
        channel,collect=item
        try:
            return channel,collect(now)
        except Exception as exc:
            return channel,{"state":"UNAVAILABLE","reason":type(exc).__name__,"scanned":None,"candidates":[]}
    with ThreadPoolExecutor(max_workers=2) as pool:
        sources=dict(pool.map(one,collectors.items()))
    candidates={}
    coverage={}
    for channel,report in sources.items():
        coverage[channel]={k:v for k,v in report.items() if k!="candidates"}
        for c in report["candidates"]:
            candidates[c["reference"]]=c
    coverage["LinkedIn"]={"state":"NOT_CONNECTED","scanned":None}
    coverage["Gmail/CRM"]={"state":"NOT_CONNECTED","scanned":None}
    ranked=sorted(candidates.values(),key=lambda c:(c["category"]=="BUYER_CANDIDATE",c["posted"]),reverse=True)[:20]
    return {"observed_at":now.isoformat(),"window_days":7,"coverage":coverage,"candidates":ranked,
            "buyer_candidates":sum(c["category"]=="BUYER_CANDIDATE" for c in ranked),
            "qualified_leads":None,"replies_sent":0,"scope":"Bounded native YouTube and Instagram comment review; no outbound actions. Buyer candidates require human qualification."}

def run(table,day,now,collectors,clock=lambda:datetime.now(IST)):
    if day!=now.astimezone(IST).date().isoformat():
        return {"status":"REJECTED"}
    row=table.get_item(Key={"pk":"nickfury#plan#"+day},ConsistentRead=True).get("Item",{})
    plan=json.loads(row.get("data","{}"))
    task=next((t for t in plan.get("tasks",[]) if t["stage"]=="engagement"),{})
    if task.get("owner")!="Captain America" or task.get("status")!="ASSIGNED" or task.get("assignment_id")!=day+":engagement":
        return {"status":"NO_ASSIGNMENT"}
    key="nickfury#result#"+day+"#engagement"
    base={"assignment_id":task["assignment_id"],"stage":"engagement","producer":"Captain America"}
    expiry=int(now.timestamp())+TTL
    try:
        table.put_item(Item={"pk":key,"status":"RUNNING","data":json.dumps(dict(base,status="RUNNING")),"expires":expiry},ConditionExpression="attribute_not_exists(pk)")
    except ClientError as exc:
        if exc.response["Error"]["Code"]=="ConditionalCheckFailedException":
            return {"status":"ALREADY_CLAIMED"}
        raise
    result=dict(base,status="BLOCKED")
    try:
        report=review(now,collectors)
        result["report"]=report
        if any(x["state"]=="OBSERVED" or x["state"]=="PARTIAL" and x.get("scanned",0)>0 for x in report["coverage"].values()):
            e={"observed_at":report["observed_at"],"review_reference":digest(report)}
            result.update(status="COMPLETE",evidence=e,evidence_sha256=digest(e))
        else:
            result["reason"]="No native comment source verified"
    except Exception as exc:
        result["reason"]="Review blocked: "+type(exc).__name__
    result["completed_at"]=clock().isoformat()
    table.put_item(Item={"pk":key,"status":result["status"],"data":json.dumps(result,ensure_ascii=False),"expires":expiry},
                   ConditionExpression="#s = :s",ExpressionAttributeNames={"#s":"status"},ExpressionAttributeValues={":s":"RUNNING"})
    report=result.get("report",{})
    return {"status":result["status"],"day":day,"coverage":report.get("coverage",{}),"buyer_candidates":report.get("buyer_candidates"),
            "review_queue":len(report.get("candidates",[])),"replies_sent":0,"reason":result.get("reason")}

# Independent native metrics checkpoints, within the existing specialist
# engagement-result IAM scope. No comments, uploads, replies or model calls.
ANALYTICS_SLOTS=("0700","1100","1500","1930")
def metric(value):
    if type(value) is int and 0<=value<=10**15:return value
    if isinstance(value,str) and re.fullmatch(r"[0-9]{1,15}",value):return int(value)
    return None

def metrics_youtube(ssm,now,read=request):
    config=json.loads(secure(ssm,"/launchlayer/youtube/oauth"))
    form={k:config[k] for k in ("client_id","client_secret","refresh_token")}
    token=read("https://oauth2.googleapis.com/token",form={**form,"grant_type":"refresh_token"})["access_token"]
    def get(path,params):return read(YT_BASE+path+"?"+urlencode(params),token)
    channels=get("channels",{"part":"id,statistics,contentDetails","mine":"true"})["items"]
    if [x["id"] for x in channels]!=[CHANNEL]:raise ValueError("wrong YouTube account")
    channel=channels[0];stats=channel["statistics"]
    account={k:metric(stats.get(v)) for k,v in (("subscribers","subscriberCount"),("views","viewCount"),("video_count","videoCount"))}
    if stats.get("hiddenSubscriberCount") is True:account["subscribers"]=None
    uploads=channel["contentDetails"]["relatedPlaylists"]["uploads"]
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}",uploads):raise ValueError("invalid upload playlist")
    page=get("playlistItems",{"part":"contentDetails","playlistId":uploads,"maxResults":10})
    ids=list(dict.fromkeys(x["contentDetails"]["videoId"] for x in page["items"]))
    if len(ids)>10 or not all(re.fullmatch(r"[A-Za-z0-9_-]{11}",i) for i in ids):raise ValueError("invalid videos")
    rows=[]
    if ids:
        videos=get("videos",{"part":"snippet,statistics,status","id":",".join(ids)})["items"]
        for item in videos:
            if item["id"] not in ids or item["snippet"]["channelId"]!=CHANNEL:raise ValueError("wrong video")
            if item["status"]["privacyStatus"]!="public" or item["status"].get("uploadStatus")!="processed":continue
            s=item.get("statistics",{})
            rows.append({"id":item["id"],"title":item["snippet"]["title"][:160],
                         "published":item["snippet"]["publishedAt"],"format":"VIDEO_UNCLASSIFIED",
                         "metrics":{k:metric(s.get(v)) for k,v in (("views","viewCount"),("likes","likeCount"),("comments","commentCount"))}})
    return {"state":"PARTIAL" if page.get("nextPageToken") else "OBSERVED","account":account,"posts":rows,
            "scope":"Channel cumulative counters; latest ten upload entries, public processed videos only; no retention or watch time."}

def metrics_instagram(ssm,now,read=request):
    token=secure(ssm,"/launchlayer/instagram/access-token")
    def get(path,params):return read(IG_BASE+path+"?"+urlencode(params),token)
    actor=get("me",{"fields":"user_id,username,followers_count,media_count"})
    if str(actor["user_id"])!=IG_ACTOR or actor["username"].casefold()!="launchlayer.tech":raise ValueError("wrong Instagram account")
    page=get(IG_ACTOR+"/media",{"fields":"id,username,timestamp,media_type,media_product_type,caption,like_count,comments_count","limit":5})
    partial=bool(page.get("paging",{}).get("next"))
    def one(item):
        ident=str(item.get("id",""))
        if not re.fullmatch(r"[0-9]+",ident) or item.get("username","").casefold()!="launchlayer.tech":return None
        counters={"likes":metric(item.get("like_count")),"comments":metric(item.get("comments_count"))}
        # Query supported insights individually: one unsupported metric does not
        # discard the rest. No substitute for absent counts.
        for name in ("reach","saved","shares","views"):
            counters[name]=None
            try:
                result=get(ident+"/insights",{"metric":name})
                matches=[x for x in result["data"] if x.get("name")==name and x.get("period") in ("lifetime",None)]
                if len(matches)==1 and len(matches[0].get("values",[]))==1:
                    counters[name]=metric(matches[0]["values"][0].get("value"))
            except Exception:pass
        return {"id":ident,"title":re.sub(r"(?i)https?://\S+|[\w.+-]+@[\w.-]+\.[a-z]{2,}","[redacted]",str(item.get("caption") or ""))[:160],
                "published":item.get("timestamp"),"format":item.get("media_product_type") or item.get("media_type") or "UNKNOWN","metrics":counters}
    with ThreadPoolExecutor(max_workers=5) as pool:rows=[x for x in pool.map(one,page["data"][:5]) if x]
    partial=partial or len(rows)!=len(page["data"]) or any(v is None for x in rows for v in x["metrics"].values())
    return {"state":"PARTIAL" if partial else "OBSERVED","account":{"followers":metric(actor.get("followers_count")),"media_count":metric(actor.get("media_count"))},
            "posts":rows,"scope":"Latest five media entries; cumulative counters and available lifetime Insights. Missing fields are unknown."}

def analytics_run(table,day,slot,now,collectors,clock=lambda:datetime.now(IST)):
    local=now.astimezone(IST)
    if day!=local.date().isoformat() or slot not in ANALYTICS_SLOTS:return {"status":"REJECTED"}
    start=datetime.fromisoformat(day+"T"+slot[:2]+":"+slot[2:]+":00+05:30")
    if not timedelta(0)<=local-start<timedelta(minutes=30):return {"status":"OUTSIDE_CHECKPOINT"}
    # This is NOT the daily community-review result. A distinct suffix under
    # the existing engagement result namespace keeps the permission bounded.
    key="nickfury#result#"+day+"#analytics-"+slot+"#engagement"
    expiry=int(now.timestamp())+TTL
    base={"day":day,"slot":slot,"producer":"Captain America","kind":"native_social_metrics_v1"}
    try:table.put_item(Item={"pk":key,"status":"RUNNING","data":json.dumps(base),"expires":expiry},ConditionExpression="attribute_not_exists(pk)")
    except ClientError as exc:
        if exc.response["Error"]["Code"]=="ConditionalCheckFailedException":return {"status":"ALREADY_CLAIMED"}
        raise
    def guarded(item):
        ch,fn=item
        try:return ch,fn(now)
        except Exception as exc:
            code=getattr(exc,"code",None)
            return ch,{"state":"UNAVAILABLE","reason":type(exc).__name__,"http_status":code if type(code) is int and 400<=code<=599 else None,"account":{},"posts":[]}
    with ThreadPoolExecutor(max_workers=2) as pool:channels=dict(pool.map(guarded,collectors.items()))
    channels["LinkedIn"]={"state":"NOT_CONNECTED","reason":"Native company analytics credential not accessible to this runtime","account":{},"posts":[]}
    report={**base,"observed_at":now.isoformat(),"completed_at":clock().isoformat(),"channels":channels}
    state="OBSERVED" if any(x["state"] in ("OBSERVED","PARTIAL") for x in channels.values()) else "BLOCKED"
    record={**base,"status":state,"report":report,"report_sha256":digest(report)}
    table.put_item(Item={"pk":key,"status":state,"data":json.dumps(record,ensure_ascii=False),"expires":expiry},ConditionExpression="#s=:running",ExpressionAttributeNames={"#s":"status"},ExpressionAttributeValues={":running":"RUNNING"})
    return {"status":state,"day":day,"slot":slot,"coverage":{k:v["state"] for k,v in channels.items()}}

def handler(event,context):
    import boto3
    if isinstance(event,dict) and set(event)=={"action","day","slot"} and event["action"]=="captain_america_analytics":
        ssm=boto3.client("ssm")
        result=analytics_run(boto3.resource("dynamodb").Table(os.environ["WORKFLOW_TABLE"]),event["day"],event["slot"],datetime.now(IST),{"YouTube":lambda n:metrics_youtube(ssm,n),"Instagram":lambda n:metrics_instagram(ssm,n)})
        print(json.dumps(result));return result
    if not isinstance(event,dict) or set(event)!={"action","day"} or event["action"]!="captain_america_engagement":
        return {"status":"REJECTED"}
    ssm=boto3.client("ssm")
    result=run(boto3.resource("dynamodb").Table(os.environ["WORKFLOW_TABLE"]),event["day"],datetime.now(IST),
               {"YouTube":lambda now:youtube(ssm,now),"Instagram":lambda now:instagram(ssm,now)})
    print(json.dumps(result))
    return result
