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
from html.parser import HTMLParser
from botocore.exceptions import ClientError

IST = timezone(timedelta(hours=5, minutes=30))
TTL = 45 * 86400
TOPICS = ("AWS", "Kubernetes", "Terraform", "DevOps", "FinOps", "SRE", "CI/CD", "observability", "cloud infrastructure", "AI infrastructure")
FEEDS = {
    "AWS announcements": "https://aws.amazon.com/about-aws/whats-new/recent/feed/",
    "Kubernetes blog": "https://kubernetes.io/feed.xml",
}
PUBLISHERS = {"Last Week in AWS": "https://www.lastweekinaws.com/blog/feed.xml"}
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

def public_feed(name,url,now):
    publisher=name in PUBLISHERS
    raw=get(url)
    if b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
        raise ValueError("unsafe XML")
    root=ET.fromstring(raw)
    if publisher and root.find("channel") is None:
        raise ValueError("expected RSS channel")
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
            if parts.scheme!="https" or parts.netloc.lower()!=host or not 5<=len(title)<=240:
                continue
            if publisher and (not parts.path.startswith("/blog/") or len(link)>1024 or parts.query or parts.fragment):
                continue
        except (TypeError,ValueError):
            continue
        if publisher:
            items.append({"title":title,"source":name,"url":link,"posted":posted.astimezone(timezone.utc).isoformat(),
                          "type":"publisher_commentary","topic":matching_topic(title) or "AWS"})
            continue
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

def research(now,search=hn,feed=public_feed,dev=dev_articles):
    jobs=[("discussion:"+t,lambda t=t:search(t,now)) for t in TOPICS]
    jobs += [("official:"+n,lambda n=n,u=u:feed(n,u,now)) for n,u in FEEDS.items()]
    jobs += [("publisher:"+n,lambda n=n,u=u:feed(n,u,now)) for n,u in PUBLISHERS.items()]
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
    discussions={};dev_discussions={};updates={};buyers={};coverage={};commentary={}
    for name,rows,ok in results:
        coverage[name]="OK" if ok else "UNAVAILABLE"
        for row in rows:
            if name.startswith("publisher:"):
                commentary[row["url"]]=row
                continue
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
            "publisher_commentary":sorted(commentary.values(),key=lambda x:x["posted"],reverse=True)[:5],
            "buyer_candidates":candidates,"coverage":coverage,
            "ranking":"HN points or DEV reactions + 2 × comments, ranked within platform and interleaved; not cross-platform popularity",
            "buyer_scope":"Public Ask HN titles only; no confirmed buyer, budget or available contract",
            "competitor_analysis":"NOT_CONNECTED","linkedin_instagram_youtube_trends":"NOT_CONNECTED"}

# Independent buyer search, never waits for editorial trend acceptance.
# Multiple problem/intent queries, not a fixed company or person watchlist.
INTENT_QUERIES=("DevOps consultant","AWS contractor","Kubernetes consultant","Terraform contractor",
                "FinOps consultant","cloud migration consultant","SRE contractor","DevOps freelancer",
                "cloud infrastructure agency","AWS subcontractor","Kubernetes freelance","infrastructure consulting")
