"""Nick Fury: deterministic editorial workflow manager. No model or external writes."""
import hashlib
import json
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Mapping
from botocore.exceptions import ClientError

IST_ZONE_NAME = "Asia/Kolkata"
try:
    from zoneinfo import ZoneInfo as _ZoneInfo
    IST = _ZoneInfo(IST_ZONE_NAME)
except Exception:
    IST = timezone(timedelta(hours=5, minutes=30))
TTL = 45 * 86400
CONTENT_TYPES = {"YouTube": ("long_form", "short"), "Instagram": ("reel",)}
MAX_VIDEO_BYTES = {"long_form": 512_000_000, "short": 100_000_000, "reel": 100_000_000}
SLUG_RE = re.compile(r"[A-Za-z0-9._-]{1,80}")
# Stage, owner, earliest start, deadline, prerequisite stages.
STAGES = (
    ("research", "Black Widow", "07:15", "08:00", ()),
    ("strategy", "Doctor Strange", "08:00", "08:30", ("research",)),
    ("content", "Spider-Man", "08:30", "09:30", ("strategy",)),
    ("quality", "Iron Man", "09:30", "10:00", ("content",)),
    ("approval", "Business owner", "10:00", "12:00", ("quality",)),
    ("publication", "Hawkeye", "10:00", "13:00", ("approval",)),
    ("engagement", "Captain America", "13:00", "17:00", ()),
    ("attribution", "Vision", "17:00", "20:00", ()),
)
EVIDENCE = {
    "research": ("source_urls", "observed_at", "topic"),
    "strategy": ("audience", "offer", "campaign_objective"),
    "content": ("draft_fingerprint", "channels", "provider"),
    "quality": ("draft_fingerprint", "review_outcome", "source_urls"),
    "approval": ("draft_fingerprint", "decision"),
    "publication": ("draft_fingerprint", "provider_post_ids"),
    "engagement": ("observed_at", "review_reference"),
    "attribution": ("observed_at", "report_reference"),
}
HEX = set("0123456789abcdef")

def valid_hash(value):
    return isinstance(value,str) and len(value)==64 and set(value)<=HEX

def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()

def stamp(now):
    return now.astimezone(IST).isoformat()

def key_for(day):
    return "nickfury#plan#"+day

def load_snapshot(table):
    # Historical observation only; don't assume absent metrics are zero.
    try:
        row=table.get_item(Key={"pk":"friday#manager"},ConsistentRead=True).get("Item",{})
        data=json.loads(row["data"])
        return {"status":"OBSERVED_LEDGER", **{k: data[k][:500] if isinstance(data.get(k),str) else None
            for k in ("sales","budget","calendar","status") if k!="status"}}
    except Exception:
        return {"status":"UNAVAILABLE","sales":None,"budget":None,"calendar":None}

def make_plan(now,snapshot):
    day=now.astimezone(IST).date().isoformat()
    return {"day":day,"created":stamp(now),"objective":"Generate evidence-backed demand for LaunchLayer Cloud, DevOps, SRE and FinOps services",
            "baseline":snapshot,"tasks":[{"stage":s,"owner":owner,"start":start,"deadline":deadline,
                "depends_on":list(deps),"assignment_id":f"{day}:{s}","status":"WAITING","overdue":False}
                for s,owner,start,deadline,deps in STAGES],
            "updated":stamp(now),"escalations":[]}

def read_result(table,day,stage):
    row=table.get_item(Key={"pk":f"nickfury#result#{day}#{stage}"},ConsistentRead=True).get("Item",{})
    if not row.get("data"):
        return None
    try:
        return json.loads(row["data"])
    except (ValueError,TypeError):
        return {"status":"INVALID"}

def quality_source_retryable(value,day):
    if not isinstance(value,dict) or value.get("assignment_id")!=day+":quality" or value.get("stage")!="quality" or value.get("producer")!="Iron Man" or value.get("status")!="BLOCKED":
        return False
    coverage=value.get("coverage")
    return (isinstance(coverage,dict) and bool(coverage) and all(x=="UNAVAILABLE" for x in coverage.values())
            and (value.get("failure_stage")=="source_retrieval" or value.get("reason")=="Review blocked: ValueError")
            and not any(k in value for k in ("recovery","review","evidence","evidence_sha256","editorial_revision")))

def quality_source_recovery_payload(table,day):
    plan=json.loads(table.get_item(Key={"pk":key_for(day)},ConsistentRead=True).get("Item",{}).get("data","{}"))
    tasks={t["stage"]:t for t in plan.get("tasks",[])}
    if plan.get("editorial_revision") or plan.get("channel_approvals"):return None
    if tasks.get("content",{}).get("status")!="COMPLETE" or tasks.get("quality",{}).get("status")!="BLOCKED":return None
    if any(tasks.get(stage,{}).get("status")=="COMPLETE" or read_result(table,day,stage) is not None for stage in ("approval","publication")):return None
    row=table.get_item(Key={"pk":f"nickfury#result#{day}#quality"},ConsistentRead=True).get("Item",{})
    raw=row.get("data")
    if row.get("status")!="BLOCKED" or not isinstance(raw,str) or len(raw)>12000 or not quality_source_retryable(json.loads(raw),day):return None
    return {"action":"iron_man_source_recover","day":day,"prior_failure":raw}

def evidence_valid(task,result,done,now):
    if not isinstance(result,dict) or result.get("assignment_id")!=task["assignment_id"] or result.get("stage")!=task["stage"]:
        return False
    if result.get("status")!="COMPLETE" or result.get("producer")!=task["owner"]:
        return False
    e=result.get("evidence")
    if not isinstance(e,dict) or not all(e.get(k) for k in EVIDENCE[task["stage"]]):
        return False
    if result.get("evidence_sha256")!=digest(e):
        return False
    try:
        at=datetime.fromisoformat(result["completed_at"])
        assigned=datetime.fromisoformat(task["assigned_at"])
        if at.utcoffset() is None or not assigned<=at<=now:
            return False
    except (KeyError,ValueError,TypeError):
        return False
    stage=task["stage"]
    if stage in ("research","quality"):
        urls=e["source_urls"]
        if not isinstance(urls,list) or not urls or not all(isinstance(u,str) and u.startswith("https://") for u in urls):
            return False
    if stage in ("research","engagement","attribution"):
        try:
            observed=datetime.fromisoformat(e["observed_at"])
            if observed.utcoffset() is None or not assigned<=observed<=at:
                return False
        except (TypeError,ValueError):
            return False
    if stage=="attribution":
        report=result.get("report")
        if not isinstance(report,dict) or digest(report)!=e["report_reference"] or report.get("observed_at")!=e["observed_at"] or report.get("metrics")!=e.get("metrics"):
            return False
        coverage=report.get("coverage",{})
        if not isinstance(coverage,dict) or not any(isinstance(x,dict) and x.get("state")=="OBSERVED" for name,x in coverage.items() if name in ("Calendly","HubSpot","NativeCRM")):
            return False
        metrics=e.get("metrics")
        if not isinstance(metrics,list) or len(metrics)>6:
            return False
        for metric in metrics:
            if not isinstance(metric,dict) or metric.get("channel") not in ("LinkedIn","Instagram","YouTube") or metric.get("window_hours") not in (24,72,168) or not isinstance(metric.get("reference"),str):
                return False
            if not all(metric.get(k) is None or type(metric[k]) is int and 0<=metric[k]<=1000000 for k in ("qualified","bookings","proposals","wins")) or metric.get("qualified") is not None or metric.get("proposals") is not None:
                return False
            if metric.get("bookings") is not None and coverage.get("Calendly",{}).get("state")!="OBSERVED" or metric.get("wins") is not None and coverage.get("NativeCRM",coverage.get("HubSpot",{})).get("state")!="OBSERVED":
                return False
    if stage=="engagement":
        report=result.get("report")
        if not isinstance(report,dict) or digest(report)!=e["review_reference"] or report.get("observed_at")!=e["observed_at"] or report.get("replies_sent")!=0 or report.get("qualified_leads") is not None:
            return False
        coverage=report.get("coverage",{})
        if not isinstance(coverage,dict) or not any(isinstance(x,dict) and (x.get("state")=="OBSERVED" or x.get("state")=="PARTIAL" and isinstance(x.get("scanned"),int) and x["scanned"]>0) for x in coverage.values()):
            return False
        candidates=report.get("candidates")
        if not isinstance(candidates,list) or len(candidates)>20 or len({x["reference"] for x in candidates})!=len(candidates) or any(x.get("state")!="REVIEW_REQUIRED" for x in candidates):
            return False
        if report.get("buyer_candidates")!=sum(x.get("category")=="BUYER_CANDIDATE" for x in candidates):
            return False
    if stage=="research":
        report=result.get("report")
        if not isinstance(report,dict) or digest(report)!=e.get("report_sha256") or not report.get("discussions"):
            return False
        signals=report["discussions"]
        if not isinstance(signals,list) or not all(isinstance(x,dict) and x.get("type")=="discussion" for x in signals):
            return False
        if e["source_urls"]!=[x.get("url") for x in signals] or e["topic"]!=signals[0].get("topic") or e["observed_at"]!=report.get("observed_at"):
            return False
    if stage=="strategy":
        brief=result.get("brief")
        if not isinstance(brief,dict) or digest(brief)!=e.get("brief_sha256") or brief.get("strategy_mode")!="NOVA_HYBRID" or brief.get("model")!="apac.amazon.nova-micro-v1:0":
            return False
        research=done["research"]
        if e.get("research_sha256")!=research["evidence"]["report_sha256"] or brief.get("research_sha256")!=e["research_sha256"]:
            return False
        if brief.get("selected_signal") not in research["report"]["discussions"] or brief.get("source_urls")!=[brief["selected_signal"]["url"]]:
            return False
        if any(brief.get(k)!=e[k] for k in ("audience","offer","campaign_objective")) or set(brief.get("channels",{}))!={"LinkedIn","Instagram","YouTube"}:
            return False
    if stage=="content":
        if e["provider"]!="Gemini" or not valid_hash(e["draft_fingerprint"]) or not isinstance(e["channels"],list) or set(e["channels"])!={"LinkedIn","Instagram","YouTube"}:
            return False
        drafts=result.get("drafts")
        strategy=done["strategy"]
        if e.get("model")!="gemini-3.1-flash-lite" or e.get("strategy_sha256")!=strategy["evidence"]["brief_sha256"] or e.get("research_sha256")!=strategy["evidence"]["research_sha256"]:
            return False
        if not isinstance(drafts,list) or len(drafts)!=3 or digest(drafts)!=e["draft_fingerprint"]:
            return False
        if [d["channel"] for d in drafts]!=["LinkedIn","Instagram","YouTube"] or any(not isinstance(d.get("copy"),str) or not d["copy"].endswith(strategy["brief"]["cta"]) for d in drafts):
            return False
        for d in drafts:
            n=0 if d["channel"]=="LinkedIn" else 4
            if not all(isinstance(d.get(k),str) and d[k].strip() for k in ("title","visual_brief")) or not all(isinstance(d.get(k),list) and len(d[k])==n and all(isinstance(x,str) and x.strip() for x in d[k]) for k in ("cards","narration")):
                return False
    if stage in ("quality","approval","publication"):
        if not valid_hash(e["draft_fingerprint"]) or e["draft_fingerprint"]!=done["content"]["evidence"]["draft_fingerprint"]:
            return False
    if stage=="quality":
        review=result.get("review")
        if e["review_outcome"]!="PASS" or not isinstance(review,dict) or review.get("outcome")!="PASS" or review.get("model")!="apac.amazon.nova-micro-v1:0" or digest(review)!=e.get("review_sha256") or e["source_urls"]!=review.get("source_urls"):
            return False
        channels=review.get("channels")
        if not isinstance(channels,list) or [x["channel"] for x in channels]!=["LinkedIn","Instagram","YouTube"]:
            return False
        for x in channels:
            if x.get("outcome")!="PASS" or x.get("issues") or not x.get("checks") or not all(isinstance(y,dict) and y.get("draft_quote") and y.get("source_quote") and y.get("source_url") in e["source_urls"] for y in x["checks"]):
                return False
    if stage=="approval" and e["decision"]!="APPROVE":
        return False
    if stage=="publication" and (not isinstance(e["provider_post_ids"],dict) or set(e["provider_post_ids"])!={"LinkedIn","Instagram","YouTube"} or not all(isinstance(v,str) and v.strip() for v in e["provider_post_ids"].values())):
        return False
    return True

