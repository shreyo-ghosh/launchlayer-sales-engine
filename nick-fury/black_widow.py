"""Black Widow: bounded public research, no content creation or outreach."""
import hashlib
import json
import os
import re
import urllib.request
from urllib.parse import urlencode, urlsplit
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from xml.etree import ElementTree as ET
from botocore.exceptions import ClientError

IST = timezone(timedelta(hours=5, minutes=30))
TTL = 45 * 86400
TOPICS = ("AWS", "Kubernetes", "Terraform", "DevOps", "FinOps", "SRE", "CI/CD", "observability", "cloud infrastructure", "AI infrastructure")
FEEDS = {
    "AWS announcements": "https://aws.amazon.com/about-aws/whats-new/recent/feed/",
    "Kubernetes blog": "https://kubernetes.io/feed.xml",
}
BUYER_TERMS = ("looking for", "seeking", "need a", "need an", "hire", "hiring")
SERVICE_TERMS = ("consultant", "consulting", "contractor", "freelance", "agency", "subcontract")

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

def get(url):
    req=urllib.request.Request(url,headers={"User-Agent":"LaunchLayer-research/1.0","Accept":"application/json, application/rss+xml, application/xml, text/xml"})
    with urllib.request.build_opener(NoRedirect()).open(req,timeout=6) as response:
        raw=response.read(1_000_001)
    if len(raw)>1_000_000:
        raise ValueError("response exceeds cap")
    return raw

def hn(query,now,buyer=False):
    cutoff=int(now.timestamp())-7*86400
    filters=f"created_at_i>{cutoff}" if buyer else f"created_at_i>{cutoff},points>=10,num_comments>=3"
    params=urlencode({"query":query,"tags":"ask_hn" if buyer else "story","numericFilters":filters,"hitsPerPage":20})
    return json.loads(get("https://hn.algolia.com/api/v1/search?"+params))["hits"]

DEV_TAGS={"devops":"DevOps","aws":"AWS","kubernetes":"Kubernetes","terraform":"Terraform","cloud":"cloud infrastructure","ai":"AI infrastructure"}

def dev_articles(tag,now):
    return json.loads(get("https://dev.to/api/articles?"+urlencode({"tag":tag,"top":7,"per_page":15})))

def parse_dev(row,tag,now):
    if not isinstance(row,dict):
        return None
    title=row.get("title");url=row.get("url");reactions=row.get("public_reactions_count");comments=row.get("comments_count")
    tags=row.get("tag_list",[])
    if not isinstance(title,str) or not 5<=len(title)<=240 or not isinstance(url,str) or not isinstance(tags,list) or tag not in tags:
        return None
    try:
        parts=urlsplit(url)
        posted=datetime.fromisoformat(row["published_timestamp"])
        if parts.scheme!="https" or parts.hostname!="dev.to" or parts.username or parts.password or posted.utcoffset() is None or not 0<=(now-posted).total_seconds()<=7*86400:
            return None
    except (TypeError,ValueError,KeyError):
        return None
    if type(reactions) is not int or type(comments) is not int or reactions<5 or comments<1:
        return None
    topic=matching_topic(title) or DEV_TAGS[tag]
    if tag=="ai" and not matching_topic(title):
        return None
    return {"title":title,"topic":topic,"source":"DEV Community","url":url,"posted":posted.isoformat(),
            "type":"discussion","reactions":reactions,"comments":comments,"score":reactions+2*comments}

def official_feed(name,url,now):
    raw=get(url)
    if b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
        raise ValueError("unsafe XML")
    root=ET.fromstring(raw)
    items=[]
    host=urlsplit(url).hostname
    for node in root.findall(".//item")[:50]:
        title=(node.findtext("title") or "").strip()
        link=(node.findtext("link") or "").strip()
        try:
            posted=parsedate_to_datetime(node.findtext("pubDate") or "")
            parts=urlsplit(link)
            if posted.utcoffset() is None or not 0<=(now-posted).total_seconds()<=7*86400:
                continue
            if parts.scheme!="https" or parts.hostname!=host or parts.username or not 5<=len(title)<=240:
                continue
        except (TypeError,ValueError):
            continue
        # Provider announcements are evidence of news, not popularity.
        items.append({"title":title,"source":name,"url":link,"posted":posted.isoformat(),
                      "type":"official_update","topic":"AWS" if name.startswith("AWS") else "Kubernetes"})
    return items[:10]

def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()

def matching_topic(text):
    return next((topic for topic in TOPICS if re.search(r"(?<!\w)"+re.escape(topic)+r"(?!\w)",text,re.I)),None)

def parse_hit(h,now,buyer=False):
    if not isinstance(h,dict):
        return None
    ident=str(h.get("objectID",""));title=h.get("title");created=h.get("created_at_i")
    if not re.fullmatch(r"[0-9]{1,12}",ident) or not isinstance(title,str) or not 5<=len(title)<=240 or type(created) is not int:
        return None
    if not 0<=now.timestamp()-created<=7*86400:
        return None
    topic=matching_topic(title)
    if not topic:
        return None
    entry={"title":title,"topic":topic,"source":"Hacker News","url":"https://news.ycombinator.com/item?id="+ident,
           "posted":datetime.fromtimestamp(created,timezone.utc).isoformat()}
    if buyer:
        text=title.lower()
        if not any(x in text for x in BUYER_TERMS) or not any(x in text for x in SERVICE_TERMS):
            return None
        return dict(entry,type="buyer_candidate",qualification="Unverified public request; confirm buyer, scope, budget and availability before outreach")
    points=h.get("points");comments=h.get("num_comments")
    if type(points) is not int or type(comments) is not int or points<10 or comments<3:
        return None
    return dict(entry,type="discussion",points=points,comments=comments,score=points+2*comments)