BUYER_CLASSIFIER="strict-procurement-v2"
BUYER_SUFFIX="#v2"
# Intentionally prefer precision to recall. A generic "looking for" or a
# technology in a CV is not evidence of a request for an external provider.
REQUEST=re.compile(r"\b(?:(?:we|i|our team|our company) (?:needs?|requires?|wants? to hire|would like to hire|(?:are|am|is) (?:looking for|seeking|trying to find))|(?:we're|i'm) (?:looking for|seeking|trying to find)|can anyone recommend|can someone recommend|does anyone know of|request for proposal for)\s+",re.I)
SERVICE_OBJECT=re.compile(r"\b(?:consultants?|consultanc(?:y|ies)|consulting (?:firm|partner|services)|contractors?|freelancers?|subcontractors?|agenc(?:y|ies)|(?:service|implementation|delivery) partners?)\b",re.I)
JOB_THREAD=re.compile(r"\b(?:who wants to be hired|who is hiring|who's hiring|who is looking for work|seeking work|job seekers?|job postings?|hiring thread)\b",re.I)
SELLER=re.compile(r"\b(?:available for hire|available immediately|available to start|seeking work|looking for work|my services|hire me|looking for a job|seeking a job|i offer|we offer|our services|we provide|my (?:cv|resume|résumé|portfolio)|(?:cv|resume|résumé|portfolio)\s*:|(?:looking for|seeking|open to|interested in)\s*:?\s*(?:a |an )?(?:(?:remote|part.time|full.time|senior|staff|lead|junior|mid.level|contract|fractional|paid|b2b|hands.on|technical|backend|full.stack|ai|devops|sre|cloud|platform|java|linux|data|engineering|engineer|developer|product|software|infrastructure|or|and)\s+){0,12}(?:jobs?|roles?|work|internships?|employment|opportunities|positions?)|(?:looking for|seeking|open to)\s*:?\s*(?:a |an )?(?:\w+[ /,-]*){0,8}(?:team to join|somewhere i can|contract work)|(?:not seeking|not looking for)\s+(?:full.time|employment|work)|(?:years? of (?:professional )?experience|graduating \d{4}|willing to relocate|no sponsorship needed|available from|i can start|i take .* tasks|i recently (?:finished|completed)|my accomplishments|eor|employer.of.record))\b",re.I)
EMPLOYMENT=re.compile(r"\b(?:full.time|part.time|permanent (?:role|position|employee)|internships?|salar(?:y|ies|ied)|join (?:our|the) team|staff engineer|job openings?|job description|employment|candidates? (?:must|should)|apply (?:here|now|for the role))\b",re.I)

