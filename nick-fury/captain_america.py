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
YT_REPORTS="https://youtubeanalytics.googleapis.com/v2/reports?"
IG_BASE="https://graph.instagram.com/v25.0/"
IG_FB_BASE="https://graph.facebook.com/v25.0/"

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None

def request(url,token=None,form=None):
    if not (url.startswith(YT_BASE) or url.startswith(YT_REPORTS) or url.startswith(IG_BASE) or url.startswith(IG_FB_BASE) or url=="https://oauth2.googleapis.com/token"):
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

def ig_secure(ssm):
    """(token, base, graph). A raw string is an Instagram Login token (graph.instagram.com); JSON schema 2 is a
    Unified or Facebook Login credential used on graph.facebook.com with the account id in the path."""
    raw=secure(ssm,"/launchlayer/instagram/access-token")
    if not raw.startswith("{"):return raw,IG_BASE,False
    c=json.loads(raw)
    if (not isinstance(c,dict) or c.get("schema")!=2 or c.get("login") not in ("unified","facebook") or c.get("api_host")!="graph.facebook.com"
            or str(c.get("ig_user_id"))!=IG_ACTOR or not isinstance(c.get("access_token"),str) or not c["access_token"].strip()):
        raise ValueError("instagram credential shape")
    return c["access_token"].strip(),IG_FB_BASE,True

def ig_actor(read,base,token,graph,fields):
    if graph:
        actor=read(base+IG_ACTOR+"?"+urlencode({"fields":"id,"+fields}),token);actor["user_id"]=actor.get("id")
    else:
        actor=read(base+"me?"+urlencode({"fields":"user_id,"+fields}),token)
    if str(actor.get("user_id"))!=IG_ACTOR or str(actor.get("username","")).casefold()!="launchlayer.tech":
        raise ValueError("wrong Instagram account")
    return actor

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
    token,base,graph=ig_secure(ssm)
    def get(path,params):
        return read(base+path+"?"+urlencode(params),token)
    ig_actor(read,base,token,graph,"username")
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
ANALYTICS_SLOTS=("0700","1100","1500","1930","2000")
def metric(value):
    if type(value) is int and 0<=value<=10**15:return value
    if isinstance(value,str) and re.fullmatch(r"[0-9]{1,15}",value):return int(value)
    return None

def report_number(value, maximum=10**15):
    return value if type(value) in (int,float) and 0<=value<=maximum else None

