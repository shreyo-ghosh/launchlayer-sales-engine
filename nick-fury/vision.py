"""Vision: bounded read-only commercial attribution; never invent missing metrics."""
import hashlib
import json
import os
import re
import urllib.request
from urllib.parse import urlencode
from datetime import datetime,timedelta,timezone
from decimal import Decimal,InvalidOperation
from concurrent.futures import ThreadPoolExecutor
from botocore.exceptions import ClientError

IST=timezone(timedelta(hours=5,minutes=30))
TTL=45*86400
CHANNELS=("LinkedIn","Instagram","YouTube")
WINDOWS=(24,72,168)
CRM_ID_HASH="fd2dfa0313a6823926322bf3da8ec00bfbaad7972ca47e14de9235b7064f0bc9"
CAL="https://calendly.com/launchlayer-techh"
BASES={"crm":"https://api.hubapi.com/","calendar":"https://api.calendly.com/"}
# Cloudflare in front of api.calendly.com answers urllib's default agent with 403 (error 1010).
USER_AGENT="LaunchLayer-FRIDAY/1.0 (+https://shreyo-ghosh.github.io/launchlayer-sales-engine/)"

def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()

def date(value):
    if not isinstance(value,str):
        raise ValueError("timestamp missing")
    at=datetime.fromisoformat(value.replace("Z","+00:00"))
    if at.utcoffset() is None:
        raise ValueError("timestamp lacks offset")
    return at

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None

def request(service,path,token,body=None,timeout=5):
    if service=="crm":
        if path not in ("account-info/v3/details","crm/v3/objects/deals/search") or (body is not None)!=(path.endswith("/search")):
            raise ValueError("read-only CRM request required")
    elif service=="calendar":
        if body is not None or not (path=="users/me" or path.startswith("scheduled_events?") or re.fullmatch(r"scheduled_events/[A-Za-z0-9-]+/invitees\?status=active&count=100",path)):
            raise ValueError("read-only calendar request required")
    else:
        raise ValueError("unknown source")
    req=urllib.request.Request(BASES[service]+path,headers={"Authorization":"Bearer "+token,"Accept":"application/json","Content-Type":"application/json","User-Agent":USER_AGENT},
                               data=json.dumps(body).encode() if body is not None else None)
    with urllib.request.build_opener(NoRedirect()).open(req,timeout=timeout) as response:
        raw=response.read(1_000_001)
    if len(raw)>1_000_000:
        raise ValueError("response too large")
    return json.loads(raw)

def credential(ssm,name):
    p=ssm.get_parameter(Name=name,WithDecryption=True)["Parameter"]
    if p["Type"]!="SecureString" or not p["Value"].strip():
        raise ValueError("credential unavailable")
    return p["Value"].strip()

def campaigns(legacy,now):
    """Prior ledger is a historical observation, not proof of current provider delivery."""
    row=legacy.get_item(Key={"pk":"friday#manager"},ConsistentRead=True).get("Item",{})
    raw=json.loads(row["data"])
    posts=raw["posts"]
    if not isinstance(posts,list) or len(posts)>1000:
        raise ValueError("unavailable bounded publication ledger")
    groups={}
    for p in posts:
        tag=p.get("campaign")
        if isinstance(tag,str) and re.fullmatch(r"[a-z0-9-]{1,80}",tag):
            groups.setdefault(tag,[]).append(p)
    tracked=[]
    for tag,items in groups.items():
        if len(items)!=1:
            continue
        p=items[0]
        try:
            at=date(p["at"])
            if p["state"]!="published" or p["channel"] not in CHANNELS or not p.get("posted_id") or not timedelta(0)<=now-at<=timedelta(days=30):
                continue
            tracked.append({"campaign":tag,"channel":p["channel"],"published_at":at.isoformat(),
                            "provider_post_id":str(p["posted_id"])[:100],"provenance":"legacy ledger reported published"})
        except (KeyError,TypeError,ValueError):
            continue
    if len(tracked)>50:
        raise ValueError("too many campaign observations for bounded report")
    return sorted(tracked,key=lambda x:x["published_at"],reverse=True)