def advance(plan,now,reader):
    """Persist assignments; complete only on bound evidence. No side effects."""
    clock=now.astimezone(IST).strftime("%H:%M")
    done={}
    escalations=[]
    for task in plan["tasks"]:
        stage=task["stage"]
        deps=task["depends_on"]
        if task["status"]=="COMPLETE":
            done[stage]=task["result"]
            continue
        if not all(d in done for d in deps):
            task["status"]="BLOCKED" if clock>=task["start"] else "WAITING"
            task["blocker"]="Waiting for "+", ".join(d for d in deps if d not in done)
        elif clock<task["start"]:
            task["status"]="WAITING"
            task.pop("blocker",None)
        else:
            task.pop("blocker",None)
            if "assigned_at" not in task:
                task["assigned_at"]=stamp(now)
            task["status"]="ASSIGNED"
            result=reader(plan["day"],stage)
            if result is not None:
                try:
                    accepted=evidence_valid(task,result,done,now)
                except (TypeError,ValueError,KeyError):
                    accepted=False
                if accepted:
                    task.update(status="COMPLETE",result=result,overdue=False)
                    done[stage]=result
                    continue
                if isinstance(result,dict) and result.get("assignment_id")==task["assignment_id"] and result.get("producer")==task["owner"] and result.get("stage")==stage and result.get("status") in ("RUNNING","BLOCKED","FAILED"):
                    task["status"]=result["status"]
                    task["blocker"]=str(result.get("reason","Awaiting specialist completion"))[:250]
                    if stage=="research" and isinstance(result.get("report"),dict):
                        task["research_report"]=result["report"]
                    if stage=="quality" and isinstance(result.get("review"),dict):
                        task["quality_review"]=result["review"]
                        ref=result.get("review_reference",{})
                        if (result.get("status")=="BLOCKED" and result["review"].get("outcome")=="REVISE"
                            and isinstance(ref,dict) and ref.get("review_sha256")==digest(result["review"])
                            and ref.get("draft_fingerprint")==done.get("content",{}).get("evidence",{}).get("draft_fingerprint")
                            and ref.get("topic")==done.get("strategy",{}).get("brief",{}).get("selected_signal",{}).get("topic")):
                            task["quality_feedback"]={**ref,"assignment_id":task["assignment_id"]}
                        else:task.pop("quality_feedback",None)
                    if stage=="quality" and isinstance(result.get("coverage"),dict):
                        task["quality_coverage"]=result["coverage"]
                    if stage=="engagement" and isinstance(result.get("report"),dict):
                        task["engagement_report"]=result["report"]
                    if stage=="attribution" and isinstance(result.get("report"),dict):
                        task["attribution_report"]=result["report"]
                else:
                    task["status"]="EVIDENCE_REJECTED"
                    task["blocker"]="Missing, malformed or mismatched completion evidence"
        if task["status"]=="RUNNING":
            # No automatic retry of a paid or uncertain invocation. Timestamp
            # the first observed RUNNING state, not the earlier assignment.
            task.setdefault("running_observed_at",stamp(now))
            try:
                age=now-datetime.fromisoformat(task["running_observed_at"])
                if age>=timedelta(minutes=60):
                    task["status"]="STALE_HOLD"
                    task["blocker"]="Execution stale; reconcile result before any retry"
            except (TypeError,ValueError):task["status"]="STALE_HOLD";task["blocker"]="Invalid execution observation time"
        elif task["status"]!="STALE_HOLD":
            task.pop("running_observed_at",None)
        task["overdue"]=clock>=task["deadline"] or task["status"]=="STALE_HOLD"
        if task["overdue"]:
            escalations.append({"stage":stage,"owner":task["owner"],"reason":task.get("blocker","Assigned; no accepted completion evidence")})
    plan["escalations"]=escalations
    plan["updated"]=stamp(now)
    plan["summary"]={"complete":len(done),"total":len(plan["tasks"]),"overdue":len(escalations),
                     "next_assignment":next((t["stage"] for t in plan["tasks"] if t["status"]=="ASSIGNED"),None)}
    return plan

def buyer_summary(table,day):
    row=table.get_item(Key={"pk":"nickfury#buyers#"+day+"#v2"},ConsistentRead=True).get("Item",{})
    value=json.loads(row.get("data","{}"))
    report=value.get("report")
    if value.get("status")!="OBSERVED" or value.get("producer")!="Black Widow" or value.get("day")!=day or not isinstance(report,dict) or report.get("classifier")!="strict-procurement-v2" or digest(report)!=value.get("report_sha256"):
        return None
    candidates=report.get("candidates")
    if not isinstance(candidates,list) or len(candidates)>20:return None
    tenders=report.get("procurement_candidates")
    hn_observed=any(x=="OK" for x in report.get("coverage",{}).values())
    return {"observed_at":report.get("observed_at"),"public_requests":len(candidates) if hn_observed else None,
            "public_tenders":len(tenders) if isinstance(tenders,list) and report.get("procurement_coverage") in ("OBSERVED","PARTIAL") else None,
            "source_coverage":report.get("procurement_coverage","NOT_CONNECTED"),"qualified_leads":None}

def diagnostics(table,now):
    # Read only bounded trusted result keys. No provider payloads or credentials.
    out=[]
    for offset in range(3):
        day=(now.astimezone(IST).date()-timedelta(days=offset)).isoformat()
        stages=(("research","Black Widow"),("strategy","Doctor Strange"),("content","Spider-Man"),("quality","Iron Man"),("engagement","Captain America"),("attribution","Vision")) if offset==0 else (("content","Spider-Man"),("quality","Iron Man"),("attribution","Vision"))
        for stage,owner in stages:
            try:
                value=read_result(table,day,stage)
                if not isinstance(value,dict) or value.get("producer")!=owner or value.get("assignment_id")!=day+":"+stage or value.get("stage")!=stage:
                    out.append({"day":day,"agent":owner,"status":"NOT_OBSERVED"});continue
                code=value.get("http_status")
                out.append({"day":day,"agent":owner,"status":value.get("status"),
                            "reason":str(value.get("reason",""))[:200],"failure_stage":value.get("failure_stage"),
                            "completed_at":value.get("completed_at"),
                            "review_outcome":value.get("review",{}).get("outcome") if isinstance(value.get("review"),dict) else None,
                            "http_status":code if type(code) is int and 400<=code<=599 else None})
            except Exception:
                out.append({"day":day,"agent":owner,"status":"UNAVAILABLE"})
    return out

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

def owner_channel_action(table,client,body,now):
    day=now.date().isoformat();action=body.get("action")
    if set(body)!={"action","day","channel","fingerprint","confirm"} or body.get("day")!=day or body.get("channel")!="LinkedIn" or body.get("confirm") is not True or not valid_hash(body.get("fingerprint")):
        return api_reply(400,{"error":"Exact current-day LinkedIn fingerprint and explicit confirmation required"})
    row=table.get_item(Key={"pk":key_for(day)},ConsistentRead=True).get("Item",{})
    try:
        plan=json.loads(row["data"]);token,_,fp=channel_token(plan,day,"LinkedIn")
        if token!=body["fingerprint"]:raise ValueError("stale")
        approvals=plan.setdefault("channel_approvals",{})
        approval=approvals.get("LinkedIn")
        if action=="nick_fury_approve_channel":
            if approval and approval.get("fingerprint")!=token:raise ValueError("previous approval exists")
            if not approval:
                approvals["LinkedIn"]={"fingerprint":token,"batch":fp,"approved_by":"admin@launchlayer.in","approved_at":stamp(now)}
                table.put_item(Item={**row,"rev":int(row["rev"])+1,"data":json.dumps(plan,ensure_ascii=False)},ConditionExpression="rev = :r",ExpressionAttributeValues={":r":int(row["rev"])})
            return api_reply(200,{"status":"APPROVED","fingerprint":token,"published":False})
        if action!="nick_fury_publish_channel" or not approval or approval.get("fingerprint")!=token or approval.get("batch")!=fp:raise ValueError("approval required")
        # Explicit separate owner action; no scheduled publishing.
        response=client.invoke(FunctionName=os.environ["HAWKEYE_FUNCTION"],InvocationType="Event",Payload=json.dumps({"action":"hawkeye_publish_linkedin","day":day,"draft_fingerprint":token}).encode())
        return api_reply(202 if response.get("StatusCode")==202 else 502,{"status":"SUBMITTED_FOR_EXECUTION" if response.get("StatusCode")==202 else "UNCONFIRMED","published":False})
    except (KeyError,TypeError,ValueError,ClientError):return api_reply(409,{"error":"Current reviewed channel or approval unavailable; refresh"})

def channel_readiness(plan):
    """Read-only channel projection. Never grants approval or authorizes publication."""
    tasks={t["stage"]:t for t in plan.get("tasks",[])}
    content=tasks.get("content",{});quality=tasks.get("quality",{})
    c=content.get("result",{});q=quality.get("result",{})
    review=q.get("review") or quality.get("quality_review") or {}
    drafts=c.get("drafts",[]);e=c.get("evidence",{})
    ref=quality.get("quality_feedback",{}) if quality.get("status")=="BLOCKED" else q.get("review_reference",{})
    if quality.get("status")=="COMPLETE" and not ref:
        ref=q.get("evidence",{})
    bound=(content.get("status")=="COMPLETE" and isinstance(drafts,list) and digest(drafts)==e.get("draft_fingerprint")
           and digest(e)==c.get("evidence_sha256") and ref.get("draft_fingerprint")==e.get("draft_fingerprint")
           and ref.get("review_sha256")==digest(review))
    channels={}
    for ch in ("LinkedIn","Instagram","YouTube"):
        matches=[r for r in review.get("channels",[]) if r.get("channel")==ch] if bound else []
        outcome=matches[0].get("outcome") if len(matches)==1 else None
        channels[ch]={"technical_review":outcome if outcome in ("PASS","REVISE") else "UNVERIFIED",
                      "approval":"GLOBAL_GATE_UNCHANGED","publication":"NOT_VERIFIED",
                      "media_required":ch!="LinkedIn"}
    delivery=plan.get("hawkeye",{}).get("linkedin",{})
    if (bound and delivery.get("status")=="PUBLISHED" and delivery.get("day")==plan.get("day") and delivery.get("target")=="linkedin-143744064"
        and delivery.get("draft_fingerprint")==e.get("draft_fingerprint") and isinstance(delivery.get("provider_post_id"),str)
        and delivery["provider_post_id"].startswith(("urn:li:share:","urn:li:ugcPost:"))):
        channels["LinkedIn"]["publication"]="PROVIDER_REPORTED"
    try:
        token,_,_=channel_token(plan,plan["day"],"LinkedIn")
        channels["LinkedIn"]["fingerprint"]=token
        channels["LinkedIn"]["approval"]="APPROVED" if plan.get("channel_approvals",{}).get("LinkedIn",{}).get("fingerprint")==token else "AWAITING_OWNER"
    except (KeyError,TypeError,ValueError):pass
    return {"channels":channels,"scope":"LinkedIn text can be approved and submitted independently. Other channels require reviewed final media."}

def revision_request(table,body,now):
    day=now.date().isoformat()
    if now.strftime("%H:%M")>="18:30":return api_reply(409,{"error":"Same-day revision window closed; next campaign retains findings"})
    if set(body)!={"action","day","review_sha256","confirm_free_tier"} or body.get("day")!=day or body.get("confirm_free_tier") is not True or not valid_hash(body.get("review_sha256")):
        return api_reply(400,{"error":"Exact review and free-tier confirmation required"})
    row=table.get_item(Key={"pk":key_for(day)},ConsistentRead=True).get("Item",{})
    try:
        plan=json.loads(row["data"]);tasks={t["stage"]:t for t in plan["tasks"]}
        if plan.get("editorial_revision") or plan.get("channel_approvals") or revision_readiness(plan)["state"]!="REVISION_REQUIRED" or body["review_sha256"]!=tasks["quality"]["quality_feedback"]["review_sha256"]:
            raise ValueError("revision unavailable")
        if any(read_result(table,day,x) is not None for x in ("approval","publication")) or table.get_item(Key={"pk":"nickfury#delivery#"+day+"#linkedin"},ConsistentRead=True).get("Item"):raise ValueError("downstream exists")
        cr=table.get_item(Key={"pk":"nickfury#result#"+day+"#content"},ConsistentRead=True)["Item"]
        qr=table.get_item(Key={"pk":"nickfury#result#"+day+"#quality"},ConsistentRead=True)["Item"]
        old=json.loads(cr["data"]);review=json.loads(qr["data"])
        if cr["status"]!="COMPLETE" or qr["status"]!="BLOCKED" or old!=tasks["content"]["result"] or review.get("review")!=tasks["quality"]["quality_review"] or review.get("review_reference",{}).get("review_sha256")!=body["review_sha256"] or len(cr["data"])+len(qr["data"])>50000:
            raise ValueError("original evidence changed")
        plan["editorial_revision"]={"state":"GENERATING","attempt":1,"requested_at":stamp(now),"requested_by":"admin@launchlayer.in","previous_content":cr["data"],"previous_quality":qr["data"],"review_sha256":body["review_sha256"]}
        for stage in ("content","quality","approval","publication"):
            t=tasks[stage]
            for k in ("result","quality_review","quality_feedback","quality_coverage","assigned_at"):t.pop(k,None)
            t["status"]="ASSIGNED" if stage=="content" else "BLOCKED"
        tasks["content"]["assigned_at"]=stamp(now)
        table.put_item(Item={**row,"rev":int(row["rev"])+1,"data":json.dumps(plan,ensure_ascii=False)},ConditionExpression="rev = :r",ExpressionAttributeValues={":r":int(row["rev"])})
        return api_reply(202,{"status":"REVISION_QUEUED","publication_authorized":False})
    except (KeyError,TypeError,ValueError,ClientError):return api_reply(409,{"error":"Revision unavailable; refresh exact current-day evidence"})

def revision_reader(plan,table):
    rev=plan.get("editorial_revision",{})
    def read(day,stage):
        result=read_result(table,day,stage)
        if rev and stage in ("content","quality") and result is not None:
            old=json.loads(rev["previous_content" if stage=="content" else "previous_quality"])
            if result==old:return None
            if result.get("editorial_revision",{}).get("review_sha256")!=rev["review_sha256"]:return {"status":"INVALID"}
        return result
    return read