def research(now,search=hn,feed=official_feed,dev=dev_articles):
    jobs=[("discussion:"+t,lambda t=t:search(t,now)) for t in TOPICS]
    jobs += [("official:"+n,lambda n=n,u=u:feed(n,u,now)) for n,u in FEEDS.items()]
    jobs += [("buyer:"+t,lambda t=t:search(t,now,True)) for t in ("DevOps","AWS","Kubernetes","Terraform","FinOps")]
    jobs += [("dev:"+t,lambda t=t:dev(t,now)) for t in DEV_TAGS]
    def fetch(job):
        name,fn=job
        try:
            rows=fn()
            if not isinstance(rows,list):
                raise ValueError()
            return name,rows,True
        except Exception:
            return name,[],False
    with ThreadPoolExecutor(max_workers=8) as pool:
        results=list(pool.map(fetch,jobs))
    discussions={};dev_discussions={};updates={};buyers={};coverage={}
    for name,rows,ok in results:
        coverage[name]="OK" if ok else "UNAVAILABLE"
        for row in rows:
            if name.startswith("official:"):
                updates[row["url"]]=row
                continue
            if name.startswith("dev:"):
                entry=parse_dev(row,name.split(":",1)[1],now)
                if entry:
                    dev_discussions[entry["url"]]=entry
                continue
            buyer=name.startswith("buyer:")
            entry=parse_hit(row,now,buyer)
            if entry:
                (buyers if buyer else discussions)[entry["url"]]=entry
    ranked=sorted(discussions.values(),key=lambda x:(x["score"],x["posted"]),reverse=True)[:5]
    dev_ranked=sorted(dev_discussions.values(),key=lambda x:(x["score"],x["posted"]),reverse=True)[:5]
    # Keep rankings within each platform; interleave for editorial diversity.
    ranked=[entry for i in range(max(len(ranked),len(dev_ranked))) for group in (ranked,dev_ranked) if i<len(group) for entry in [group[i]]]
    news=sorted(updates.values(),key=lambda x:x["posted"],reverse=True)[:8]
    candidates=sorted(buyers.values(),key=lambda x:x["posted"],reverse=True)[:10]
    return {"observed_at":now.isoformat(),"window_days":7,"discussions":ranked,"official_updates":news,
            "buyer_candidates":candidates,"coverage":coverage,
            "ranking":"HN points or DEV reactions + 2 × comments, ranked within platform and interleaved; not cross-platform popularity",
            "buyer_scope":"Public Ask HN titles only; no confirmed buyer, budget or available contract",
            "competitor_analysis":"NOT_CONNECTED","linkedin_instagram_youtube_trends":"NOT_CONNECTED"}

def run(table,day,now,researcher=research,clock=lambda:datetime.now(IST)):
    if day!=now.astimezone(IST).date().isoformat():
        return {"status":"REJECTED"}
    planrow=table.get_item(Key={"pk":"nickfury#plan#"+day},ConsistentRead=True).get("Item",{})
    plan=json.loads(planrow.get("data","{}"))
    task=next((t for t in plan.get("tasks",[]) if t["stage"]=="research"),{})
    if task.get("owner")!="Black Widow" or task.get("status")!="ASSIGNED" or task.get("assignment_id")!=day+":research":
        return {"status":"NO_ASSIGNMENT"}
    key="nickfury#result#"+day+"#research"
    base={"assignment_id":task["assignment_id"],"stage":"research","producer":"Black Widow"}
    expiry=int(now.timestamp())+TTL
    try:
        table.put_item(Item={"pk":key,"data":json.dumps(dict(base,status="RUNNING")),"status":"RUNNING","expires":expiry},
                       ConditionExpression="attribute_not_exists(pk)")
    except ClientError as exc:
        if exc.response["Error"]["Code"]=="ConditionalCheckFailedException":
            return {"status":"ALREADY_CLAIMED"}
        raise
    result=dict(base,status="FAILED")
    try:
        report=researcher(now)
        # Only an observed discussion signal satisfies the trending-topic assignment.
        signals=report["discussions"]
        result.update(report=report)
        if signals:
            evidence={"source_urls":[x["url"] for x in signals],"observed_at":report["observed_at"],"topic":signals[0]["topic"],
                      "report_sha256":digest(report)}
            result.update(status="COMPLETE",evidence=evidence,evidence_sha256=digest(evidence))
        else:
            result.update(status="BLOCKED",reason="No qualifying fresh discussion found; official updates are not trend evidence")
    except Exception as exc:
        result["reason"]="Research failed: "+type(exc).__name__
    result["completed_at"]=clock().isoformat()
    table.put_item(Item={"pk":key,"data":json.dumps(result,ensure_ascii=False),"status":result["status"],"expires":expiry},
                   ConditionExpression="#s = :s",ExpressionAttributeNames={"#s":"status"},ExpressionAttributeValues={":s":"RUNNING"})
    return {"status":result["status"],"day":day,"discussions":len(result.get("report",{}).get("discussions",[])),
            "official_updates":len(result.get("report",{}).get("official_updates",[])),
            "buyer_candidates":len(result.get("report",{}).get("buyer_candidates",[]))}

def handler(event,context):
    import boto3
    if not isinstance(event,dict) or set(event)!={"action","day"} or event["action"]!="black_widow_research":
        return {"status":"REJECTED"}
    result=run(boto3.resource("dynamodb").Table(os.environ["WORKFLOW_TABLE"]),event["day"],datetime.now(IST))
    print(json.dumps(result))
    return result