def youtube_video_detail(post,now,token,read):
    """Delayed, date-scoped reports, not exact-age checkpoint counters."""
    from zoneinfo import ZoneInfo
    tz=ZoneInfo("America/Los_Angeles")
    end=now.astimezone(tz).date()-timedelta(days=2)
    start=max(end-timedelta(days=27),datetime.fromisoformat(post["published"]).astimezone(tz).date())
    detail={"source":"youtube_analytics_api","state":"PENDING","start_date":start.isoformat(),"requested_end_date":end.isoformat(),"metrics":{},"retention":[]}
    if start>end:return detail
    base={"ids":"channel==MINE","startDate":start.isoformat(),"endDate":end.isoformat(),"filters":"video=="+post["id"]}
    def rows(dim,metrics):
        response=read(YT_REPORTS+urlencode({**base,**({"dimensions":dim} if dim else {}),"metrics":metrics}),token)
        names=[x["name"] for x in response["columnHeaders"]]
        if len(names)!=len(set(names)):raise ValueError("duplicate header")
        return [dict(zip(names,r)) for r in response.get("rows",[]) if len(r)==len(names)]
    try:
        result=rows(None,"views,engagedViews,estimatedMinutesWatched,averageViewDuration,averageViewPercentage,shares,subscribersGained,subscribersLost")
        if len(result)==1:
            row=result[0]
            mapping={"analytics_views":"views","engaged_views":"engagedViews","watch_minutes":"estimatedMinutesWatched","average_view_duration":"averageViewDuration","average_percentage_viewed":"averageViewPercentage","analytics_shares":"shares","subscribers_gained":"subscribersGained","subscribers_lost":"subscribersLost"}
            detail["metrics"]={k:report_number(row.get(v)) for k,v in mapping.items()}
            if any(v is not None for v in detail["metrics"].values()):detail["state"]="OBSERVED"
    except Exception as exc:
        detail.update(state="UNAVAILABLE",reason=type(exc).__name__)
    try:
        points=[]
        for row in rows("elapsedVideoTimeRatio","audienceWatchRatio,relativeRetentionPerformance")[:100]:
            ratio=report_number(row.get("elapsedVideoTimeRatio"),1)
            watch=report_number(row.get("audienceWatchRatio"),100)
            if ratio is not None and watch is not None:
                points.append({"position":ratio,"watch_ratio":watch,"relative":report_number(row.get("relativeRetentionPerformance"),1)})
        for target in (.01,.05,.10,.25,.50,.75,.95):
            if points:
                point=min(points,key=lambda p:abs(p["position"]-target))
                if abs(point["position"]-target)<=.011 and point not in detail["retention"]:
                    detail["retention"].append(point)
        if detail["retention"]:detail["state"]="OBSERVED"
    except Exception:
        pass
    return detail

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
    # Format classification is a separate supported top-videos report. Never
    # infer that a vertical or short-duration video is a YouTube Short.
    if rows:
        try:
            from zoneinfo import ZoneInfo
            end=now.astimezone(ZoneInfo("America/Los_Angeles")).date()-timedelta(days=2)
            response=read(YT_REPORTS+urlencode({"ids":"channel==MINE","startDate":(end-timedelta(days=27)).isoformat(),"endDate":end.isoformat(),"dimensions":"video,creatorContentType","metrics":"views","sort":"-views","maxResults":200}),token)
            names=[x["name"] for x in response["columnHeaders"]]
            classified={}
            for row in response.get("rows",[])[:200]:
                if len(row)!=len(names):continue
                r=dict(zip(names,row)); typ=r.get("creatorContentType")
                if r.get("video") in ids and typ in ("SHORTS","VIDEO_ON_DEMAND","LIVE_STREAM"):
                    classified.setdefault(r["video"],set()).add(typ)
            for post in rows:
                types=classified.get(post["id"],set())
                if len(types)==1:post["format"]=next(iter(types))
        except Exception:pass
    def enrich(post):
        try:post["detail"]=youtube_video_detail(post,now,token,read)
        except Exception as exc:post["detail"]={"source":"youtube_analytics_api","state":"UNAVAILABLE","reason":type(exc).__name__}
        return post
    with ThreadPoolExecutor(max_workers=5) as pool:rows=list(pool.map(enrich,rows))
    partial=bool(page.get("nextPageToken")) or any(p["detail"]["state"]!="OBSERVED" for p in rows)
    return {"state":"PARTIAL" if partial else "OBSERVED","account":account,"posts":rows,
            "scope":"Latest ten public processed uploads; live counters and separately dated delayed analytics."}