def revision_dispatch(table,client,day):
    plan=json.loads(table.get_item(Key={"pk":key_for(day)},ConsistentRead=True).get("Item",{}).get("data","{}"))
    rev=plan.get("editorial_revision",{})
    if not rev:return None
    tasks={t["stage"]:t for t in plan["tasks"]}
    if rev["state"]=="GENERATING" and tasks["content"]["status"]=="ASSIGNED" and read_result(table,day,"content")==json.loads(rev["previous_content"]):
        env,action="SPIDERMAN_FUNCTION","spiderman_editorial_revision"
    elif rev["state"]=="REVIEWING" and tasks["quality"]["status"]=="ASSIGNED" and read_result(table,day,"quality")==json.loads(rev["previous_quality"]):
        env,action="IRON_MAN_FUNCTION","iron_man_editorial_revision"
    else:return None
    response=client.invoke(FunctionName=os.environ[env],InvocationType="Event",Payload=json.dumps({"action":action,"day":day,"review_sha256":rev["review_sha256"]}).encode())
    return "ACCEPTED" if response.get("StatusCode")==202 else "UNCONFIRMED"

def revision_readiness(plan):
    tasks={t["stage"]:t for t in plan.get("tasks",[])}
    q=tasks.get("quality",{});ref=q.get("quality_feedback",{})
    review=q.get("quality_review",{})
    ready=(not plan.get("editorial_revision") and not plan.get("channel_approvals") and q.get("status")=="BLOCKED" and bool(ref) and ref.get("review_sha256")==digest(review)
           and review.get("outcome")=="REVISE" and any(x.get("outcome")=="REVISE" for x in review.get("channels",[]))
           and not any(tasks.get(s,{}).get("status")=="COMPLETE" for s in ("approval","publication")))
    return {"state":"REVISION_REQUIRED" if ready else plan.get("editorial_revision",{}).get("state","NOT_ELIGIBLE_OR_UNVERIFIED"),
            "review_sha256":ref.get("review_sha256") if ready else None,
            "automatic_revision_enabled":False,"scope":"One owner-confirmed same-day revision; no approval or publication carried forward."}

def editorial_calendar(now):
    """Proposed weekly cadence; not provider reservations or publication permission."""
    start=now.astimezone(IST).date()
    slots={0:("LinkedIn post","Instagram Reel"),1:("YouTube Short",),2:("LinkedIn post","YouTube Short"),
           3:("Instagram Reel",),4:("LinkedIn post","YouTube Short"),5:("Instagram Reel","YouTube long-form"),6:("LinkedIn post",)}
    return {"state":"PROPOSED","days":[{"day":(start+timedelta(days=n)).isoformat(),"formats":list(slots[(start+timedelta(days=n)).weekday()])} for n in range(7)],
            "scope":"Planning only. No slots reserved, content approved, or posts scheduled."}

ANALYTICS_SLOTS=("0700","1100","1500","1930")
VIDEO_ANALYTICS_SLOTS=ANALYTICS_SLOTS+("2000",)

def dispatch_buyers(table, now, client_factory):
    """Public research only. Black Widow claims each day before reading sources."""
    function = os.environ.get("BLACK_WIDOW_FUNCTION")
    local = now.astimezone(IST)
    if not function or local.strftime("%H:%M") < "07:15":
        return {}
    day = local.date().isoformat()
    try:
        row = table.get_item(Key={"pk": "nickfury#buyers#"+day+"#v2"}, ConsistentRead=True).get("Item")
        if row is not None:
            return {"buyer_dispatch": "ALREADY_CLAIMED"}
        payload = {"action": "black_widow_buyers", "day": day}
        response = client_factory("lambda").invoke(
            FunctionName=function, InvocationType="Event", Payload=json.dumps(payload).encode())
        return {"buyer_dispatch": "ACCEPTED" if response.get("StatusCode")==202 else "UNCONFIRMED"}
    except Exception:
        return {"buyer_dispatch": "FAILED"}

def dispatch_analytics(table, now, client_factory):
    """Use Captain's half-hour IST window, including the 07:15 recovery tick."""
    function = os.environ.get("CAPTAIN_AMERICA_FUNCTION")
    local = now.astimezone(IST)
    slot = local.replace(minute=30 if local.minute >= 30 else 0).strftime("%H%M")
    if not function or slot not in VIDEO_ANALYTICS_SLOTS:
        return {}
    day = local.date().isoformat()
    outcome = {"analytics_slot": slot}
    try:
        # Captain also claims atomically before making any provider requests.
        if table.get_item(Key={"pk": analytics_key(day, slot)}, ConsistentRead=True).get("Item"):
            outcome["analytics_dispatch"] = "ALREADY_CLAIMED"
        else:
            payload = {"action": "captain_america_analytics", "day": day, "slot": slot}
            response = client_factory("lambda").invoke(
                FunctionName=function, InvocationType="Event", Payload=json.dumps(payload).encode())
            outcome["analytics_dispatch"] = "ACCEPTED" if response.get("StatusCode") == 202 else "UNCONFIRMED"
    except Exception:
        outcome["analytics_dispatch"] = "FAILED"
    return outcome
SOCIAL_CHANNELS=("LinkedIn","Instagram","YouTube")
def analytics_key(day,slot):
    return "nickfury#result#"+day+"#analytics-"+slot+"#engagement"

def analytics_observation(table,day,slot):
    row=table.get_item(Key={"pk":analytics_key(day,slot)},ConsistentRead=True).get("Item",{})
    if not row:return {"state":"NOT_RUN"}
    if row.get("status")=="RUNNING":return {"state":"RUNNING"}
    value=json.loads(row["data"]);report=value.get("report")
    if value.get("producer")!="Captain America" or value.get("kind")!="native_social_metrics_v1" or value.get("day")!=day or value.get("slot")!=slot or value.get("status") not in ("OBSERVED","BLOCKED") or row.get("status")!=value["status"] or not isinstance(report,dict) or digest(report)!=value.get("report_sha256"):
        return {"state":"EVIDENCE_REJECTED"}
    if report.get("day")!=day or report.get("slot")!=slot or report.get("producer")!="Captain America" or report.get("kind")!="native_social_metrics_v1":return {"state":"EVIDENCE_REJECTED"}
    start=datetime.fromisoformat(day+"T"+slot[:2]+":"+slot[2:]+":00+05:30")
    observed=datetime.fromisoformat(report["observed_at"])
    if observed.utcoffset() is None or not timedelta(0)<=observed-start<timedelta(minutes=30):return {"state":"EVIDENCE_REJECTED"}
    return {"state":value["status"],"report":report,"sha256":value["report_sha256"]}

def social_counts(value):
    return {k:v for k,v in value.items() if k in ("followers","subscribers","views","video_count","media_count","likes","comments","reach","saved","shares") and type(v) is int and 0<=v<=10**15} if isinstance(value,dict) else {}

def social_delta(before,after):
    a,b=social_counts(before),social_counts(after)
    return {k:b[k]-a[k] for k in sorted(a.keys()&b.keys())}

def social_compare(previous,current,channel):
    if not previous.get("report") or not current.get("report"):return None
    a=previous["report"];b=current["report"]
    elapsed=(datetime.fromisoformat(b["observed_at"])-datetime.fromisoformat(a["observed_at"])).total_seconds()/3600
    if not 23.5<=elapsed<=24.5:return None
    x=a["channels"].get(channel,{});y=b["channels"].get(channel,{})
    if any(v.get("state") not in ("OBSERVED","PARTIAL") for v in (x,y)):return None
    old={p["id"]:p for p in x.get("posts",[]) if isinstance(p,dict) and "id" in p}
    posts=[]
    for p in y.get("posts",[])[:10]:
        prior=old.get(p["id"])
        if prior is None or prior.get("format")!=p.get("format"):continue
        delta=social_delta(prior.get("metrics"),p.get("metrics"))
        if delta:posts.append({"id":p["id"],"format":p.get("format"),"published":p.get("published"),"delta":delta,"latest":social_counts(p.get("metrics"))})
    account=social_delta(x.get("account"),y.get("account"))
    if not account and not posts:return None
    return {"hours":round(elapsed,2),"account_delta":account,"matched_posts":posts,"scope":"Same checkpoint, same account and same post IDs; signed counter changes, not unique reach or causal effects."}

def video_detail(post):
    """Typed evidence only; never pass provider captions or error strings to models."""
    raw=post.get("detail")
    if not isinstance(raw,dict) or raw.get("source") not in ("youtube_analytics_api","instagram_media_insights"):return {}
    def number(v,cap=10**15):
        return v if type(v) in (int,float) and 0<=v<=cap else None
    out={"source":raw["source"],"state":raw.get("state") if raw.get("state") in ("OBSERVED","PENDING","UNAVAILABLE") else "UNAVAILABLE"}
    for k in ("start_date","requested_end_date"):
        v=raw.get(k)
        if isinstance(v,str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}",v):out[k]=v
    metrics=raw.get("metrics",{})
    if not isinstance(metrics,dict):metrics={}
    out["metrics"]={k:number(metrics.get(k)) for k in ("analytics_views","engaged_views","watch_minutes","watch_seconds","average_view_duration","average_percentage_viewed","analytics_shares","subscribers_gained","subscribers_lost")}
    out["retention"]=[]
    curve=raw.get("retention",[])
    if isinstance(curve,list):
        for p in curve[:7]:
            if not isinstance(p,dict):continue
            x=number(p.get("position"),1); y=number(p.get("watch_ratio"),100)
            if x is not None and y is not None:out["retention"].append({"position":x,"watch_ratio":y,"relative":number(p.get("relative"),1)})
    return out

def video_topic(title):
    """Conservative title-derived topic hypothesis; not an approved experiment ID."""
    if not isinstance(title,str):return None
    patterns=(("Kubernetes",r"\b(kubernetes|k8s|crashloopbackoff|kubectl|eks)\b"),
              ("Terraform",r"\b(terraform|opentofu)\b"),
              ("FinOps",r"\b(finops|cloud cost|aws bill|cost explorer|nat gateway)\b"),
              ("CI/CD",r"\b(ci/cd|jenkins|github actions|pipeline|rollback)\b"),
              ("observability",r"\b(observability|prometheus|grafana|cloudwatch)\b"),
              ("DevOps",r"\b(docker|container|devops)\b"),
              ("AWS",r"\b(aws|ec2|s3|lambda)\b"),
              ("SRE",r"\b(sre|slo|incident|reliability)\b"))
    matches=[topic for topic,pattern in patterns if re.search(pattern,title,re.I)]
    return matches[0] if len(matches)==1 else None

def growth_observation(channel, post, observed_at):
    """Comparable-age observation; never infer missing retention from views."""
    try:
        observed = datetime.fromisoformat(observed_at)
        published = datetime.fromisoformat(post["published"])
        if observed.utcoffset() is None or published.utcoffset() is None or observed < published:
            return None
        hours = (observed - published).total_seconds() / 3600
    except (KeyError, TypeError, ValueError):
        return None
    windows = (1, 24, 48, 72, 168)
    # Report nearest due checkpoint only within a bounded late window.
    # Daily collector cannot guarantee an exact one-hour snapshot.
    checkpoint = next((w for w in windows if w <= hours <= w + (1 if w == 1 else 6)), None)
    metrics = social_counts(post.get("metrics"))
    detail=video_detail(post); dm=detail.get("metrics",{})
    return {"channel": channel, "format": post.get("format"), "published_at": post["published"],
            "observed_at": observed_at, "age_hours": round(hours, 2), "checkpoint_hours": checkpoint,
            "source": "native_social_metrics_v1", "views": metrics.get("views"),
            "shares": metrics.get("shares"), "saves": metrics.get("saved"),
            "feed_exposure": None, "engaged_views": dm.get("engaged_views"), "stayed_to_watch": None,
            "swiped_away": None, "average_percentage_viewed": dm.get("average_percentage_viewed"), "average_view_duration": dm.get("average_view_duration"),
            "detail":detail, "topic":video_topic(post.get("title")),
            "next_action": "REQUEST_AUTHORIZED_RETENTION_EVIDENCE" if channel in ("YouTube", "Instagram") else "REVIEW_AVAILABLE_METRICS"}


def social_day(table,day):
    previous=(datetime.fromisoformat(day)-timedelta(days=1)).date().isoformat()
    checks=[]
    for slot in ANALYTICS_SLOTS:
        try:
            current=analytics_observation(table,day,slot)
            prior=analytics_observation(table,previous,slot)
            report=current.get("report",{})
            channels={}
            for ch in SOCIAL_CHANNELS:
                src=report.get("channels",{}).get(ch,{})
                posts=[{"id":p["id"],"title":str(p.get("title",""))[:120],"format":p.get("format"),"published":p.get("published"),"metrics":social_counts(p.get("metrics")),"detail":video_detail(p)} for p in src.get("posts",[])[:10]]
                channels[ch]={"state":src.get("state","NOT_OBSERVED"),"account":social_counts(src.get("account")),"posts":posts,"growth_observations":[g for p in posts if (g:=growth_observation(ch,p,report.get("observed_at"))) is not None],"comparison":social_compare(prior,current,ch),"reason":src.get("reason")}
            checks.append({"slot":slot,"state":current["state"],"observed_at":report.get("observed_at"),"channels":channels})
        except Exception:checks.append({"slot":slot,"state":"UNAVAILABLE","channels":{}})
    return {"day":day,"checkpoints":checks,"observed":sum(c["state"]=="OBSERVED" for c in checks),"expected":4}