class Plain(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts=[]
    def handle_data(self,data):self.parts.append(data)

def plain(value):
    if not isinstance(value,str):return ""
    p=Plain();p.feed(value[:18000])
    return " ".join(" ".join(p.parts).split())

def redact(value):
    return re.sub(r"(?i)\b[\w.+-]+@[\w.-]+\.[a-z]{2,}\b|https?://\S+|\+?\d[\d ()-]{7,}\d","[redacted]",value)

def intent_search(query,now,kind):
    params=urlencode({"query":query,"tags":kind,"numericFilters":f"created_at_i>{int(now.timestamp())-7*86400}","hitsPerPage":30})
    return json.loads(get("https://hn.algolia.com/api/v1/search_by_date?"+params))["hits"]

def intent_candidate(hit,now,kind):
    if not isinstance(hit,dict):return None
    ident=str(hit.get("objectID",""));created=hit.get("created_at_i")
    if not re.fullmatch(r"[0-9]{1,12}",ident) or type(created) is not int or not 0<=now.timestamp()-created<=7*86400:return None
    title=plain(hit.get("title") or hit.get("story_title"))
    text=plain(hit.get("comment_text") if kind=="comment" else hit.get("story_text"))
    # Parent thread titles are negative context only; never use them to
    # manufacture buyer intent or a relevant technical requirement.
    if kind not in ("story","comment") or JOB_THREAD.search(title):return None
    body=text if kind=="comment" else title+". "+text
    if not body.strip() or SELLER.search(body) or EMPLOYMENT.search(body):return None
    # Require a first-party procurement request and a named service provider
    # within one short clause. Topic must belong to that same clause.
    for m in REQUEST.finditer(body):
        if re.search(r"\b(?:not|no longer|used to|previously|someone said)\b",body[max(0,m.start()-45):m.start()],re.I):continue
        segment=re.split(r"[.!?;\n]",body[m.end():m.end()+180],maxsplit=1)[0].strip()
        service=SERVICE_OBJECT.search(segment)
        if not service or service.start()>100:continue
        topic=matching_topic(segment) or ("cloud infrastructure" if re.search(r"\bcloud migration\b",segment,re.I) else None)
        if not topic:continue
        if re.search(r"\b(?:for hire|to join|role|position|employment|job|internship|not looking|no longer looking|already found|filled|closed|not hiring)\b",segment,re.I):continue
        # Obvious quotation/repetition or advice about somebody else's request
        # is not a prospect. Keep only an excerpt of the matched request.
        if re.search(r"(?:^|[ :])(?:quoted?|example|fictional|hypothetical|someone else)\b",body[max(0,m.start()-45):m.start()],re.I):continue
        excerpt=redact(m.group(0)+segment)[:350]
        break
    else:return None

    return {"reference":"hn-"+ident,"title":redact(title)[:180] or "Public request in HN discussion",
            "source":"Hacker News","url":"https://news.ycombinator.com/item?id="+ident,
            "posted":datetime.fromtimestamp(created,timezone.utc).isoformat(),"topic":topic,
            "request_excerpt":excerpt,"classifier":BUYER_CLASSIFIER,"type":"buyer_candidate","state":"REVIEW_REQUIRED",
            "qualification":"Public request signal only. Verify open status, buyer identity, commercial fit and preferred response channel before contacting."}

def fts_releases(now):
    # One bounded page; source publication window is not full-market coverage.
    base="https://www.find-tender.service.gov.uk/api/1.0/ocdsReleasePackages"
    fmt=lambda t:t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    data=json.loads(get(base+"?"+urlencode({"updatedFrom":fmt(now-timedelta(days=7)),"updatedTo":fmt(now),"limit":20})))
    if not isinstance(data.get("releases"),list) or len(data["releases"])>20:raise ValueError("unexpected tender package")
    return data["releases"],bool(data.get("links",{}).get("next"))

def tender_candidate(row,now):
    try:
        if not isinstance(row,dict) or row.get("tag")!=["tender"]:return None
        ident=row["id"]
        if not isinstance(ident,str) or not re.fullmatch(r"[0-9]{6}-[0-9]{4}",ident):return None
        tender=row["tender"]
        if tender.get("status")!="active":return None
        published=datetime.fromisoformat(row["date"].replace("Z","+00:00"))
        deadline=datetime.fromisoformat(tender["tenderPeriod"]["endDate"].replace("Z","+00:00"))
        if published.utcoffset() is None or deadline.utcoffset() is None or not timedelta(0)<=now-published<=timedelta(days=7) or deadline<=now:return None
        title=plain(tender.get("title"));desc=plain(tender.get("description"))
        topic=matching_topic(title+" "+desc)
        # Procurement context establishes buying intent, but scope still needs
        # review. No buyer emails, individual contact info, or inferred budget.
        if not topic or not re.search(r"\b(?:services?|consulting|implementation|migration|support|managed|engineering)\b",title+" "+desc,re.I):return None
        return {"reference":"fts-"+ident,"source":"UK Find a Tender","url":"https://www.find-tender.service.gov.uk/Notice/"+ident,
                "title":redact(title)[:180],"request_excerpt":redact(desc)[:350],"topic":topic,"posted":published.isoformat(),
                "deadline":deadline.isoformat(),"state":"TENDER_REVIEW_REQUIRED","qualification":"Check current notice and amendments, supplier eligibility, geography, procurement deadline and official submission method; no direct email outreach."}
    except (KeyError,TypeError,ValueError,AttributeError):return None

def buyer_priority(candidate):
    # Only score evidence present in the strict classifier's matched clause.
    # No identity, budget, authority or permission inferred from public text.
    excerpt=candidate["request_excerpt"]
    urgency=bool(re.search(r"\b(?:urgent(?:ly)?|asap|this week|immediately)\b",excerpt,re.I))
    commercial=bool(re.search(r"\b(?:paid|budget approved|funded)\b",excerpt,re.I))
    factors={"buying_intent":30,"service_fit":25,"urgency":15 if urgency else None,
             "commercial_potential":10 if commercial else None,"decision_maker":None,"company_verified":None}
    return {"score":sum(x or 0 for x in factors.values()),"factors":factors,
            "scope":"Public evidence only; unknown factors not awarded; owner qualification required"}

def discover_buyers(now,search=intent_search,procurement=None):
    jobs=[(q,k) for q in INTENT_QUERIES for k in ("story","comment")]
    def one(job):
        q,k=job
        try:
            rows=search(q,now,k)
            if not isinstance(rows,list):raise ValueError()
            return q,k,rows,"OK"
        except Exception:return q,k,[],"UNAVAILABLE"
    with ThreadPoolExecutor(max_workers=8) as pool:results=list(pool.map(one,jobs))
    coverage={};found={}
    for q,k,rows,state in results:
        coverage[k+":"+q]=state
        for hit in rows[:30]:
            entry=intent_candidate(hit,now,k)
            if entry:
                entry["priority"]=buyer_priority(entry)
                found[entry["reference"]]=entry
    ranked=sorted(found.values(),key=lambda x:(x["priority"]["score"],x["posted"],x["reference"]),reverse=True)[:20]
    notices=[];tender_coverage="NOT_CONNECTED"
    if procurement is not None:
        try:
            releases,partial=procurement(now)
            entries=[e for row in releases[:20] if (e:=tender_candidate(row,now))]
            notices=list({x["reference"]:x for x in entries}.values())[:10]
            tender_coverage="PARTIAL" if partial else "OBSERVED"
        except Exception:tender_coverage="UNAVAILABLE"
    return {"observed_at":now.isoformat(),"window_days":7,"coverage":coverage,"candidates":ranked,
            "procurement_candidates":notices,"procurement_coverage":tender_coverage,
            "classifier":BUYER_CLASSIFIER,
            "scope":"HN public procurement requests only; excludes job and seller signals, requires explicit buyer request plus relevant service provider. Not verified available contracts or qualified leads.",
            "queries":len(jobs),"qualified_leads":None,"emails_sent":0}

def buyer_run(table,day,now,collector=discover_buyers,clock=lambda:datetime.now(IST)):
    if day!=now.astimezone(IST).date().isoformat():return {"status":"REJECTED"}
    key="nickfury#buyers#"+day+BUYER_SUFFIX
    expires=int(now.timestamp())+TTL
    try:
        table.put_item(Item={"pk":key,"status":"RUNNING","data":json.dumps({"status":"RUNNING","day":day}),"expires":expires},ConditionExpression="attribute_not_exists(pk)")
    except ClientError as exc:
        if exc.response["Error"]["Code"]=="ConditionalCheckFailedException":return {"status":"ALREADY_CLAIMED"}
        raise
    result={"status":"BLOCKED","day":day,"producer":"Black Widow"}
    try:
        report=collector(now)
        result.update(report=report,report_sha256=digest(report))
        if any(x=="OK" for x in report["coverage"].values()) or report.get("procurement_coverage") in ("OBSERVED","PARTIAL"):result["status"]="OBSERVED"
        else:result["reason"]="All buyer sources unavailable"
    except Exception as exc:result["reason"]=type(exc).__name__
    result["completed_at"]=clock().isoformat()
    table.put_item(Item={"pk":key,"status":result["status"],"data":json.dumps(result,ensure_ascii=False),"expires":expires},
        ConditionExpression="#s = :s",ExpressionAttributeNames={"#s":"status"},ExpressionAttributeValues={":s":"RUNNING"})
    report=result.get("report",{})
    return {"status":result["status"],"day":day,"candidates":len(report.get("candidates",[])),"coverage":report.get("coverage",{})}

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
            "publisher_commentary":len(result.get("report",{}).get("publisher_commentary",[])),
            "buyer_candidates":len(result.get("report",{}).get("buyer_candidates",[]))}

def handler(event,context):
    import boto3
    if not isinstance(event,dict) or set(event)!={"action","day"} or event["action"] not in ("black_widow_research","black_widow_buyers"):
        return {"status":"REJECTED"}
    table=boto3.resource("dynamodb").Table(os.environ["WORKFLOW_TABLE"])
    at=datetime.now(IST)
    result=buyer_run(table,event["day"],at,collector=lambda n:discover_buyers(n,procurement=fts_releases)) if event["action"]=="black_widow_buyers" else run(table,event["day"],at)
    print(json.dumps(result))
    return result