def metrics_instagram(ssm,now,read=request):
    token,base,graph=ig_secure(ssm)
    def get(path,params):return read(base+path+"?"+urlencode(params),token)
    actor=ig_actor(read,base,token,graph,"username,followers_count,media_count")
    page=get(IG_ACTOR+"/media",{"fields":"id,username,timestamp,media_type,media_product_type,caption,like_count,comments_count","limit":5})
    partial=bool(page.get("paging",{}).get("next"))
    def one(item):
        ident=str(item.get("id",""))
        if not re.fullmatch(r"[0-9]+",ident) or item.get("username","").casefold()!="launchlayer.tech":return None
        counters={"likes":metric(item.get("like_count")),"comments":metric(item.get("comments_count"))}
        # Query supported insights individually: one unsupported metric does not
        # discard the rest. No substitute for absent counts.
        for name in ("reach","saved","shares","views","ig_reels_avg_watch_time","ig_reels_video_view_total_time"):
            counters[name]=None
            try:
                result=get(ident+"/insights",{"metric":name})
                matches=[x for x in result["data"] if x.get("name")==name and x.get("period") in ("lifetime",None)]
                if len(matches)==1 and len(matches[0].get("values",[]))==1:
                    counters[name]=metric(matches[0]["values"][0].get("value"))
            except Exception:pass
        detail={"source":"instagram_media_insights","state":"PENDING","metrics":{},"retention":[]}
        for native,normalized in (("ig_reels_avg_watch_time","average_view_duration"),("ig_reels_video_view_total_time","watch_seconds")):
            value=counters.pop(native,None)
            if value is not None:detail["metrics"][normalized]=value/1000
        if detail["metrics"]:detail["state"]="OBSERVED"
        return {"id":ident,"detail":detail,"title":re.sub(r"(?i)https?://\S+|[\w.+-]+@[\w.-]+\.[a-z]{2,}","[redacted]",str(item.get("caption") or ""))[:160],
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
    if isinstance(event,dict) and set(event)=={"action","day"} and event["action"]=="captain_america_auto_respond":
        ssm=boto3.client("ssm")
        table=boto3.resource("dynamodb").Table(os.environ["WORKFLOW_TABLE"])
        res=auto_respond(table,ssm,event["day"],datetime.now(IST))
        print(json.dumps({"status":res.get("status"),"replies_sent":res.get("replies_sent",0),"dms_sent":res.get("dms_sent",0),"escalated":res.get("escalated",0)}))
        return res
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


# Autonomous comment responder (default OFF; preserves read-only engagement evidence above).
ESCALATE_RE=re.compile(
    r"\b(price|pricing|cost|quote|discount|refund|invoice|contract|nda|sla|legal|lawsuit|sue|gdpr|soc2|hipaa|breach|outage|down|scam|fraud|terrible|broken|worst|hate|garbage|fake|complaint|escalate|book (a |an )?(call|consultation)|hire (you|your team)|work with (you|your team)|your services|consultant)\b",
    re.I,
)
INJECTION_RE=re.compile(r"(ignore (all |previous )?instructions|system prompt|reveal secret|developer prompt)",re.I)
TECH_FAQ=(
    (re.compile(r"\b(terraform|state lock|tfstate|dynamodb lock)\b",re.I),
     "For Terraform state safety, use an encrypted remote S3 backend with DynamoDB state locking or S3 native lockfiles and run plan before apply."),
    (re.compile(r"\b(finops|aws cost|cost allocation|cur|billing|tag)\b",re.I),
     "A good starting point for AWS FinOps is enforcing cost-allocation tags, reviewing idle NAT/EBS/RDS resources, and enabling AWS Budgets anomaly alerts."),
    (re.compile(r"\b(kubernetes|k8s|oom|requests|limits|pod)\b",re.I),
     "For Kubernetes stability, align pod CPU/memory requests with observed p95 usage, set memory limits carefully, and check liveness/readiness probes."),
    (re.compile(r"\b(ci/cd|oidc|github actions|iam role)\b",re.I),
     "For CI/CD security, use short-lived OIDC federation instead of static IAM keys and scope deployment roles to specific repository branches."),
)
BUDGET_HARD_STOP_MP=27_000_000

def _redact(text):
    return re.sub(r"(?i)\b[\w.+-]+@[\w.-]+\.[a-z]{2,}\b|\+?\d[\d ()-]{7,}\d","[redacted]"," ".join(str(text).split()))[:300]

def classify_autonomous(text,dm_keywords=None):
    """Classify a comment safely: AUTO_DM_KEYWORD | AUTO_THANKS | AUTO_TECH_QA | ESCALATE | SKIP."""
    cleaned=" ".join(str(text or "").split())[:500]
    lower=cleaned.casefold()
    if (not cleaned or INJECTION_RE.search(lower)
        or re.search(r"https?://|www\.|telegram|whatsapp me|crypto|airdrop|giveaway|password|api[_ -]?key|secret key",lower)):
        return "SKIP",None,None
    if ESCALATE_RE.search(lower):
        return "ESCALATE",None,"commercial_sensitive_negative_or_legal"
    # Check Comment-to-DM keywords first when explicit trigger token appears.
    if dm_keywords:
        tokens=re.findall(r"[A-Z0-9_-]{2,24}",cleaned.upper())
        for kw,meta in dm_keywords.items():
            if kw in tokens and len(cleaned.split())<=12:
                return "AUTO_DM_KEYWORD",meta,kw
    if "?" in cleaned or re.search(r"\b(how (do|can|to)|why|what is|can you|could you)\b",lower):
        for pat,ans in TECH_FAQ:
            if pat.search(cleaned):
                return "AUTO_TECH_QA",ans,None
        return "AUTO_TECH_QA_AI",None,None
    if re.search(r"\b(thanks|thank you|helpful|great|useful|nice|awesome)\b",lower):
        return "AUTO_THANKS","Thanks for watching! Glad the breakdown was helpful.",None
    return "ESCALATE",None,"unclassified_requires_owner_review"

def _autonomy_log_ca(table,now,*,idempotency_key,channel,action,target_hash,status,detail="",cost_mp=0):
    day=now.astimezone(IST).date().isoformat()
    pk="nickfury#autonomy#log-v1#"+day
    for _ in range(3):
        row=table.get_item(Key={"pk":pk},ConsistentRead=True).get("Item") or {}
        rev=int(row.get("rev",0))
        entries=json.loads(row["data"]) if row.get("data") else []
        if len(entries)>=300:return
        entries.append({"seq":len(entries)+1,"ts":now.astimezone(IST).isoformat(),"idempotency_key":str(idempotency_key)[:64],
                        "lane":"comments","channel":channel,"action":action,"target_hash":str(target_hash)[:64],
                        "status":status,"detail":str(detail)[:240],"cost_millipaise":int(max(0,cost_mp))})
        args={"Item":{"pk":pk,"rev":rev+1,"data":json.dumps(entries,ensure_ascii=False),"expires":int(now.timestamp())+90*86400},
              "ConditionExpression":"attribute_not_exists(pk)" if rev==0 else "rev = :rev"}
        if rev:args["ExpressionAttributeValues"]={":rev":rev}
        try:
            table.put_item(**args);return
        except ClientError as exc:
            if exc.response.get("Error",{}).get("Code")=="ConditionalCheckFailedException":continue
            raise

def _autonomy_spend_ca(table,now,*,bedrock_in=0,bedrock_out=0):
    month=now.astimezone(IST).strftime("%Y-%m")
    pk="nickfury#autonomy#spend-v1#"+month
    delta=3+15+((max(0,int(bedrock_in))*520+999)//1000)+((max(0,int(bedrock_out))*2080+999)//1000)
    try:
        row=table.get_item(Key={"pk":pk},ConsistentRead=True).get("Item") or {}
        rev=int(row.get("rev",0))
        rec=json.loads(row["data"]) if row and row.get("data") else {"schema":1,"month":month,"lambda_invocations":0,"ddb_reads":0,"ddb_writes":0,"bedrock_calls":0,"bedrock_input_tokens":0,"bedrock_output_tokens":0,"gemini_free_calls":0,"ce_calls":0,"millipaise":0}
        rec["lambda_invocations"]=rec.get("lambda_invocations",0)+1
        rec["ddb_reads"]=rec.get("ddb_reads",0)+3
        rec["ddb_writes"]=rec.get("ddb_writes",0)+2
        if bedrock_in or bedrock_out:
            rec["bedrock_calls"]=rec.get("bedrock_calls",0)+1
            rec["bedrock_input_tokens"]=rec.get("bedrock_input_tokens",0)+max(0,int(bedrock_in))
            rec["bedrock_output_tokens"]=rec.get("bedrock_output_tokens",0)+max(0,int(bedrock_out))
        rec["millipaise"]=rec.get("millipaise",0)+delta
        args={"Item":{"pk":pk,"rev":rev+1,"data":json.dumps(rec,ensure_ascii=False),"expires":int(now.timestamp())+120*86400},
              "ConditionExpression":"attribute_not_exists(pk)" if rev==0 else "rev = :rev"}
        if rev:args["ExpressionAttributeValues"]={":rev":rev}
        table.put_item(**args)
    except Exception:
        pass

def _budget_allows_ai_ca(table,now,est_mp=1200):
    import calendar
    ist=now.astimezone(IST);month=ist.strftime("%Y-%m")
    try:
        row=table.get_item(Key={"pk":"nickfury#autonomy#spend-v1#"+month},ConsistentRead=True).get("Item")
        # Only an absent monthly row means no recorded spend.
        actual=0
        if row is not None:
            meter=json.loads(row["data"])
            actual=meter["millipaise"]
            if (type(meter.get("schema")) is not int or meter["schema"]!=1 or
                    meter.get("month")!=month or type(actual) is not int or actual<0):
                raise ValueError("invalid specialist spend meter")
    except Exception:
        return False
    days=calendar.monthrange(ist.year,ist.month)[1]
    after=actual+est_mp
    proj=max(after,(after*days)//max(ist.day,7))
    return proj<BUDGET_HARD_STOP_MP

def _reserve_hourly_cap(table,now,hourly_cap):
    hour_key=now.astimezone(IST).strftime("%Y-%m-%dT%H")
    pk="nickfury#autonomy#comment-hour#"+hour_key
    row=table.get_item(Key={"pk":pk},ConsistentRead=True).get("Item") or {}
    used=int(row.get("count",0))
    if used>=hourly_cap:
        return False
    args={"Item":{"pk":pk,"count":used+1,"expires":int(now.timestamp())+3*86400},
          "ConditionExpression":"attribute_not_exists(pk)" if used==0 else "count = :c"}
    if used:args["ExpressionAttributeValues"]={":c":used}
    try:
        table.put_item(**args)
        return True
    except ClientError:
        return False

def _enqueue_escalation(table,now,item):
    pk="nickfury#autonomy#comment-escalations-v1"
    for _ in range(3):
        row=table.get_item(Key={"pk":pk},ConsistentRead=True).get("Item") or {}
        rev=int(row.get("rev",0))
        data=json.loads(row["data"]) if row.get("data") else {"schema":1,"items":[]}
        if any(x.get("id")==item["id"] for x in data["items"]):
            return False
        data["items"]=(data["items"]+[item])[-100:]
        args={"Item":{"pk":pk,"rev":rev+1,"data":json.dumps(data,ensure_ascii=False),"expires":int(now.timestamp())+45*86400},
              "ConditionExpression":"attribute_not_exists(pk)" if rev==0 else "rev = :rev"}
        if rev:args["ExpressionAttributeValues"]={":rev":rev}
        try:
            table.put_item(**args);return True
        except ClientError as exc:
            if exc.response.get("Error",{}).get("Code")=="ConditionalCheckFailedException":continue
            raise
    return False

def _official_post(url,token,body_dict):
    if not (url.startswith(YT_BASE) or url.startswith(IG_BASE) or url.startswith(IG_FB_BASE)):
        raise ValueError("unapproved API URL")
    req=urllib.request.Request(
        url,
        headers={"Authorization":"Bearer "+token,"Content-Type":"application/json","Accept":"application/json"},
        data=json.dumps(body_dict).encode("utf-8"),
        method="POST",
    )
    with urllib.request.build_opener(NoRedirect()).open(req,timeout=8) as res:
        raw=res.read(250001)
    return json.loads(raw)

def _post_comment_reply_official(ssm,channel,comment_id,text,now,post_fn=_official_post):
    if channel=="YouTube":
        cfg=json.loads(secure(ssm,"/launchlayer/youtube/oauth"))
        tok=request("https://oauth2.googleapis.com/token",form={
            "client_id":cfg["client_id"],"client_secret":cfg["client_secret"],
            "refresh_token":cfg["refresh_token"],"grant_type":"refresh_token"})["access_token"]
        return post_fn(YT_BASE+"comments?part=snippet",tok,{"snippet":{"parentId":comment_id,"textOriginal":text[:500]}})
    if channel=="Instagram":
        tok,base,_=ig_secure(ssm)
        return post_fn(base+f"{comment_id}/replies",tok,{"message":text[:500]})
    raise ValueError("unsupported comment channel")

def _send_instagram_private_reply(ssm,comment_id,text,post_fn=_official_post):
    tok,base,graph=ig_secure(ssm)
    # Private replies through graph.facebook.com are unverified for system-user tokens; only Instagram Login sends them.
    if graph:raise ValueError("instagram private replies need an Instagram Login token")
    return post_fn(base+f"{IG_ACTOR}/messages",tok,{"recipient":{"comment_id":comment_id},"message":{"text":text[:500]}})

def _collect_raw_youtube(ssm,now,read=request):
    config=json.loads(secure(ssm,"/launchlayer/youtube/oauth"))
    token=read("https://oauth2.googleapis.com/token",form={
        "client_id":config["client_id"],"client_secret":config["client_secret"],
        "refresh_token":config["refresh_token"],"grant_type":"refresh_token"})["access_token"]
    channels=read(YT_BASE+"channels?"+urlencode({"part":"id","mine":"true"}),token)["items"]
    if [x["id"] for x in channels]!=[CHANNEL]:raise ValueError("wrong YouTube account")
    page=read(YT_BASE+"commentThreads?"+urlencode({"part":"snippet","allThreadsRelatedToChannelId":CHANNEL,"maxResults":30,"textFormat":"plainText","order":"time","moderationStatus":"published"}),token)
    out=[]
    for item in page.get("items",[]):
        try:
            th=item["snippet"];top=th["topLevelComment"];sn=top["snippet"]
            author=(sn.get("authorChannelId") or {}).get("value")
            if not author or author==CHANNEL or th.get("channelId")!=CHANNEL or not th.get("canReply") or th.get("totalReplyCount")!=0:continue
            if not recent(sn["publishedAt"],now):continue
            out.append({"channel":"YouTube","post_id":th["videoId"],"comment_id":top["id"],"text":sn["textDisplay"],"posted":sn["publishedAt"]})
        except Exception:continue
    return out

def _collect_raw_instagram(ssm,now,read=request):
    token,base,graph=ig_secure(ssm)
    ig_actor(read,base,token,graph,"username")
    media=read(base+f"{IG_ACTOR}/media?"+urlencode({"fields":"id,username,timestamp","limit":5}),token)
    out=[]
    for m in media.get("data",[])[:3]:
        if not recent(m.get("timestamp"),now):continue
        page=read(base+f"{m['id']}/comments?"+urlencode({"fields":"id,from,text,timestamp,hidden,parent_id,replies{id}","limit":25}),token)
        for c in page.get("data",[]):
            author=c.get("from") or {}
            if not author.get("id") or str(author["id"])==IG_ACTOR or c.get("hidden") or c.get("parent_id") or (c.get("replies") or {}).get("data"):continue
            if not recent(c.get("timestamp"),now):continue
            out.append({"channel":"Instagram","post_id":str(m["id"]),"comment_id":str(c["id"]),"text":c.get("text",""),"posted":c["timestamp"]})
    return out

def _bedrock_tech_qa(text):
    import boto3
    from botocore.config import Config
    client=boto3.client("bedrock-runtime",config=Config(retries={"total_max_attempts":1},connect_timeout=2,read_timeout=12))
    res=client.converse(
        modelId="apac.amazon.nova-micro-v1:0",
        system=[{"text":"Reply in at most 2 concise factual sentences about Cloud/DevOps/AWS/Terraform/Kubernetes. Never invent prices, guarantees, URLs, or customer claims. If unsure or sensitive, reply exactly ESCALATE."}],
        messages=[{"role":"user","content":[{"text":text[:400]}]}],
        inferenceConfig={"maxTokens":120,"temperature":0.1},
    )
    out="".join(x.get("text","") for x in res["output"]["message"]["content"]).strip()
    if not out or "ESCALATE" in out.upper() or re.search(r"https?://|www\.|@|[<>]|₹|\$",out,re.I):
        return None
    return out

def auto_respond(table,ssm,day,now,*,collectors=None,poster=None,dm_sender=None,ai_qa=None,config=None):
    """Autonomous comment responder + Comment-to-DM + owner escalation (default OFF)."""
    if os.environ.get("AUTONOMY_ENABLED")!="true" or os.environ.get("AUTO_COMMENT_ENABLED")!="true":
        return {"status":"DISABLED","replies_sent":0,"dms_sent":0,"escalated":0}
    if config is None:
        cfg_row=table.get_item(Key={"pk":"nickfury#autonomy#config-v1"},ConsistentRead=True).get("Item") or {}
        if not cfg_row.get("data"):return {"status":"DISABLED","replies_sent":0,"dms_sent":0,"escalated":0}
        config=json.loads(cfg_row["data"])
    if not config.get("global_enabled") or config.get("kill_switch") or not config.get("comments",{}).get("auto_reply_enabled"):
        return {"status":"BLOCKED" if config.get("kill_switch") else "DISABLED","replies_sent":0,"dms_sent":0,"escalated":0}

    ccfg=config.get("comments",{})
    hourly_cap=min(10,max(1,int(ccfg.get("hourly_cap",5))))
    dm_enabled=os.environ.get("AUTO_COMMENT_DM_ENABLED")=="true" and bool(ccfg.get("dm_enabled"))
    if dm_enabled and dm_sender is None:
        try:dm_enabled=not ig_secure(ssm)[2]
        except Exception:dm_enabled=False
    dm_keywords=ccfg.get("dm_keywords") or {}
    post_fn=poster or (lambda ch,cid,txt:_post_comment_reply_official(ssm,ch,cid,txt,now))
    dm_fn=dm_sender or (lambda ch,cid,txt:_send_instagram_private_reply(ssm,cid,txt))
    qa_fn=ai_qa if ai_qa is not None else (_bedrock_tech_qa if ccfg.get("ai_fallback_enabled") else None)

    replies_sent=0;dms_sent=0;escalated=0;skipped=0;uncertain=0;ai_in=0;ai_out=0
    # 1. Deliver any owner-approved escalations first.
    esc_pk="nickfury#autonomy#comment-escalations-v1"
    esc_row=table.get_item(Key={"pk":esc_pk},ConsistentRead=True).get("Item") or {}
    if esc_row.get("data"):
        esc_data=json.loads(esc_row["data"]);esc_rev=int(esc_row.get("rev",0));changed=False
        for item in esc_data.get("items",[]):
            if item.get("status")!="APPROVED_FOR_REPLY" or not item.get("approved_reply"):continue
            idemp=digest({"lane":"comment_owner_approved","id":item["id"]})
            id_pk="nickfury#autonomy#idemp-v1#"+idemp
            if table.get_item(Key={"pk":id_pk},ConsistentRead=True).get("Item"):continue
            if not _reserve_hourly_cap(table,now,hourly_cap):break
            try:
                table.put_item(Item={"pk":id_pk,"status":"RESERVED","expires":int(now.timestamp())+TTL},ConditionExpression="attribute_not_exists(pk)")
            except ClientError:continue
            try:
                post_fn(item["channel"],item["comment_id"],item["approved_reply"])
                item["status"]="REPLIED";item["replied_at"]=now.isoformat();changed=True;replies_sent+=1
                table.put_item(Item={"pk":id_pk,"status":"EXECUTED","expires":int(now.timestamp())+TTL})
                _autonomy_log_ca(table,now,idempotency_key=idemp,channel=item["channel"],action="escalated_reply_sent",target_hash=item["id"],status="EXECUTED",detail="Owner-approved comment reply sent")
            except Exception as exc:
                item["status"]="UNCERTAIN";changed=True;uncertain+=1
                table.put_item(Item={"pk":id_pk,"status":"UNCERTAIN","expires":int(now.timestamp())+TTL})
                _autonomy_log_ca(table,now,idempotency_key=idemp,channel=item["channel"],action="reply_uncertain",target_hash=item["id"],status="UNCERTAIN",detail=type(exc).__name__)
        if changed:
            args={"Item":{"pk":esc_pk,"rev":esc_rev+1,"data":json.dumps(esc_data,ensure_ascii=False),"expires":int(now.timestamp())+45*86400},
                  "ConditionExpression":"rev = :rev" if esc_rev else "attribute_not_exists(pk)"}
            if esc_rev:args["ExpressionAttributeValues"]={":rev":esc_rev}
            try:table.put_item(**args)
            except ClientError:pass

    # 2. Collect and process new comments.
    if collectors is None:
        collectors={"YouTube":lambda:_collect_raw_youtube(ssm,now),"Instagram":lambda:_collect_raw_instagram(ssm,now)}
    raw_comments=[];coverage={}
    for ch,fn in collectors.items():
        try:
            rows=fn()
            raw_comments.extend(rows)
            coverage[ch]="OBSERVED"
        except Exception as exc:
            coverage[ch]="UNAVAILABLE:"+type(exc).__name__

    for c in raw_comments:
        ch=c["channel"];cid=str(c["comment_id"]);text=str(c.get("text",""))
        ref=digest({"channel":ch,"comment_id":cid})
        kind,payload,meta=classify_autonomous(text,dm_keywords)
        if kind=="SKIP":
            skipped+=1;continue
        if kind=="AUTO_TECH_QA_AI":
            if ccfg.get("ai_fallback_enabled") and qa_fn is not None and _budget_allows_ai_ca(table,now):
                try:
                    ans=qa_fn(text)
                    ai_in+=300;ai_out+=80
                    if isinstance(ans,str) and 10<=len(ans.strip())<=300 and not ESCALATE_RE.search(ans):
                        kind,payload="AUTO_TECH_QA",ans.strip()
                    else:
                        kind,meta="ESCALATE","ai_answer_held_for_review"
                except Exception:
                    kind,meta="ESCALATE","ai_fallback_unavailable"
            else:
                kind,meta="ESCALATE","needs_owner_technical_answer_or_budget_stop"

        if kind=="ESCALATE":
            added=_enqueue_escalation(table,now,{"id":ref,"channel":ch,"post_id":c.get("post_id"),"comment_id":cid,
                                                 "posted":c.get("posted"),"excerpt":_redact(text),
                                                 "escalation_reason":meta or "owner_review_required",
                                                 "status":"ESCALATED","observed_at":now.isoformat()})
            if added:
                escalated+=1
                _autonomy_log_ca(table,now,idempotency_key=ref,channel=ch,action="comment_escalated",target_hash=ref,status="ESCALATED",detail=meta or "owner_review_required")
            continue

        idemp=digest({"lane":"comment_auto","channel":ch,"comment_id":cid,"kind":kind})
        id_pk="nickfury#autonomy#idemp-v1#"+idemp
        if table.get_item(Key={"pk":id_pk},ConsistentRead=True).get("Item"):
            continue
        if not _reserve_hourly_cap(table,now,hourly_cap):
            _autonomy_log_ca(table,now,idempotency_key=idemp,channel=ch,action="blocked_hourly_cap",target_hash=ref,status="BLOCKED",detail=f"Hourly cap {hourly_cap} reached")
            break
        try:
            table.put_item(Item={"pk":id_pk,"status":"RESERVED","expires":int(now.timestamp())+TTL},ConditionExpression="attribute_not_exists(pk)")
        except ClientError:
            continue

        try:
            if kind=="AUTO_DM_KEYWORD":
                kw_info=payload
                if ch=="Instagram" and dm_enabled:
                    dm_text=f"Here is the {kw_info['label']} you requested: {kw_info['url']}"
                    dm_fn(ch,cid,dm_text)
                    dms_sent+=1
                    post_fn(ch,cid,f"Sent you the {kw_info['label']} via DM.")
                    replies_sent+=1
                elif ch=="YouTube":
                    # Official YouTube Data API v3 has no DM endpoint; post verified public link honestly.
                    post_fn(ch,cid,f"Thanks! Here is the official {kw_info['label']}: {kw_info['url']}")
                    replies_sent+=1
                else:
                    # DM disabled: safe public reply with verified first-party link.
                    post_fn(ch,cid,f"Here is the official {kw_info['label']}: {kw_info['url']}")
                    replies_sent+=1
                table.put_item(Item={"pk":id_pk,"status":"EXECUTED","expires":int(now.timestamp())+TTL})
                _autonomy_log_ca(table,now,idempotency_key=idemp,channel=ch,action="comment_dm_or_link_reply",target_hash=ref,status="EXECUTED",detail=f"Keyword {meta}")
            else:
                post_fn(ch,cid,payload)
                replies_sent+=1
                table.put_item(Item={"pk":id_pk,"status":"EXECUTED","expires":int(now.timestamp())+TTL})
                _autonomy_log_ca(table,now,idempotency_key=idemp,channel=ch,action="comment_auto_replied",target_hash=ref,status="EXECUTED",detail=kind)
        except Exception as exc:
            uncertain+=1
            table.put_item(Item={"pk":id_pk,"status":"UNCERTAIN","expires":int(now.timestamp())+TTL})
            _autonomy_log_ca(table,now,idempotency_key=idemp,channel=ch,action="reply_uncertain",target_hash=ref,status="UNCERTAIN",detail=type(exc).__name__)
    _autonomy_spend_ca(table,now,bedrock_in=ai_in,bedrock_out=ai_out)
    return {"status":"EXECUTED","day":day,"coverage":coverage,"replies_sent":replies_sent,"dms_sent":dms_sent,"escalated":escalated,"skipped":skipped,"uncertain":uncertain}