def pepper_editorial_decision(channel, trajectory):
    """Use one recent 24h baseline, selected independently of performance."""
    metric = {"Instagram": "saved", "YouTube": "comments", "LinkedIn": "comments"}[channel]
    decision = {"action": "COLLECT_EVIDENCE", "metric": metric,
                "next_step": f"Capture native views and {metric} at 24–30 hours after publication.",
                "evidence": None}
    for check in reversed(trajectory):
        candidates = []
        for post in check["posts"]:
            growth = post["growth"]
            if (growth and growth["checkpoint_hours"] == 24
                    and isinstance(post["id"], str) and post["id"].strip()):
                candidates.append(post)
        if not candidates:
            continue
        post = min(candidates, key=lambda p: (p["growth"]["age_hours"], p["id"]))
        growth = post["growth"]
        views, count = growth["views"], post["metrics"].get(metric)
        decision["evidence"] = {"post_id": post["id"], "format": growth["format"],
                                "observed_at": check["observed_at"], "age_hours": growth["age_hours"],
                                "views": views, metric: count}
        if not views or count is None:
            return decision
        if count == 0:
            step = ("Ask viewers to save the diagnostic checklist." if metric == "saved" else
                    "Ask which error viewers encountered during the lab.")
        elif metric == "saved":
            step = "Test a save prompt that names the exact troubleshooting step to revisit."
        else:
            return {**decision, "action": "REVIEW_COMMENTS",
                    "next_step": "Check for recurring learner questions before drafting a follow-up lab."}
        return {**decision, "action": "TEST_CTA", "next_step": step,
                "measurement": f"Confirm matching format and hold topic and opening fixed. Compare {metric} per view at 24–30 hours on this channel as directional evidence only."}
    return decision


def video_feedback(table,day):
    """Seven-day hash-verified observations; same-platform, same-format age cohorts."""
    observations={"YouTube":{}, "Instagram":{}}
    receipts={}
    for offset in range(1,8):
        date=(datetime.fromisoformat(day)-timedelta(days=offset)).date().isoformat()
        try:
            row=table.get_item(Key={"pk":"nickfury#delivery#"+date+"#r14-native-observation"},ConsistentRead=True).get("Item",{})
            value=json.loads(row.get("data","{}")); items=value.get("receipts",[])
            if value.get("day")!=date or value.get("producer")!="Hawkeye" or not isinstance(items,list) or len(items)>40 or digest(items)!=value.get("receipts_sha256"):continue
            for entry in items:
                ch=entry["channel"]; ident=entry["provider_post_id"]; fp=entry["fingerprint"]
                if ch not in observations or not isinstance(ident,str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}",ident) or not isinstance(fp,str) or not re.fullmatch(r"[0-9a-f]{64}",fp):continue
                key=(ch,ident)
                existing=receipts.get(key)
                if key not in receipts:receipts[key]=entry
                elif existing!=entry:receipts[key]=None
        except (KeyError,ValueError,TypeError,AttributeError):continue
    for offset in range(1,8):
        date=(datetime.fromisoformat(day)-timedelta(days=offset)).date().isoformat()
        for slot in VIDEO_ANALYTICS_SLOTS:
            try:
                report=analytics_observation(table,date,slot).get("report",{})
                for channel,records in observations.items():
                    src=report.get("channels",{}).get(channel,{})
                    if src.get("state") not in ("OBSERVED","PARTIAL"):continue
                    for p in src.get("posts",[])[:10]:
                        ident=p.get("id")
                        if not isinstance(ident,str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}",ident):continue
                        g=growth_observation(channel,p,report.get("observed_at"))
                        if not g:continue
                        r=records.setdefault(ident,{"id":ident,"checkpoints":{},"detail":{},"topic":None,"format":None,"published_at":g["published_at"],"latest_observed_at":g["observed_at"]})
                        if g["observed_at"]>r["latest_observed_at"]:r["latest_observed_at"]=g["observed_at"]
                        if g["topic"] and g["observed_at"]>=r.get("topic_observed_at",""):
                            r["topic"]=g["topic"];r["topic_observed_at"]=g["observed_at"]
                        if g["format"] in ("SHORTS","VIDEO_ON_DEMAND","LIVE_STREAM","REELS") and g["observed_at"]>=r.get("format_observed_at",""):
                            r["format"]=g["format"];r["format_observed_at"]=g["observed_at"]
                        w=g["checkpoint_hours"]
                        if w in (24,48,72):
                            key=str(w); old=r["checkpoints"].get(key)
                            if old is None or g["age_hours"]<old["age_hours"]:
                                r["checkpoints"][key]={"age_hours":g["age_hours"],"observed_at":g["observed_at"],"views":g["views"],"saves":g["saves"],"shares":g["shares"],"report_sha256":digest(report)}
                        detail=g["detail"]
                        if detail.get("state")=="OBSERVED" and g["observed_at"]>r.get("detail_observed_at",""):
                            r["detail"]=detail;r["detail_observed_at"]=g["observed_at"]
            except (KeyError,ValueError,TypeError,AttributeError):continue
    out={}
    for channel,records in observations.items():
        cohorts={}
        for r in records.values():
            # Provider observation plus an exact Hawkeye receipt is attribution,
            # never an inference from title or the scheduled time.
            receipt=receipts.get((channel,r["id"]))
            if receipt:
                r["asset_fingerprint"]=receipt["fingerprint"]
                e=receipt.get("experiment")
                if isinstance(e,dict) and set(e)=={"brief_sha256","topic","variable","baseline_video_id"} and isinstance(e["brief_sha256"],str) and re.fullmatch(r"[0-9a-f]{64}",e["brief_sha256"]) and isinstance(e["topic"],str) and re.fullmatch(r"[A-Za-z0-9 /_-]{1,60}",e["topic"]) and e["variable"] in ("Opening hook","Pacing","Format","CTA") and (e["baseline_video_id"] is None or isinstance(e["baseline_video_id"],str)):
                    r["experiment"]=e;r["topic"]=e["topic"]
            try:
                age=(datetime.fromisoformat(r["latest_observed_at"])-datetime.fromisoformat(r["published_at"])).total_seconds()/3600
                r["checkpoint_status"]={str(w):("MEASURED" if str(w) in r["checkpoints"] else "MISSED" if age>w+6 else "AWAITING_OBSERVATION") for w in (24,48,72)}
            except (ValueError,TypeError):r["checkpoint_status"]={}
            if not r["format"]:continue
            for window,point in r["checkpoints"].items():
                if type(point["views"]) is int:cohorts.setdefault((r["format"],window),[]).append((r,point))
        comparisons=[]
        for (kind,window),items in sorted(cohorts.items()):
            if len(items)<2:continue
            ranked=sorted(items,key=lambda x:(-x[1]["views"],x[0]["id"]))
            winner,point=ranked[0]
            peers=[(r,p) for r,p in ranked[1:] if abs(p["age_hours"]-point["age_hours"])<=2]
            if not peers or point["views"]<=peers[0][1]["views"]:continue
            peer,base=peers[0]
            comparisons.append({"format":kind,"checkpoint_hours":int(window),"sample_size":1+len(peers),"leading_video_id":winner["id"],"topic_hypothesis":winner["topic"],"views":point["views"],"comparison_video_id":peer["id"],"comparison_views":base["views"],"age_hours":point["age_hours"],"comparison_age_hours":base["age_hours"],"report_sha256":point["report_sha256"],"comparison_report_sha256":base["report_sha256"]})
        selected=sorted(records.values(),key=lambda r:(r.get("detail_observed_at",""),max((p["observed_at"] for p in r["checkpoints"].values()),default="")),reverse=True)[:8]
        experiments=[]
        for r in selected:
            detail=r["detail"];curve=detail.get("retention",[])
            early=next((p for p in curve if .04<=p["position"]<=.06),None)
            middle=next((p for p in curve if .49<=p["position"]<=.51),None)
            if early and early["watch_ratio"]<.7:
                variable="Opening hook";action="Show actual failure or terminal evidence immediately; remove introductory filler."
            elif early and middle and early["watch_ratio"]-middle["watch_ratio"]>.25:
                variable="Pacing";action="Shorten explanation blocks and interleave visible diagnostic steps."
            elif channel=="Instagram" and detail.get("metrics",{}).get("average_view_duration") is not None:
                variable="Pacing";action="Test a shorter explanation and compare average watch duration at comparable lengths."
            else:continue
            experiments.append({"video_id":r["id"],"format":r["format"],"topic_hypothesis":r["topic"],"variable":variable,"action":action,"observed_at":r["detail_observed_at"],"detail":detail})
        outcomes=[]
        for r in selected:
            experiment=r.get("experiment",{})
            baseline=records.get(experiment.get("baseline_video_id")) if experiment else None
            if not baseline or baseline["id"]==r["id"] or not r["format"] or baseline["format"]!=r["format"]:continue
            # Matched, independently measured windows only. Signed change is
            # directional evidence, not proof the creative change caused it.
            for window,point in r["checkpoints"].items():
                prior=baseline["checkpoints"].get(window)
                if not prior or abs(point["age_hours"]-prior["age_hours"])>2 or type(point["views"]) is not int or type(prior["views"]) is not int:continue
                outcomes.append({"video_id":r["id"],"asset_fingerprint":r["asset_fingerprint"],"experiment_sha256":digest(experiment),"variable":experiment["variable"],"baseline_video_id":baseline["id"],"format":r["format"],"checkpoint_hours":int(window),"views":point["views"],"baseline_views":prior["views"],"views_change":point["views"]-prior["views"],"age_hours":point["age_hours"],"baseline_age_hours":prior["age_hours"],"report_sha256":point["report_sha256"],"baseline_report_sha256":prior["report_sha256"]})
        out[channel]={"schema":"video_feedback_v1","state":"OBSERVED" if any(r["detail"] or r["checkpoints"] for r in selected) else "UNAVAILABLE","lookback_days":7,"videos":selected[:5],"comparisons":comparisons[:6],"creative_experiments":experiments[:3],"experiment_outcomes":outcomes[:12],"limitations":"Directional same-format comparisons within two hours of age; exact approved experiment when Hawkeye receipt matched, otherwise title-derived topic hypotheses; delayed retention separate; missed checkpoints unknown.","publication_authorized":False}
    return out

def social_strategy_evidence(table,day):
    prev=(datetime.fromisoformat(day)-timedelta(days=1)).date().isoformat()
    data=social_day(table,prev)
    summary={"day":prev,"observed":data["observed"],"expected":4,"channels":{}}
    feedback=video_feedback(table,day)
    # Per-channel use latest observed checkpoint; record coverage of all four.
    # Keep the actual same-slot 24h comparison and latest metrics separate.
    for ch in SOCIAL_CHANNELS:
        available=[c for c in data["checkpoints"] if c["state"]=="OBSERVED" and c.get("channels",{}).get(ch,{}).get("state") in ("OBSERVED","PARTIAL")]
        if not available:
            summary["channels"][ch]={"state":"UNAVAILABLE","observed_checkpoints":0,"video_feedback":feedback.get(ch,{})};continue
        latest=available[-1];source=latest["channels"][ch]
        comparable=[c for c in available if c["channels"][ch].get("comparison")]
        comparison=comparable[-1]["channels"][ch]["comparison"] if comparable else None
        # Preserve all observed checkpoints for the same fixed set of recent
        # post IDs; do not sum changing membership or invent missing values.
        tracked={p["id"] for p in source["posts"][:5]}
        trajectory=[]
        for check in available:
            measured=check["channels"][ch]
            trajectory.append({"slot":check["slot"],"observed_at":check["observed_at"],
                "account":measured["account"],"posts":[{"id":p["id"],"metrics":p["metrics"],"growth":growth_observation(ch,p,check["observed_at"])} for p in measured["posts"] if p["id"] in tracked]})
        # No raw captions in model data.
        summary["channels"][ch]={"state":source["state"],"observed_checkpoints":len(available),"trajectory":trajectory,
            "editorial_decision":pepper_editorial_decision(ch, trajectory),"video_feedback":feedback.get(ch,{}),
            "latest_slot":latest["slot"],"observed_at":latest["observed_at"],"account":source["account"],
            "posts":[{k:p[k] for k in ("id","format","published","metrics")} for p in source["posts"][:5]],
            "comparison_slot":comparable[-1]["slot"] if comparable else None,"comparison":comparison}
    return summary


# BEGIN PEPPER POLICY MIRROR — single-file Lambda release contract.
# Keep exact behavior synchronized with pepper.py; parity is tested in CI.
PEPPER_CHANNELS = ("LinkedIn", "Instagram", "YouTube")
PEPPER_MAX_BUFFER_DAYS = 7