OFFER_TAGS={"r5-partner-pilot":"agency_partnership","r5-cost-assessment":"cloud_cost_assessment"}
# One Calendly page (count=100); a further page means an incomplete window.
MAX_CALENDAR_EVENTS=100
INVITEE_WORKERS=4
# 10X pack links (friday-next r5_build_10x_pack) land on the offer pages, which forward UTMs to Calendly.
OFFER_SOCIAL_SOURCES=("youtube","instagram","linkedin")
OFFER_SOCIAL_MEDIUMS=("social","organic_social","carousel","long_form","shorts","reels","stories")

def classify_offer(tags,created_at,now):
    if not isinstance(tags,dict) or tags.get("utm_campaign")!="r5_offer":return None
    source,medium=tags.get("utm_source"),tags.get("utm_medium")
    if not ((source,medium)==("website","website") or (source in OFFER_SOCIAL_SOURCES and medium in OFFER_SOCIAL_MEDIUMS)):return None
    tag=tags.get("utm_content")
    if tag not in OFFER_TAGS or date(created_at)>now:return None
    return OFFER_TAGS[tag]

def calendar(ssm,now,tracked,read=request):
    token=credential(ssm,"/launchlayer/calendly/read-token")
    def get(path):return read("calendar",path,token)
    user=get("users/me")["resource"]
    if user["scheduling_url"].rstrip("/")!=CAL or not re.fullmatch(r"https://api.calendly.com/users/[A-Za-z0-9-]+",user["uri"]):
        raise ValueError("unexpected calendar")
    start=(now-timedelta(days=30)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    events=get("scheduled_events?"+urlencode({"user":user["uri"],"min_start_time":start,"status":"active","count":100}))
    rows=events["collection"]
    if events["pagination"].get("next_page") or len(rows)>MAX_CALENDAR_EVENTS:
        raise ValueError("calendar window exceeds bound")
    known={p["campaign"]:p for p in tracked};matches=[];offer_matches=[];seen=set()
    for event in rows:
        if not re.fullmatch(r"https://api.calendly.com/scheduled_events/[A-Za-z0-9-]+",event["uri"]):
            raise ValueError("invalid event")
    def invitees(event):
        return get("scheduled_events/"+event["uri"].split("/")[-1]+"/invitees?status=active&count=100")
    with ThreadPoolExecutor(max_workers=INVITEE_WORKERS) as pool:
        windows=list(pool.map(invitees,rows))
    for guests in windows:
        if guests["pagination"].get("next_page"):
            raise ValueError("incomplete invitee window")
        for guest in guests["collection"]:
            ref=guest.get("uri")
            if not isinstance(ref,str) or not ref or ref in seen:
                continue
            tags=guest.get("tracking") or {}
            offer=classify_offer(tags,guest["created_at"],now)
            if offer:
                seen.add(ref);offer_matches.append({"offer":offer,"campaign":tags.get("utm_content"),"source":tags["utm_source"],"at":date(guest["created_at"]).isoformat()})
                continue
            tag=tags.get("utm_content")
            if not isinstance(tag,str) or tag not in known:
                continue
            post=known[tag]
            if tags.get("utm_source")!=post["channel"].lower() or tags.get("utm_campaign")!="delivery_review" or tags.get("utm_medium")!="organic_social":
                continue
            at=date(guest["created_at"])
            if not date(post["published_at"])<=at<=now:
                continue
            seen.add(ref);matches.append({"campaign":tag,"at":at.isoformat()})
    offer_breakdown={}
    for m in offer_matches:
        offer_breakdown[m["offer"]]=offer_breakdown.get(m["offer"],0)+1
    return {"state":"OBSERVED","active_events":len(rows),"matched_bookings":len(matches),"matches":matches,
            "offer_bookings":len(offer_matches),"offer_booking_breakdown":offer_breakdown,"offer_matches":offer_matches,
            "scope":"Active events starting since 30 days ago, including future events; active invitees only"}

def crm(ssm,now,tracked,read=request):
    token=credential(ssm,"/launchlayer/hubspot/deals-read")
    info=read("crm","account-info/v3/details",token)
    if hashlib.sha256(str(info["portalId"]).encode()).hexdigest()!=CRM_ID_HASH:
        raise ValueError("unexpected CRM account")
    start=now-timedelta(days=30)
    query={"filterGroups":[{"filters":[{"propertyName":"hs_is_closed_won","operator":"EQ","value":"true"},
        {"propertyName":"closedate","operator":"GTE","value":str(int(start.timestamp()*1000))},
        {"propertyName":"closedate","operator":"LTE","value":str(int(now.timestamp()*1000))}]}],
        "properties":["description","amount","deal_currency_code","closedate"],"limit":100}
    result=read("crm","crm/v3/objects/deals/search",token,query)
    rows=result["results"]
    if result["total"]!=len(rows) or result.get("paging",{}).get("next"):
        raise ValueError("incomplete CRM window")
    known={p["campaign"]:p for p in tracked};matches=[];seen=set();totals={};missing=0
    for row in rows:
        ref=row["id"]
        if ref in seen:
            raise ValueError("duplicate deal")
        seen.add(ref);p=row["properties"]
        tags=set(re.findall(r"\[FRIDAY:([a-z0-9-]{1,80})\]",p.get("description") or ""))
        if len(tags)!=1:
            continue
        tag=next(iter(tags))
        if tag not in known:
            continue
        at=date(p["closedate"])
        if not date(known[tag]["published_at"])<=at<=now:
            continue
        matches.append({"campaign":tag,"at":at.isoformat()})
        try:
            cur=p.get("deal_currency_code") or "";amount=Decimal(p["amount"])
            if not re.fullmatch(r"[A-Z]{3}",cur) or not amount.is_finite() or not 0<=amount<=Decimal("100000000000000"):
                raise ValueError("invalid amount")
            totals[cur]=totals.get(cur,Decimal(0))+amount
        except (InvalidOperation,KeyError,TypeError,ValueError):
            missing+=1
    return {"state":"OBSERVED","closed_won_deals":len(rows),"matched_wins":len(matches),"matches":matches,
            "attributed_deal_value":{k:format(v,"f") for k,v in sorted(totals.items())},
            "matched_deals_missing_value":missing,"scope":"Closed-won CRM deals with close date in last 30 days; exact single campaign tag; not cash receipts"}

def native_crm(table,owner,now,tracked):
    """Read exact owner-scoped native CRM only; no external CRM or cash inference."""
    if not isinstance(owner,str) or not re.fullmatch(r"user#[A-Za-z0-9_-]{1,128}",owner):raise ValueError("native owner not configured")
    row=table.get_item(Key={"pk":owner+"#crm-v1"},ConsistentRead=True).get("Item")
    if not row:return {"state":"NOT_MIGRATED"}
    data=json.loads(row["data"])
    if data.get("schema")!=1 or not isinstance(data.get("deals"),dict) or len(data["deals"])>100:raise ValueError("invalid native CRM")
    known={p["campaign"]:p for p in tracked};matches=[];totals={};missing=0;wins=0
    for d in data["deals"].values():
        if d.get("stage")!="WON":continue
        at=date(d["closed_at"])
        if not now-timedelta(days=30)<=at<=now:continue
        wins+=1;tag=d.get("campaign")
        if tag not in known or not date(known[tag]["published_at"])<=at<=now:continue
        matches.append({"campaign":tag,"at":at.isoformat()})
        try:
            cur=d["currency"];amt=Decimal(d["amount"])
            if not re.fullmatch("[A-Z]{3}",cur) or not amt.is_finite() or not 0<=amt<=Decimal("100000000000000"):raise ValueError("invalid amount")
            totals[cur]=totals.get(cur,Decimal(0))+amt
        except (TypeError,KeyError,InvalidOperation,ValueError):missing+=1
    return {"state":"OBSERVED","closed_won_deals":wins,"matched_wins":len(matches),"matches":matches,
            "attributed_deal_value":{k:format(v,"f") for k,v in sorted(totals.items())},"matched_deals_missing_value":missing,
            "scope":"Native owner-recorded closed-won deals in last 30 days; exact campaign tags; not cash receipts"}

def report_for(plan,tracked,ledger_state,now,collectors):
    def one(item):
        name,fn=item
        try:return name,fn(now,tracked)
        except Exception as exc:return name,{"state":"UNAVAILABLE","reason":type(exc).__name__}
    with ThreadPoolExecutor(max_workers=2) as pool:
        sources=dict(pool.map(one,collectors.items()))
    cal=sources.get("Calendly",{});crm_result=sources.get("NativeCRM",sources.get("HubSpot",{}))
    # Exact tagged, matured observations only. A missing source is null.
    metrics=[]
    for p in tracked:
        at=date(p["published_at"])
        for h in WINDOWS:
            end=at+timedelta(hours=h)
            if now<end:
                continue
            def count(source):
                if source.get("state")!="OBSERVED":return None
                return sum(x["campaign"]==p["campaign"] and at<=date(x["at"])<end for x in source["matches"])
            bookings=count(cal);wins=count(crm_result)
            if bookings is None and wins is None:
                continue
            metrics.append({"reference":p["campaign"],"channel":p["channel"],"window_hours":h,
                            "qualified":None,"bookings":bookings,"proposals":None,"wins":wins})
    # Most recent campaigns first; bounded history contract for Doctor Strange.
    metrics=metrics[:6]
    coverage={name:{k:v for k,v in data.items() if k not in ("matches","offer_matches")} for name,data in sources.items()}
    if ledger_state!="OBSERVED":
        for name in ("Calendly","HubSpot","NativeCRM"):
            for field in ("matched_bookings","matched_wins","attributed_deal_value","matched_deals_missing_value"):
                if field in coverage.get(name,{}):coverage[name][field]=None
    tasks={t["stage"]:t for t in plan.get("tasks",[])}
    cap=tasks.get("engagement",{});engagement=None
    if cap.get("status")=="COMPLETE":
        r=cap.get("result",{});rep=r.get("report",{});e=r.get("evidence",{})
        if r.get("producer")=="Captain America" and digest(e)==r.get("evidence_sha256") and digest(rep)==e.get("review_reference"):
            engagement={"observed_at":rep.get("observed_at"),"buyer_candidates":rep.get("buyer_candidates"),
                        "qualified_leads":None,"review_queue":len(rep.get("candidates",[])),
                        "coverage":rep.get("coverage",{})}
    buyer=plan.get("buyer_summary")
    buyer_summary=None
    if isinstance(buyer,dict) and buyer.get("qualified_leads") is None and (buyer.get("public_requests") is None or type(buyer.get("public_requests")) is int and 0<=buyer["public_requests"]<=20):
        tenders=buyer.get("public_tenders")
        if tenders is None or type(tenders) is int and 0<=tenders<=10:
            buyer_summary={"observed_at":buyer.get("observed_at"),"public_requests":buyer["public_requests"],"public_tenders":tenders,"source_coverage":buyer.get("source_coverage"),"qualified_leads":None,"conversion_attribution":"NOT_ESTABLISHED"}
    return {"observed_at":now.isoformat(),"ledger_state":ledger_state,"campaigns":tracked,
            "buyer_discovery":buyer_summary,
            "coverage":coverage,"engagement":engagement,"metrics":metrics,
            "workflow":{"complete":sum(t["status"]=="COMPLETE" for t in tasks.values()),"total":len(tasks)},
            "limitations":["Campaign delivery is inherited historical ledger evidence, not newly verified provider delivery.",
                "Active bookings exclude cancellations; booking windows are current snapshots, not immutable historical counts.",
                "Closed-won value is not cash received; currencies are not combined.",
                "Only exact tagged campaigns are attributed; untagged or ambiguous conversions are unknown.",
                "Views, likes, proposals, qualified leads and AWS spend are not measured here. No causal or cross-format performance inference.",
                "Discovered public requests and tenders are pipeline signals only; no verified linkage to bookings or revenue."]}

def native_campaigns(table,now):
    # Existing delivery-key read permissions; bounded 30-day lookup.
    dates=[(now.astimezone(IST).date()-timedelta(days=n)).isoformat() for n in range(31)]
    def read(day):
        row=table.get_item(Key={"pk":"nickfury#delivery#"+day+"#linkedin"},ConsistentRead=True).get("Item",{})
        d=json.loads(row.get("data","{}"))
        if not d:return None
        tag="ll-li-"+day
        if d.get("day")!=day or d.get("channel")!="LinkedIn" or d.get("target")!="linkedin-143744064" or d.get("status")!="PUBLISHED" or d.get("campaign")!=tag or not re.fullmatch(r"urn:li:(?:share|ugcPost):[0-9]+",d.get("provider_post_id","")):return None
        at=date(d["published_observed_at"])
        if not timedelta(0)<=now-at<=timedelta(days=30):return None
        return {"campaign":tag,"channel":"LinkedIn","published_at":at.isoformat(),"provider_post_id":d["provider_post_id"],"provenance":"Hawkeye provider-confirmed; observation time, not exact publication time"}
    def guarded(day):
        try:return read(day),True
        except Exception:return None,False
    with ThreadPoolExecutor(max_workers=6) as pool:results=list(pool.map(guarded,dates))
    return [p for p,ok in results if p],all(ok for p,ok in results)

def build_report(table,legacy,plan,day,now,collectors):
    try:tracked=campaigns(legacy,now);state="OBSERVED"
    except Exception:tracked=[];state="UNAVAILABLE"
    native,complete=native_campaigns(table,now)
    groups={}
    for post in tracked+native:groups.setdefault(post["campaign"],[]).append(post)
    tracked=sorted((posts[0] for posts in groups.values() if len(posts)==1),key=lambda p:p["published_at"],reverse=True)[:50]
    if not complete or (state!="OBSERVED" and native):state="PARTIAL"
    report=report_for(plan,tracked,state,now,collectors)
    report["native_campaign_coverage"]="OBSERVED" if complete else "PARTIAL"
    try:
        item=table.get_item(Key={"pk":"nickfury#delivery#"+day+"#linkedin"},ConsistentRead=True).get("Item",{})
        delivery=json.loads(item.get("data","{}"))
        if delivery.get("day")==day and delivery.get("channel")=="LinkedIn" and delivery.get("target")=="linkedin-143744064" and delivery.get("status")=="PUBLISHED" and re.fullmatch(r"urn:li:(?:share|ugcPost):[0-9]+",delivery.get("provider_post_id","")):
            report["hawkeye_delivery"]={"state":"REPORTED_PUBLISHED","channel":"LinkedIn","provider_post_id":delivery["provider_post_id"],"attribution":"TAGGED" if any(p["campaign"]==delivery.get("campaign") for p in native) else "NOT_TAGGED"}
        else:
            report["hawkeye_delivery"]={"state":delivery.get("status","NOT_OBSERVED"),"attribution":"NOT_ESTABLISHED"}
    except Exception:
        report["hawkeye_delivery"]={"state":"UNAVAILABLE","attribution":"NOT_ESTABLISHED"}
    return report

def run(table,legacy,day,now,collectors,clock=lambda:datetime.now(IST)):
    if day!=now.astimezone(IST).date().isoformat():
        return {"status":"REJECTED"}
    plan=json.loads(table.get_item(Key={"pk":"nickfury#plan#"+day},ConsistentRead=True).get("Item",{}).get("data","{}"))
    task=next((t for t in plan.get("tasks",[]) if t["stage"]=="attribution"),{})
    if task.get("owner")!="Vision" or task.get("status")!="ASSIGNED" or task.get("assignment_id")!=day+":attribution":
        return {"status":"NO_ASSIGNMENT"}
    key="nickfury#result#"+day+"#attribution"
    base={"assignment_id":task["assignment_id"],"stage":"attribution","producer":"Vision"}
    expiry=int(now.timestamp())+TTL
    try:
        table.put_item(Item={"pk":key,"status":"RUNNING","data":json.dumps(dict(base,status="RUNNING")),"expires":expiry},ConditionExpression="attribute_not_exists(pk)")
    except ClientError as exc:
        if exc.response["Error"]["Code"]=="ConditionalCheckFailedException":return {"status":"ALREADY_CLAIMED"}
        raise
    result=dict(base,status="BLOCKED")
    try:
        report=build_report(table,legacy,plan,day,now,collectors)
        result["report"]=report
        if any(x.get("state")=="OBSERVED" for x in report["coverage"].values()):
            e={"observed_at":report["observed_at"],"report_reference":digest(report),"metrics":report["metrics"]}
            result.update(status="COMPLETE",evidence=e,evidence_sha256=digest(e))
        else:result["reason"]="No live commercial source verified"
    except Exception as exc:result["reason"]="Report blocked: "+type(exc).__name__
    result["completed_at"]=clock().isoformat()
    table.put_item(Item={"pk":key,"status":result["status"],"data":json.dumps(result,ensure_ascii=False),"expires":expiry},
        ConditionExpression="#s = :s",ExpressionAttributeNames={"#s":"status"},ExpressionAttributeValues={":s":"RUNNING"})
    report=result.get("report",{})
    return {"status":result["status"],"day":day,"coverage":report.get("coverage",{}),"campaigns":len(report.get("campaigns",[])),
            "matured_observations":len(report.get("metrics",[])),"ledger_state":report.get("ledger_state"),"reason":result.get("reason")}

def connection_probe(ssm,now,read=request):
    """Bounded metadata/read access check; never persists or returns records."""
    def crm_check():
        token=credential(ssm,"/launchlayer/hubspot/deals-read")
        info=read("crm","account-info/v3/details",token,timeout=2)
        if hashlib.sha256(str(info["portalId"]).encode()).hexdigest()!=CRM_ID_HASH:
            return {"state":"IDENTITY_MISMATCH"}
        data=read("crm","crm/v3/objects/deals/search",token,{"limit":1,"properties":["hs_object_id"]},timeout=2)
        if type(data.get("total")) is not int or data["total"]<0 or not isinstance(data.get("results"),list):
            raise ValueError("invalid deal search")
        return {"state":"VERIFIED","deal_search_access":True,"deal_count":data["total"]}
    def calendar_check():
        token=credential(ssm,"/launchlayer/calendly/read-token")
        user=read("calendar","users/me",token,timeout=2)["resource"]
        if user.get("scheduling_url","").rstrip("/")!=CAL or not re.fullmatch(r"https://api.calendly.com/users/[A-Za-z0-9-]+",user.get("uri","")):
            return {"state":"IDENTITY_MISMATCH"}
        start=(now-timedelta(days=30)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        data=read("calendar","scheduled_events?"+urlencode({"user":user["uri"],"min_start_time":start,"status":"active","count":1}),token,timeout=2)
        if not isinstance(data.get("collection"),list) or not isinstance(data.get("pagination"),dict):
            raise ValueError("invalid calendar response")
        return {"state":"VERIFIED","event_list_access":True,"active_events_present":bool(data["collection"])}
    def guarded(item):
        name,check=item
        try:return name,check()
        except Exception as exc:
            code=getattr(exc,"code",None)
            return name,{"state":"UNAVAILABLE","reason":type(exc).__name__,"http_status":code if type(code) is int and 400<=code<=599 else None}
    with ThreadPoolExecutor(max_workers=2) as pool:
        checks=dict(pool.map(guarded,[("HubSpot",crm_check),("Calendly",calendar_check)]))
    return {"status":"PROBE","observed_at":now.isoformat(),"checks":checks,"scope":"Read-only identity and minimal query checks; no subscription, attribution or write validation."}

def handler(event,context):
    import boto3
    if not isinstance(event,dict) or set(event)!={"action","day"} or event["action"] not in ("vision_attribution","vision_preview","vision_connection_probe"):
        return {"status":"REJECTED"}
    if event["action"]=="vision_connection_probe":
        from botocore.config import Config
        now=datetime.now(IST)
        if event["day"]!=now.date().isoformat():return {"status":"REJECTED"}
        return connection_probe(boto3.client("ssm",config=Config(connect_timeout=2,read_timeout=2,retries={"total_max_attempts":1})),now)
    db=boto3.resource("dynamodb");ssm=boto3.client("ssm")
    table=db.Table(os.environ["WORKFLOW_TABLE"]);legacy=db.Table(os.environ["LEGACY_TABLE"]);now=datetime.now(IST)
    collectors={"Calendly":lambda now,posts:calendar(ssm,now,posts)}
    if os.environ.get("NATIVE_CRM_MODE")=="true":
        collectors["NativeCRM"]=lambda now,posts:native_crm(table,os.environ.get("NATIVE_CRM_OWNER"),now,posts)
    else:
        collectors["HubSpot"]=lambda now,posts:crm(ssm,now,posts)
    if event["day"]!=now.date().isoformat():
        return {"status":"REJECTED"}
    if event["action"]=="vision_preview":
        # Read-only smoke test; never marks an assignment complete.
        plan=json.loads(table.get_item(Key={"pk":"nickfury#plan#"+event["day"]},ConsistentRead=True).get("Item",{}).get("data","{}"))
        report=build_report(table,legacy,plan,event["day"],now,collectors)
        return {"status":"PREVIEW","coverage":report["coverage"],"campaigns":len(report["campaigns"]),"matured_observations":len(report["metrics"]),"ledger_state":report["ledger_state"]}
    result=run(table,legacy,event["day"],now,collectors)
    # Never log provider payloads, identities, amounts or credentials.
    print(json.dumps({"status":result["status"],"day":result.get("day"),"matured_observations":result.get("matured_observations")}))
    return result