def pepper_policy(now: datetime, channels: Mapping, assets: list[dict], *, budget_ok: bool,
         inventory_complete: bool, monthly_remaining: int | None) -> dict:
    """Return at most one candidate per channel; never authorize a side effect.

    A ready asset must have a distinct immutable fingerprint, rights clearance,
    technical acceptance and existing owner approval bound to that fingerprint.
    Video additionally requires exact-final-media THOR acceptance. Callers must
    atomically reserve a slot before publishing, recheck budget/capacity and
    handle unknown outcomes via reconciliation. A blocked channel cannot block
    other healthy channels.
    """
    if now.utcoffset() is None:
        raise ValueError("timezone required")
    result = {}
    for channel in PEPPER_CHANNELS:
        state = channels.get(channel, {})
        if not inventory_complete or state.get("inventory_complete") is not True:
            result[channel] = {"action": "RECONCILE", "reason": "inventory unknown"}
            continue
        if state.get("uncertain") is not False:
            result[channel] = {"action": "RECONCILE", "reason": "delivery uncertain"}
            continue
        if state.get("connected") is not True:
            result[channel] = {"action": "HOLD_CHANNEL", "reason": "connection unavailable"}
            continue
        if budget_ok is not True:
            result[channel] = {"action": "HOLD_CHANNEL", "reason": "budget unverified"}
            continue
        if type(monthly_remaining) is not int or monthly_remaining <= 0:
            result[channel] = {"action": "PREPARE_ONLY", "reason": "capacity unavailable"}
            continue
        scheduled = state.get("next_scheduled")
        if scheduled is not None:
            try:
                due = datetime.fromisoformat(scheduled)
                if due.utcoffset() is None or due < now:
                    raise ValueError()
            except (TypeError, ValueError):
                result[channel] = {"action": "RECONCILE", "reason": "invalid schedule"}
                continue
            if due <= now + timedelta(days=PEPPER_MAX_BUFFER_DAYS):
                result[channel] = {"action": "BUFFERED", "reason": "next slot covered"}
                continue
        candidates = []
        used = state.get("used_fingerprints")
        if not isinstance(used, (list, set, tuple)):
            result[channel] = {"action": "RECONCILE", "reason": "usage ledger unknown"}
            continue
        for asset in assets:
            fp = asset.get("fingerprint")
            if not isinstance(fp, str) or len(fp) != 64 or any(c not in "0123456789abcdef" for c in fp):
                continue
            if (asset.get("channel") != channel or fp in used or
                asset.get("technical_review") != fp or asset.get("owner_approval") != fp or
                asset.get("rights_clear") is not True):
                continue
            kind = asset.get("kind")
            if kind == "video":
                if asset.get("thor_final_review") != fp or type(asset.get("thor_score")) is not int or not 95 <= asset["thor_score"] <= 100:
                    continue
                # R10.1: actual rendered opening evidence, not script scoring.
                opening = asset.get("thor_opening_review")
                dimensions = ("specificity", "curiosity", "visible_proof", "truthfulness", "audience_fit")
                if (not isinstance(opening, dict) or opening.get("fingerprint") != fp
                    or opening.get("reviewer") != "THOR" or opening.get("stage") != "FINAL_MEDIA"
                    or opening.get("critical_defects") is not False):
                    continue
                scores = opening.get("scores")
                if (not isinstance(scores, dict) or set(scores) != set(dimensions)
                    or any(type(scores[k]) is not int or not 0 <= scores[k] <= 4 for k in dimensions)
                    or sum(scores.values()) < 18):
                    continue
            elif kind != "text" or channel != "LinkedIn":
                continue
            candidates.append((0 if kind == "video" else 1, fp, kind))
        if not candidates:
            result[channel] = {"action": "BUILD_BUFFER", "reason": "no approved unused asset"}
            continue
        _, fp, kind = min(candidates)
        result[channel] = {"action": "PROPOSE_RESERVATION", "fingerprint": fp, "kind": kind}
    return result
# END PEPPER POLICY MIRROR

PEPPER_TARGETS={"LinkedIn":"linkedin-143744064","Instagram":"instagram-17841476097716229","YouTube":"youtube-UCOafZATka7QRig0GFKX9n6w"}
PEPPER_RUBRIC=("specificity","curiosity","visible_proof","truthfulness","audience_fit")


def _validate_experiment(asset,e):
    if (not isinstance(e,dict) or set(e)!={"brief_sha256","topic","variable","baseline_video_id"} or not valid_hash(e["brief_sha256"])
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
        if n["timezone"]!=IST_ZONE_NAME:
            raise ValueError("timezone must be Asia/Kolkata")
        raw_ts=n["publish_at"].strip() if isinstance(n["publish_at"],str) else ""
        if raw_ts.endswith("Z"):
            raw_ts=raw_ts[:-1]+"+00:00"
        try:
            at=datetime.fromisoformat(raw_ts)
        except (ValueError,TypeError):
            raise ValueError("invalid native publication time")
        if at.utcoffset() is None or at.second or at.microsecond:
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
    for name,maxbytes in (("video",video_cap),("cover",2_000_000)):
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

def validate_pepper_assets(assets):
    if not isinstance(assets,list) or len(assets)>200:
        raise ValueError("invalid approved assets")
    normalized=[];seen=set()
    for a in assets:
        if not isinstance(a,dict):
            raise ValueError("invalid asset entry")
        fp=a.get("fingerprint");ch=a.get("channel");kind=a.get("kind")
        if not valid_hash(fp) or fp in seen or ch not in PEPPER_CHANNELS or kind not in ("text","video"):
            raise ValueError("invalid asset identity")
        if kind=="text" and ch!="LinkedIn":
            raise ValueError("text only on LinkedIn")
        if a.get("rights_clear") is not True or a.get("technical_review")!=fp or a.get("owner_approval")!=fp:
            raise ValueError("missing asset review bindings")
        item={"fingerprint":fp,"channel":ch,"kind":kind,"rights_clear":True,"technical_review":fp,"owner_approval":fp}
        if isinstance(a.get("approved_at"),str) and a["approved_at"].strip():
            item["approved_at"]=a["approved_at"].strip()[:40]
        if kind=="video":
            ts=a.get("thor_score");opening=a.get("thor_opening_review")
            if a.get("thor_final_review")!=fp or type(ts) is not int or not 95<=ts<=100:
                raise ValueError("missing THOR final score")
            if (not isinstance(opening,dict) or opening.get("fingerprint")!=fp
                or opening.get("reviewer")!="THOR" or opening.get("stage")!="FINAL_MEDIA"
                or opening.get("critical_defects") is not False):
                raise ValueError("missing THOR opening review")
            scores=opening.get("scores")
            if (not isinstance(scores,dict) or set(scores)!=set(PEPPER_RUBRIC)
                or any(type(scores[k]) is not int or not 0<=scores[k]<=4 for k in PEPPER_RUBRIC)
                or sum(scores.values())<18):
                raise ValueError("THOR opening rubric <18/20")
            item["thor_final_review"]=fp
            item["thor_score"]=ts
            item["thor_opening_review"]={"fingerprint":fp,"reviewer":"THOR","stage":"FINAL_MEDIA","critical_defects":False,"scores":{k:scores[k] for k in PEPPER_RUBRIC}}
        native=normalize_native_payload(a)
        if native is not None:
            item.update(native_payload=native,pepper_review=fp,synthetic_media=True,synthetic_disclosure=native['synthetic_disclosure'])
            if native.get("experiment") is not None:item["thor_experiment_review"]=a["thor_experiment_review"]
        seen.add(fp)
        normalized.append(item)
    return normalized

def pepper_editorial_report(plan, now):
    day = (now.astimezone(IST).date() - timedelta(days=1)).isoformat()
    social = plan.get("previous_day_social") or {}
    channels = social.get("channels", {}) if social.get("day") == day else {}
    decisions = {}
    for channel in SOCIAL_CHANNELS:
        row = channels.get(channel, {})
        decision = row.get("editorial_decision") if row.get("state") in ("OBSERVED", "PARTIAL") else None
        decisions[channel] = decision or pepper_editorial_decision(channel, [])
    return {"day": day, "channels": decisions, "video_feedback":{ch:channels.get(ch,{}).get("video_feedback",{}) for ch in ("YouTube","Instagram")}, "publication_authorized": False,
            "scope": "Advisory only. A single post cannot establish retention, causality or a winning variant."}


def pepper_growth_campaign(plan, now):
    """Time-boxed R12 advisory overlay; existing sales workflow is unchanged."""
    day=now.astimezone(IST).date().isoformat()
    if not "2026-12-14" <= day <= "2026-12-20":
        return {"state":"INACTIVE","campaign_id":"r12-content-2026-12-14",
                "publication_authorized":False}
    social=plan.get("previous_day_social") or {}
    channels=social.get("channels") or {}
    coverage={}
    for channel in SOCIAL_CHANNELS:
        row=channels.get(channel) or {}
        coverage[channel]={"state":row.get("state","UNAVAILABLE"),
                           "observed_at":row.get("observed_at"),
                           "observed_checkpoints":row.get("observed_checkpoints"),
                           "same_slot_comparison":bool(row.get("comparison"))}
    requests=[
        ("Vision","Review FRIDAY native analytics; obtain missing Studio CTR and stayed-to-watch evidence."),
        ("Black Widow","Research comparable creators, learner questions and recent breakout formats; cite dated sources."),
        ("Doctor Strange","Select one incident-lab topic and one measurable editorial experiment."),
        ("Spider-Man","Prepare presenter-led narration, storyboard, thumbnail and cutdown plan."),
        ("Iron Man","Prepare reproducible local lab and verify commands and expected results."),
        ("THOR","Independently review actual final media and exact fingerprint; retain existing release gates."),
        ("Hawkeye","Prepare platform-specific distribution and reconcile delivery after owner approval."),
        ("Captain America","Prepare relevant community contributions and review genuine inbound questions."),
    ]
    return {"state":"ADVISORY_ACTIVE","campaign_id":"r12-content-2026-12-14",
            "owner":"Pepper Potts","executive_owner":"Nick Fury",
            "start_day":"2026-12-14","end_day":"2026-12-20","day":day,
            "objective":"Build a qualified technical audience through production engineering education.",
            "audience":"Beginner to intermediate cloud and DevOps engineers",
            "theme":"Why applications fail in production",
            "format":"Presenter-led reproducible incident labs and derivative short-form clips",
            "targets":{"flagship_videos":1,"shorts":6,"reels":6,"linkedin_educational_posts":3,
                       "combined_short_reel_views":3000,"new_youtube_subscribers":15,
                       "new_instagram_followers":20,"genuine_comments":15},
            "targets_are_experimental":True,
            "prior_day_native_checkpoint_coverage":{"day":social.get("day"),"channels":coverage},
            "work_requests":[{"owner":owner,"deliverable":deliverable,"state":"PROPOSED"}
                             for owner,deliverable in requests],
            "owner_tasks":["Prepare microphone, camera and local screen recording.",
                           "Record the verified incident lab after receiving the production package.",
                           "Review exact final media before authorizing publication."],
            "scope":"Advisory requests only; no dispatch, changes to existing sales plans, or public actions.",
            "publication_authorized":False,"send_authorized":False}


def pepper_runtime_report(table,plan,now):
    """Read-only continuity review from existing trusted records.
    
    Consumes preflight readiness, bounded queue inventory, verified approved
    assets, verified usage history, and fresh budget evidence; always fails
    closed when any required record is absent or stale, and never authorizes
    autonomous public submission.
    """
    day=now.astimezone(IST).date().isoformat()
    preflight={}
    try:
        row=table.get_item(Key={"pk":"nickfury#delivery#"+day+"#status"},ConsistentRead=True).get("Item",{})
        report=json.loads(row.get("data","{}"))
        observed=datetime.fromisoformat(report["observed_at"])
        if (report.get("day")==day and report.get("status")=="CHECKED"
            and observed.utcoffset() is not None and timedelta(0)<=now-observed<=timedelta(hours=6)
            and isinstance(report.get("channels"),dict)):
            preflight=report
    except (KeyError,ValueError,TypeError,AttributeError,ClientError):
        pass
    try:
        reviewed=channel_readiness(plan)["channels"]
    except (KeyError,ValueError,TypeError,AttributeError):
        reviewed={}
    queue=preflight.get("queue",{})
    queue_valid=False
    try:
        observed=datetime.fromisoformat(queue["observed_at"])
        queue_valid=(queue.get("state")=="OBSERVED" and observed.utcoffset() is not None
                     and timedelta(0)<=now-observed<=timedelta(hours=6)
                     and isinstance(queue.get("channels"),dict)
                     and set(queue["channels"])==set(PEPPER_TARGETS))
    except (KeyError,ValueError,TypeError,AttributeError):pass

    approved_assets=[]
    ledger_verified=False
    adata={}
    try:
        arow=table.get_item(Key={"pk":"nickfury#delivery#approved-assets-v1"},ConsistentRead=True).get("Item",{})
        adata=json.loads(arow.get("data","{}"))
        if adata.get("schema")==1 and adata.get("status")!="CHECKED" and isinstance(adata.get("assets"),list):
            approved_assets=validate_pepper_assets(adata["assets"])
            ledger_verified=True
    except (KeyError,ValueError,TypeError,AttributeError,ClientError):
        approved_assets=[];ledger_verified=False

    used_map=None
    used_verified=False
    try:
        urow=table.get_item(Key={"pk":"nickfury#delivery#used-assets-v1"},ConsistentRead=True).get("Item",{})
        udata=json.loads(urow.get("data","{}"))
        if (udata.get("schema")==1 and udata.get("kind")=="used_assets" and isinstance(udata.get("channels"),dict)
            and set(udata["channels"])==set(PEPPER_CHANNELS)
            and all(isinstance(udata["channels"][ch],list) and all(valid_hash(x) for x in udata["channels"][ch]) for ch in PEPPER_CHANNELS)):
            used_map={ch:set(udata["channels"][ch]) for ch in PEPPER_CHANNELS}
            used_verified=True
    except (KeyError,ValueError,TypeError,AttributeError,ClientError):
        pass
    if used_map is None and ledger_verified and isinstance(adata.get("used_fingerprints"),dict):
        try:
            uf=adata["used_fingerprints"]
            if set(uf)==set(PEPPER_CHANNELS) and all(isinstance(uf[ch],list) and all(valid_hash(x) for x in uf[ch]) for ch in PEPPER_CHANNELS):
                used_map={ch:set(uf[ch]) for ch in PEPPER_CHANNELS}
                used_verified=True
        except (KeyError,TypeError,ValueError):
            used_map=None;used_verified=False
    if used_verified:
        for offset in range(7):
            d=(now.astimezone(IST).date()-timedelta(days=offset)).isoformat()
            try:
                drow=table.get_item(Key={"pk":"nickfury#delivery#"+d+"#linkedin"},ConsistentRead=True).get("Item",{})
                drec=json.loads(drow.get("data","{}"))
                if (isinstance(drec,dict) and drec.get("channel")=="LinkedIn" and drec.get("target")==PEPPER_TARGETS["LinkedIn"]
                    and drec.get("status") in ("RESERVED","SUBMITTED","PUBLISHED","UNCERTAIN")):
                    for fld in ("draft_fingerprint","approved_asset_fingerprint"):
                        if valid_hash(drec.get(fld)):
                            used_map["LinkedIn"].add(drec[fld])
            except Exception:
                continue
        for ch in PEPPER_CHANNELS:
            try:
                rrow=table.get_item(Key={"pk":"nickfury#delivery#reserve#"+day+"#"+ch.lower()},ConsistentRead=True).get("Item",{})
                rrec=json.loads(rrow.get("data","{}"))
                if (isinstance(rrec,dict) and rrec.get("kind")=="slot_reservation" and rrec.get("channel")==ch
                    and rrec.get("day")==day and valid_hash(rrec.get("fingerprint"))):
                    used_map[ch].add(rrec["fingerprint"])
            except Exception:
                continue

    budget_verified=False
    try:
        brow=table.get_item(Key={"pk":"nickfury#delivery#budget-v1"},ConsistentRead=True).get("Item",{})
        bdata=json.loads(brow.get("data","{}"))
        obs=datetime.fromisoformat(bdata["observed_at"])
        if (bdata.get("schema")==1 and bdata.get("kind")=="budget_check" and type(bdata.get("budget_ok")) is bool
            and obs.utcoffset() is not None and timedelta(0)<=now-obs<=timedelta(hours=24)):
            budget_verified=bdata["budget_ok"]
    except (KeyError,ValueError,TypeError,AttributeError,ClientError):
        budget_verified=False

    states={}
    quotas={}
    details={}
    for ch,target in PEPPER_TARGETS.items():
        source=preflight.get("channels",{}).get(ch,{})
        if not isinstance(source,dict) or source.get("target")!=target:
            source={}
        connection=source.get("connection_status")
        token=source.get("token_status")
        connected=(source.get("connected") is True and connection=="active" and token in ("valid","expiring_soon"))
        health="HEALTHY" if connected else ("RECONNECT" if connection=="reconnect_required" or token=="expired" else "UNKNOWN")
        quota=source.get("remaining_monthly")
        quota=quota if type(quota) is int and quota>=0 else None
        quotas[ch]=quota
        technical=reviewed.get(ch,{}).get("technical_review","UNVERIFIED")
        approval=reviewed.get(ch,{}).get("approval","UNVERIFIED")
        inventory=queue.get("channels",{}).get(ch,{}) if queue_valid else {}
        valid=(isinstance(inventory,dict) and inventory.get("target")==target
               and all(type(inventory.get(k)) is int and 0<=inventory[k]<=100
                       for k in ("scheduled_7d","drafts","failed","uncertain","published")))
        if valid:
            next_at=inventory.get("next_scheduled")
            try:
                if next_at is not None:
                    at=datetime.fromisoformat(next_at)
                    if at.utcoffset() is None or at<=now:valid=False
                elif inventory["scheduled_7d"]!=0:valid=False
            except (TypeError,ValueError):valid=False
        if not valid:
            inventory={}
        ch_used=sorted(used_map[ch]) if used_verified else None
        ch_inv_complete=bool(valid and ledger_verified and used_verified)
        states[ch]={"connected":connected,"inventory_complete":ch_inv_complete,"uncertain":bool(inventory["uncertain"]) if valid else None,"next_scheduled":inventory.get("next_scheduled") if valid else None,"used_fingerprints":ch_used}
        unused_for_ch=[a for a in approved_assets if a["channel"]==ch and used_verified and a["fingerprint"] not in used_map[ch]] if ledger_verified else []
        buffer_days=len(unused_for_ch) if (ledger_verified and used_verified) else None
        final_media="NOT_REQUIRED" if ch=="LinkedIn" else (True if (ledger_verified and used_verified and any(a["kind"]=="video" for a in unused_for_ch)) else None)
        details[ch]={"connection":health,"remaining_monthly":quota,"technical_review":technical,
            "approval":approval,"approved_buffer_days":buffer_days,"work_requests":[],
            "provider_queue_state":"OBSERVED" if valid else "UNAVAILABLE",
            "scheduled_7d":inventory.get("scheduled_7d"),"next_scheduled":inventory.get("next_scheduled"),
            "drafts":inventory.get("drafts"),"failed":inventory.get("failed"),"uncertain":inventory.get("uncertain"),
            "final_media_verified":final_media,"_valid":valid,"_inventory":inventory,"_technical":technical,"_approval":approval}

    any_inventory_complete=ledger_verified and used_verified and any(states[ch]["inventory_complete"] for ch in PEPPER_CHANNELS)
    all_inventory_complete=ledger_verified and used_verified and all(states[ch]["inventory_complete"] for ch in PEPPER_CHANNELS)
    decisions={ch:pepper_policy(now,states,approved_assets,budget_ok=budget_verified,inventory_complete=any_inventory_complete,monthly_remaining=quotas[ch])[ch] for ch in PEPPER_CHANNELS}
    for ch in PEPPER_CHANNELS:
        d=details[ch];dec=decisions[ch];health=d["connection"];quota=d["remaining_monthly"]
        valid=d.pop("_valid");inventory=d.pop("_inventory");technical=d.pop("_technical");approval=d.pop("_approval")
        actions=[]
        if health=="RECONNECT":actions.append("RESTORE_CONNECTION")
        elif health=="UNKNOWN":actions.append("VERIFY_CONNECTION")
        if quota is None:actions.append("VERIFY_CAPACITY")
        elif quota==0:actions.append("PREPARE_ONLY_NO_CAPACITY")
        if not valid:
            actions.append("RECONCILE_QUEUE_AND_LEDGER")
        else:
            if inventory["uncertain"]:actions.append("RECONCILE_UNCERTAIN_DELIVERY")
            if inventory["scheduled_7d"]==0:actions.append("REFILL_EMPTY_PROVIDER_QUEUE")
            if not (ledger_verified and used_verified):actions.append("RECONCILE_APPROVED_ASSET_LEDGER")
        if dec.get("action") in ("PROPOSE_RESERVATION","BUFFERED"):
            production=dec["action"]
        elif technical=="REVISE":
            production="REVISE_TECHNICAL_CONTENT"
        elif technical!="PASS":
            production="PREPARE_REVIEWED_SCRIPT"
        elif ch!="LinkedIn" and d["final_media_verified"] is not True:
            production="BUILD_AND_REVIEW_FINAL_MEDIA"
        elif ch=="LinkedIn" and approval!="APPROVED":
            production="REQUEST_EXACT_OWNER_APPROVAL"
        else:
            production="RECONCILE_BEFORE_RESERVATION"
        actions.append(production)
        d["work_requests"]=actions
        d["policy"]=dec
    missing=[]
    if not ledger_verified:missing.append("approved asset ledger")
    if not used_verified:missing.append("usage ledger")
    if not all(details[ch]["provider_queue_state"]=="OBSERVED" for ch in PEPPER_CHANNELS):missing.append("native delivery reconciliation")
    if not budget_verified:missing.append("current budget evidence")
    dep="Explicit owner reservation/publication confirmation required; no auto-publishing." if not missing else "Missing: "+", ".join(missing)+"."
    return {"owner":"Pepper Potts","state":"READ_ONLY_REVIEW","observed_at":stamp(now),
            "preflight_observed_at":preflight.get("observed_at"),"channels":details,
            "budget_verified":budget_verified,"inventory_complete":all_inventory_complete,"publication_authorized":False,
            "provider_queue_observed":all(d["provider_queue_state"]=="OBSERVED" for d in details.values()),
            "approved_asset_ledger_verified":ledger_verified,
            "used_ledger_verified":used_verified,
            "approved_asset_count":len(approved_assets) if ledger_verified else None,
            "reservation_candidates":{ch:decisions[ch]["fingerprint"] for ch in PEPPER_CHANNELS if decisions[ch].get("action")=="PROPOSE_RESERVATION"},
            "scope":"Work requests only; no dispatch, reservation, content approval or public submission.",
            "editorial":pepper_editorial_report(plan,now),
            "next_dependency":dep,"growth_campaign":pepper_growth_campaign(plan,now)}


def schedule_observation(previous, now):
    """Observe the existing EventBridge cadence; never replay a missing slot.

    A tick proves manager observation, not worker completion or publication.
    Keep a bounded per-day ledger within the existing CAS-protected plan.
    """
    local = now.astimezone(IST)
    day = local.date().isoformat()
    expected = sorted([f"{minute//60:02d}:{minute%60:02d}"
                       for minute in range(390, 1201, 30)] + ["07:15"])
    old = previous if isinstance(previous, dict) and previous.get("day") == day else {}
    observed = {k: v for k, v in old.get("observed", {}).items()
                if k in expected and isinstance(v, str)}
    for slot in expected:
        due = datetime.fromisoformat(day + "T" + slot + ":00+05:30")
        if timedelta(0) <= local - due < timedelta(minutes=5):
            observed.setdefault(slot, stamp(local))
    missed = [slot for slot in expected if slot not in observed and
              local - datetime.fromisoformat(day + "T" + slot + ":00+05:30") >= timedelta(minutes=5)]
    return {"schema": 1, "day": day, "observed": observed,
            "missed_or_unobserved": missed, "expected_count": len(expected),
            "last_observed_at": max([stamp(local)] + list(observed.values())),
            "recovery": "RECONCILE_ONLY", "completion_verified": False}


def tick(table,legacy,now):
    day=now.astimezone(IST).date().isoformat()
    key=key_for(day)
    row=table.get_item(Key={"pk":key},ConsistentRead=True).get("Item",{})
    revision=int(row.get("rev",0))
    plan=json.loads(row["data"]) if row.get("data") else make_plan(now,load_snapshot(legacy))
    plan=advance(plan,now,revision_reader(plan,table))
    plan["schedule_observation"]=schedule_observation(plan.get("schedule_observation"),now)
    rev=plan.get("editorial_revision")
    if rev:
        tasks={t["stage"]:t for t in plan["tasks"]}
        if tasks["content"]["status"]=="COMPLETE":rev["state"]="REVIEWING"
        if tasks["quality"]["status"]=="COMPLETE":rev["state"]="REVIEWED"
        if tasks["content"]["status"] in ("BLOCKED","FAILED","EVIDENCE_REJECTED","STALE_HOLD") or (rev["state"]=="REVIEWING" and tasks["quality"]["status"] in ("BLOCKED","FAILED","EVIDENCE_REJECTED","STALE_HOLD")):rev["state"]="EXHAUSTED"
    try:plan["previous_day_social"]=social_strategy_evidence(table,day)
    except Exception:plan["previous_day_social"]=None
    try:plan["buyer_summary"]=buyer_summary(table,day)
    except Exception:plan["buyer_summary"]=None
    try:plan["pepper_marketing"]=pepper_runtime_report(table,plan,now)
    except Exception:plan["pepper_marketing"]={"owner":"Pepper Potts","state":"UNAVAILABLE","publication_authorized":False}
    item={"pk":key,"rev":revision+1,"data":json.dumps(plan,ensure_ascii=False),"expires":int(now.timestamp())+TTL}
    args={"Item":item,"ConditionExpression":"attribute_not_exists(pk)" if not row else "rev = :r"}
    if row:
        args["ExpressionAttributeValues"]={":r":revision}
    try:
        table.put_item(**args)
    except ClientError as exc:
        if exc.response["Error"]["Code"]=="ConditionalCheckFailedException":
            return {"status":"CONCURRENT_TICK","day":day}
        raise
    return {"status":"MANAGED","day":day,**plan["summary"],
            "missed_or_unobserved_ticks":len(plan["schedule_observation"]["missed_or_unobserved"])}

def api_reply(code,data):
    return {"statusCode":code,"headers":{"Content-Type":"application/json","Cache-Control":"no-store",
             "Access-Control-Allow-Origin":"https://shreyo-ghosh.github.io"},"body":json.dumps(data,ensure_ascii=False)}

def authorized(event):
    claims=event.get("requestContext",{}).get("authorizer",{}).get("jwt",{}).get("claims",{})
    user=claims.get("cognito:username")
    return (claims.get("token_use")=="id" and claims.get("email")=="admin@launchlayer.in"
            and str(claims.get("email_verified")).lower()=="true" and claims.get("aud")==os.environ["CLIENT_ID"]
            and claims.get("iss")==os.environ["ISSUER"] and isinstance(user,str)
            and user.lower().startswith("google_") and len(user)>7
            and isinstance(claims.get("sub"),str) and bool(claims["sub"]))

def provider_probe(client,body,now):
    routes={"commercial":("VISION_FUNCTION","vision_connection_probe",{"HubSpot","Calendly"}),
            "content":("SPIDERMAN_FUNCTION","spiderman_connection_probe",{"Gemini"})}
    if set(body)!={"action","group"} or not isinstance(body.get("group"),str) or body["group"] not in routes:
        return api_reply(400,{"error":"Unknown provider check"})
    env,action,expected=routes[body["group"]]
    try:
        result=client.invoke(FunctionName=os.environ[env],InvocationType="RequestResponse",Payload=json.dumps({"action":action,"day":now.date().isoformat()}).encode())
        if result.get("FunctionError") or result.get("StatusCode")!=200:
            raise ValueError("specialist check failed")
        raw=result["Payload"].read(16001)
        if len(raw)>16000:raise ValueError("oversized response")
        data=json.loads(raw)
        if data.get("status")!="PROBE" or set(data.get("checks",{}))!=expected:
            raise ValueError("unexpected specialist response")
        # Return only explicitly allowed fields. Never forward arbitrary provider text.
        safe={}
        for name,check in data["checks"].items():
            safe[name]={"state":check.get("state") if check.get("state") in ("VERIFIED","VERIFIED_METADATA","UNAVAILABLE","IDENTITY_MISMATCH","MODEL_NOT_CONFIRMED") else "UNAVAILABLE"}
            for k in ("deal_search_access","event_list_access","active_events_present","free_tier_guard"):
                if type(check.get(k)) is bool:safe[name][k]=check[k]
            for k in ("deal_count","http_status"):
                if type(check.get(k)) is int and 0<=check[k]<=1000000:safe[name][k]=check[k]
            if isinstance(check.get("reason"),str) and check["reason"] in ("ClientError","HTTPError","URLError","TimeoutError","ReadTimeoutError","ConnectTimeoutError","PermissionError","ValueError","KeyError","JSONDecodeError"):
                safe[name]["reason"]=check["reason"]
        return api_reply(200,{"status":"PROBE","observed_at":now.isoformat(),"checks":safe})
    except Exception:
        return api_reply(502,{"error":"Provider check unavailable; no automatic retry"})

def content_recovery_state(table,plan,day):
    # Only current failed content before any downstream result is eligible.
    tasks={t["stage"]:t for t in plan.get("tasks",[])}
    row=table.get_item(Key={"pk":"nickfury#result#"+day+"#content"},ConsistentRead=True).get("Item",{})
    raw=row.get("data")
    if not isinstance(raw,str) or len(raw)>8000:return {"state":"UNAVAILABLE"},None
    value=json.loads(raw)
    if not isinstance(value,dict) or value.get("assignment_id")!=day+":content" or value.get("producer")!="Spider-Man" or value.get("stage")!="content":return {"state":"UNAVAILABLE"},None
    repair=False
    if "recovery" in value:
        recovery=value["recovery"]
        old=recovery.get("previous_failure",{})
        repair=("validation_repair" not in value and value.get("status")=="BLOCKED" and value.get("failure_stage")=="draft_validation" and recovery.get("attempt")==1 and old.get("status")=="BLOCKED" and old.get("failure_stage")=="gemini_request" and old.get("http_status") in (403,503) and old.get("assignment_id")==day+":content" and old.get("producer")=="Spider-Man" and recovery.get("previous_sha256")==digest(old))
        if not repair:
            return {"state":"ATTEMPT_USED","result_status":value.get("status"),"http_status":value.get("http_status"),"previous_http_status":old.get("http_status"),"reason":str(value.get("reason",""))[:250]},None
    if tasks.get("content",{}).get("status")!="BLOCKED" or any(tasks.get(st,{}).get("status")=="COMPLETE" for st in ("quality","approval","publication")):
        return {"state":"NOT_ELIGIBLE"},None
    if value.get("status")!="BLOCKED" or row.get("status")!="BLOCKED" or (not repair and (value.get("failure_stage")!="gemini_request" or value.get("http_status") not in (403,503))) or "drafts" in value or "evidence" in value:
        return {"state":"NOT_ELIGIBLE"},None
    for stage in ("quality","approval","publication"):
        if read_result(table,day,stage) is not None:return {"state":"DOWNSTREAM_EXISTS"},None
    return {"state":"REPAIR_AVAILABLE" if repair else "RETRY_AVAILABLE","day":day,"http_status":value.get("http_status"),"failure_sha256":digest(value),"reason":str(value.get("reason",""))[:250]},raw

def request_content_recovery(table,client,body,now):
    day=now.date().isoformat()
    if set(body)!={"action","day","failure_sha256","confirm_free_tier"} or body.get("day")!=day or body.get("confirm_free_tier") is not True or not valid_hash(body.get("failure_sha256")):
        return api_reply(400,{"error":"Exact current-day failure and explicit free-tier confirmation required"})
    plan=json.loads(table.get_item(Key={"pk":key_for(day)},ConsistentRead=True).get("Item",{}).get("data","{}"))
    state,raw=content_recovery_state(table,plan,day)
    if state["state"] not in ("RETRY_AVAILABLE","REPAIR_AVAILABLE") or state["failure_sha256"]!=body["failure_sha256"]:
        return api_reply(409,{"error":"Failure changed or retry unavailable; refresh"})
    response=client.invoke(FunctionName=os.environ["SPIDERMAN_FUNCTION"],InvocationType="Event",
          Payload=json.dumps({"action":"spiderman_recover","day":day,"prior_failure":raw}).encode())
    if response.get("StatusCode")!=202:return api_reply(502,{"error":"Recovery submission unconfirmed"})
    return api_reply(202,{"status":"ACCEPTED","day":day,"message":"One controlled generation retry submitted. Refresh mission status; no publishing authorization."})

def native_sales_slot(now):
    """Resolve the scheduled IST slot even if the manager starts late."""
    local=now.astimezone(IST)
    for hh in (8,12,16,19):
        slot=local.replace(hour=hh,minute=0,second=0,microsecond=0)
        if timedelta(0)<=local-slot<=timedelta(minutes=5):
            return slot.strftime("%H:%M")
    return None

def invoke_hawkeye(client,payload):
    response=client.invoke(FunctionName=os.environ["HAWKEYE_FUNCTION"],InvocationType="RequestResponse",Payload=json.dumps(payload).encode())
    if response.get("FunctionError") or response.get("StatusCode")!=200:
        raise ValueError("hawkeye execution failed")
    raw=response["Payload"].read(65537)
    if len(raw)>65536:
        raise ValueError("oversized hawkeye response")
    return json.loads(raw)

def ingest_reviewed_native_action(client,body,now):
    """Owner-authenticated exact-reviewed native handoff. No provider writes."""
    if set(body)!={"action","assets","confirm"} or body.get("confirm") is not True:
        return api_reply(400,{"error":"Confirmed reviewed native assets required"})
    try:
        if not isinstance(body["assets"],list) or not 1<=len(body["assets"])<=2:
            raise ValueError("native pair size")
        assets=validate_pepper_assets(body["assets"])
        if any("native_payload" not in a for a in assets):
            raise ValueError("native payload required")
        if any(not now<datetime.fromisoformat(a["native_payload"]["publish_at"])<=now+timedelta(days=14) for a in assets):
            raise ValueError("future native slots required")
    except (ValueError,TypeError,KeyError):
        return api_reply(400,{"error":"Invalid reviewed native asset contract"})
    try:
        day=now.astimezone(IST).date().isoformat()
        out=invoke_hawkeye(client,{"action":"hawkeye_ingest_reviewed_native","day":day,"assets":assets,"assets_sha256":digest(assets)})
        if out.get("status") not in ("REGISTERED","ALREADY_REGISTERED"):
            return api_reply(409,{"error":"Native intake blocked; reconcile private media and review evidence","publication_authorized":False})
        return api_reply(200,{**out,"publication_authorized":False})
    except Exception:
        return api_reply(502,{"error":"Native intake unavailable; verify before retry","publication_authorized":False})

def sync_approved_assets_action(client,body,now):
    day=now.date().isoformat()
    if set(body)!={"action","assets","confirm"} or body.get("confirm") is not True:
        return api_reply(400,{"error":"Confirmed approved assets payload required"})
    try:
        normalized=validate_pepper_assets(body["assets"])
        if len(json.dumps(normalized,ensure_ascii=False).encode())>160000:
            raise ValueError("capacity")
    except (ValueError,TypeError):
        return api_reply(400,{"error":"Invalid approved assets schema"})
    try:
        res=invoke_hawkeye(client,{"action":"hawkeye_sync_approved_assets","day":day,"assets":normalized,"assets_sha256":digest(normalized)})
        if res.get("status")!="SYNCED":
            return api_reply(409,{"error":res.get("reason","Approved asset sync blocked")})
        return api_reply(200,{**res,"publication_authorized":False})
    except Exception:
        return api_reply(502,{"error":"Approved asset sync unavailable"})

def record_budget_action(client,body,now):
    day=now.date().isoformat()
    if set(body)!={"action","budget_ok","source","spend_note","observed_at","confirm"} or body.get("confirm") is not True or type(body.get("budget_ok")) is not bool:
        return api_reply(400,{"error":"Confirmed budget check payload required"})
    try:
        obs=datetime.fromisoformat(body["observed_at"])
        if obs.utcoffset() is None or not timedelta(0)<=now-obs<=timedelta(hours=24):
            raise ValueError("stale")
        source=body["source"].strip();spend_note=body["spend_note"].strip()
        if not 2<=len(source)<=120 or not 2<=len(spend_note)<=240:
            raise ValueError("length")
    except (ValueError,TypeError,AttributeError):
        return api_reply(400,{"error":"Invalid budget check fields"})
    try:
        res=invoke_hawkeye(client,{"action":"hawkeye_record_budget","day":day,"budget_ok":body["budget_ok"],"source":source,"spend_note":spend_note,"observed_at":obs.astimezone(IST).isoformat()})
        if res.get("status")!="RECORDED":
            return api_reply(409,{"error":res.get("reason","Budget check blocked")})
        return api_reply(200,{**res,"publication_authorized":False})
    except Exception:
        return api_reply(502,{"error":"Budget check recording unavailable"})

def reserve_asset_action(table,client,body,now):
    day=now.date().isoformat()
    if set(body)!={"action","day","channel","fingerprint","confirm"} or body.get("confirm") is not True or body.get("day")!=day or body.get("channel") not in PEPPER_CHANNELS or not valid_hash(body.get("fingerprint")):
        return api_reply(400,{"error":"Exact current-day channel, fingerprint and confirmation required"})
    row=table.get_item(Key={"pk":key_for(day)},ConsistentRead=True).get("Item",{})
    plan=json.loads(row.get("data","{}")) if row.get("data") else {"day":day,"tasks":[]}
    report=pepper_runtime_report(table,plan,now)
    pol=report["channels"][body["channel"]]["policy"]
    if pol.get("action")!="PROPOSE_RESERVATION" or pol.get("fingerprint")!=body["fingerprint"]:
        return api_reply(409,{"error":"Pepper policy does not propose reservation for this asset","policy":pol,"publication_authorized":False})
    try:
        res=invoke_hawkeye(client,{"action":"hawkeye_reserve_asset","day":day,"channel":body["channel"],"fingerprint":body["fingerprint"]})
        if res.get("status")!="RESERVED":
            return api_reply(409,{"error":res.get("reason","Asset reservation blocked"),"status":res.get("status"),"publication_authorized":False})
        return api_reply(200,{**res,"publication_authorized":False,"send_authorized":False})
    except Exception:
        return api_reply(502,{"error":"Asset reservation unavailable"})

def vision_summary(plan):
    task=next((t for t in plan.get("tasks",[]) if t.get("stage")=="attribution"),{})
    r=task.get("result",{});e=r.get("evidence",{});rep=r.get("report")
    if task.get("status")!="COMPLETE" or r.get("producer")!="Vision" or not isinstance(rep,dict) or digest(e)!=r.get("evidence_sha256") or digest(rep)!=e.get("report_reference"):
        return None
    cov=rep.get("coverage",{});cal=cov.get("Calendly",{});crm=cov.get("NativeCRM",cov.get("HubSpot",{}))
    return {"observed_at":rep.get("observed_at"),"calendar_state":cal.get("state"),"crm_state":crm.get("state"),
            "active_events":cal.get("active_events"),"matched_bookings":cal.get("matched_bookings"),
            "offer_bookings":cal.get("offer_bookings"),"offer_booking_breakdown":cal.get("offer_booking_breakdown"),
            "closed_won_deals":crm.get("closed_won_deals"),"matched_wins":crm.get("matched_wins"),
            "attributed_deal_value":crm.get("attributed_deal_value")}

def handler(event,context):
    import boto3
    now=datetime.now(IST)
    if "requestContext" in event:
        if not authorized(event):
            return api_reply(403,{"error":"Unauthorized account"})
        # Owner-only fixed recovery route plus read-only status and probes.
        if event["requestContext"].get("http",{}).get("method")!="POST":
            return api_reply(405,{"error":"Method not allowed"})
        try:
            body=json.loads(event.get("body") or "{}")
            if isinstance(body,dict) and body.get("action")=="nick_fury_provider_probe":
                from botocore.config import Config
                return provider_probe(boto3.client("lambda",config=Config(connect_timeout=2,read_timeout=10,retries={"total_max_attempts":1})),body,now)
            if isinstance(body,dict) and body.get("action")=="nick_fury_recover_content":
                from botocore.config import Config
                table=boto3.resource("dynamodb").Table(os.environ["WORKFLOW_TABLE"])
                return request_content_recovery(table,boto3.client("lambda",config=Config(connect_timeout=2,read_timeout=4,retries={"total_max_attempts":1})),body,now)
            if isinstance(body,dict) and body.get("action")=="nick_fury_editorial_revision":
                return revision_request(boto3.resource("dynamodb").Table(os.environ["WORKFLOW_TABLE"]),body,now)
            if isinstance(body,dict) and body.get("action") in ("nick_fury_approve_channel","nick_fury_publish_channel"):
                from botocore.config import Config
                return owner_channel_action(boto3.resource("dynamodb").Table(os.environ["WORKFLOW_TABLE"]),boto3.client("lambda",config=Config(connect_timeout=2,read_timeout=4,retries={"total_max_attempts":1})),body,now)
            if isinstance(body,dict) and body.get("action")=="nick_fury_ingest_reviewed_native":
                from botocore.config import Config
                return ingest_reviewed_native_action(boto3.client("lambda",config=Config(connect_timeout=2,read_timeout=25,retries={"total_max_attempts":1})),body,now)
            if isinstance(body,dict) and body.get("action")=="nick_fury_sync_approved_assets":
                from botocore.config import Config
                return sync_approved_assets_action(boto3.client("lambda",config=Config(connect_timeout=2,read_timeout=10,retries={"total_max_attempts":1})),body,now)
            if isinstance(body,dict) and body.get("action")=="nick_fury_record_budget_check":
                from botocore.config import Config
                return record_budget_action(boto3.client("lambda",config=Config(connect_timeout=2,read_timeout=10,retries={"total_max_attempts":1})),body,now)
            if isinstance(body,dict) and body.get("action")=="nick_fury_reserve_asset":
                from botocore.config import Config
                return reserve_asset_action(boto3.resource("dynamodb").Table(os.environ["WORKFLOW_TABLE"]),boto3.client("lambda",config=Config(connect_timeout=2,read_timeout=10,retries={"total_max_attempts":1})),body,now)
            if body!={"action":"nick_fury_status"}:
                return api_reply(400,{"error":"Read-only status route"})
            day=now.date().isoformat()
            table=boto3.resource("dynamodb").Table(os.environ["WORKFLOW_TABLE"])
            row=table.get_item(Key={"pk":key_for(day)},ConsistentRead=True).get("Item",{})
            if not row.get("data"):
                return api_reply(200,{"status":"NOT_RUN","day":day})
            plan=json.loads(row["data"])
            for kind in ("status","linkedin"):
                try:
                    delivery=table.get_item(Key={"pk":"nickfury#delivery#"+day+"#"+kind},ConsistentRead=True).get("Item",{})
                    if delivery.get("data"):
                        plan.setdefault("hawkeye",{})[kind]=json.loads(delivery["data"])
                except Exception:
                    pass
            try:
                buyer=table.get_item(Key={"pk":"nickfury#buyers#"+day+"#v2"},ConsistentRead=True).get("Item",{})
                if buyer.get("data"):
                    value=json.loads(buyer["data"])
                    if value.get("day")==day and value.get("producer")=="Black Widow" and isinstance(value.get("report"),dict) and value["report"].get("classifier")=="strict-procurement-v2" and digest(value["report"])==value.get("report_sha256"):
                        plan["buyer_discovery"]=value
            except Exception:
                pass
            plan["diagnostics"]=diagnostics(table,now)
            plan["editorial_calendar"]=editorial_calendar(now)
            plan["channel_readiness"]=channel_readiness(plan)
            plan["revision_readiness"]=revision_readiness(plan)
            try:plan["content_recovery"]=content_recovery_state(table,plan,day)[0]
            except Exception:plan["content_recovery"]={"state":"UNAVAILABLE"}
            plan["social_analytics"]=social_day(table,day)
            plan["previous_day_social"]=social_strategy_evidence(table,day)
            vs=vision_summary(plan)
            if vs is not None:
                plan["vision_summary"]=vs
            try:plan["pepper_marketing"]=pepper_runtime_report(table,plan,now)
            except Exception:plan["pepper_marketing"]={"owner":"Pepper Potts","state":"UNAVAILABLE","publication_authorized":False}
            return api_reply(200,{"status":"MANAGED","plan":plan})
        except Exception:
            return api_reply(502,{"error":"Nick Fury status unavailable"})
    if event!={"action":"nick_fury_tick"}:
        return {"status":"REJECTED"}
    db=boto3.resource("dynamodb")
    table=db.Table(os.environ["WORKFLOW_TABLE"])
    independent = dispatch_analytics(table, now, boto3.client)
    independent.update(dispatch_buyers(table, now, boto3.client))
    if independent:
        print(json.dumps({"day": now.date().isoformat(), **independent}))
    result=tick(table,db.Table(os.environ["LEGACY_TABLE"]),now)
    result.update(independent)
    dispatch={"research":("BLACK_WIDOW_FUNCTION","black_widow_research"),"strategy":("DOCTOR_STRANGE_FUNCTION","doctor_strange_strategy"),"content":("SPIDERMAN_FUNCTION","spiderman_content"),"quality":("IRON_MAN_FUNCTION","iron_man_quality")}
    stage=result.get("next_assignment")
    if result.get("status")=="MANAGED" and stage in dispatch:
        env,action=dispatch[stage]
        if os.environ.get(env):
            try:
                if read_result(table,result["day"],stage) is not None:
                    result[stage+"_dispatch"]="ALREADY_CLAIMED"
                else:
                    response=boto3.client("lambda").invoke(FunctionName=os.environ[env],InvocationType="Event",
                        Payload=json.dumps({"action":action,"day":result["day"]}).encode())
                    result[stage+"_dispatch"]="ACCEPTED" if response.get("StatusCode")==202 else "UNCONFIRMED"
            except Exception:
                result[stage+"_dispatch"]="FAILED"
    if result.get("status")=="MANAGED":
        try:
            dispatched=revision_dispatch(table,boto3.client("lambda"),result["day"])
            if dispatched:result["editorial_revision_dispatch"]=dispatched
        except Exception:result["editorial_revision_dispatch"]="FAILED"
    # Recover only a pre-model source failure, once, through existing dispatch.
    if result.get("status")=="MANAGED" and os.environ.get("IRON_MAN_FUNCTION") and stage!="quality":
        try:
            payload=quality_source_recovery_payload(table,result["day"])
            if payload:
                response=boto3.client("lambda").invoke(FunctionName=os.environ["IRON_MAN_FUNCTION"],InvocationType="Event",Payload=json.dumps(payload).encode())
                result["quality_source_recovery"]="ACCEPTED" if response.get("StatusCode")==202 else "UNCONFIRMED"
        except Exception:result["quality_source_recovery"]="FAILED"
    # Optional R4.2 runtime: only dispatch a fixed scheduled action. No owner
    # supplied by the event and no send flag. Deployment configuration owns enablement.
    sales_slot=native_sales_slot(now)
    if result.get("status")=="MANAGED" and os.environ.get("DAREDEVIL_FUNCTION") and sales_slot:
        try:
            response=boto3.client("lambda").invoke(FunctionName=os.environ["DAREDEVIL_FUNCTION"],InvocationType="Event",
                Payload=json.dumps({"action":"native_sales_tick","day":result["day"],"slot":sales_slot}).encode())
            result["daredevil_dispatch"]="ACCEPTED" if response.get("StatusCode")==202 else "UNCONFIRMED"
        except Exception:result["daredevil_dispatch"]="FAILED"
    # Engagement must not wait behind an unrelated blocked editorial assignment.
    if result.get("status")=="MANAGED" and os.environ.get("CAPTAIN_AMERICA_FUNCTION") and now.strftime("%H:%M")>="13:00":
        try:
            day=result["day"]
            row=table.get_item(Key={"pk":key_for(day)},ConsistentRead=True).get("Item",{})
            plan=json.loads(row.get("data","{}"))
            engagement=next((t for t in plan.get("tasks",[]) if t["stage"]=="engagement"),{})
            if engagement.get("status")=="ASSIGNED" and read_result(table,day,"engagement") is None:
                response=boto3.client("lambda").invoke(FunctionName=os.environ["CAPTAIN_AMERICA_FUNCTION"],InvocationType="Event",Payload=json.dumps({"action":"captain_america_engagement","day":day}).encode())
                result["engagement_dispatch"]="ACCEPTED" if response.get("StatusCode")==202 else "UNCONFIRMED"
        except Exception:
            result["engagement_dispatch"]="FAILED"
    # Attribution runs even when other editorial assignments remain blocked.
    if result.get("status")=="MANAGED" and os.environ.get("VISION_FUNCTION") and now.strftime("%H:%M")>="17:00":
        try:
            day=result["day"]
            row=table.get_item(Key={"pk":key_for(day)},ConsistentRead=True).get("Item",{})
            plan=json.loads(row.get("data","{}"))
            attribution=next((t for t in plan.get("tasks",[]) if t["stage"]=="attribution"),{})
            if attribution.get("status")=="ASSIGNED" and read_result(table,day,"attribution") is None:
                response=boto3.client("lambda").invoke(FunctionName=os.environ["VISION_FUNCTION"],InvocationType="Event",Payload=json.dumps({"action":"vision_attribution","day":day}).encode())
                result["attribution_dispatch"]="ACCEPTED" if response.get("StatusCode")==202 else "UNCONFIRMED"
        except Exception:
            result["attribution_dispatch"]="FAILED"
    # Independent read-only readiness check; the manager never invokes public submission.
    if result.get("status")=="MANAGED" and os.environ.get("HAWKEYE_FUNCTION") and now.strftime("%H:%M")>="10:00":
        try:
            day=result["day"]
            status=table.get_item(Key={"pk":"nickfury#delivery#"+day+"#status"},ConsistentRead=True).get("Item",{})
            delivery=table.get_item(Key={"pk":"nickfury#delivery#"+day+"#linkedin"},ConsistentRead=True).get("Item",{})
            yesterday=(now.astimezone(IST).date()-timedelta(days=1)).isoformat()
            prev_delivery=table.get_item(Key={"pk":"nickfury#delivery#"+yesterday+"#linkedin"},ConsistentRead=True).get("Item",{})
            action=None
            target_day=day
            # Keep provider preflight fresh without creating a new scheduler.
            stale=True
            try:
                checked=datetime.fromisoformat(json.loads(status.get("data","{}"))["observed_at"])
                stale=checked.utcoffset() is None or not timedelta(0)<=now-checked<timedelta(hours=6)
            except (KeyError,TypeError,ValueError):pass
            if delivery.get("status")=="SUBMITTED":
                action="hawkeye_reconcile"
            elif prev_delivery.get("status")=="SUBMITTED":
                action="hawkeye_reconcile"
                target_day=yesterday
            elif stale:
                action="hawkeye_preflight"
            if action:
                response=boto3.client("lambda").invoke(FunctionName=os.environ["HAWKEYE_FUNCTION"],InvocationType="Event",Payload=json.dumps({"action":action,"day":target_day}).encode())
                result["hawkeye_dispatch"]="ACCEPTED" if response.get("StatusCode")==202 else "UNCONFIRMED"
        except Exception:
            result["hawkeye_dispatch"]="FAILED"
    # Autonomous social reserve publisher & comment responder (default OFF).
    if result.get("status")=="MANAGED" and os.environ.get("AUTONOMY_ENABLED")=="true":
        if os.environ.get("AUTO_PUBLISH_ENABLED")=="true" and os.environ.get("HAWKEYE_FUNCTION"):
            try:
                resp=boto3.client("lambda").invoke(FunctionName=os.environ["HAWKEYE_FUNCTION"],InvocationType="Event",
                    Payload=json.dumps({"action":"hawkeye_auto_publish","day":result["day"]}).encode())
                result["hawkeye_auto_dispatch"]="ACCEPTED" if resp.get("StatusCode")==202 else "UNCONFIRMED"
            except Exception:
                result["hawkeye_auto_dispatch"]="FAILED"
        if os.environ.get("AUTO_COMMENT_ENABLED")=="true" and os.environ.get("CAPTAIN_AMERICA_FUNCTION"):
            try:
                resp=boto3.client("lambda").invoke(FunctionName=os.environ["CAPTAIN_AMERICA_FUNCTION"],InvocationType="Event",
                    Payload=json.dumps({"action":"captain_america_auto_respond","day":result["day"]}).encode())
                result["captain_auto_dispatch"]="ACCEPTED" if resp.get("StatusCode")==202 else "UNCONFIRMED"
            except Exception:
                result["captain_auto_dispatch"]="FAILED"
    print(json.dumps(result))
    return result

