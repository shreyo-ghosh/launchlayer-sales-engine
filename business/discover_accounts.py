"""Read-only account discovery from owner-verified public boards and native CRM.
Hiring is a fit hypothesis, not a procurement request or consent.
"""
import json
import re
from datetime import timedelta
from urllib.request import Request, build_opener, HTTPRedirectHandler
from pathlib import Path
from discovery import rank
from contracts import aware
from r5_operator import connect, parser, run_private, now, ROOT

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): return None
ROLE=re.compile(r"\b(?:devops|sre|site reliability|platform engineer|cloud engineer|infrastructure engineer|finops|kubernetes)\b",re.I)
DOMAIN=re.compile(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?\.[a-z]{2,63}")
TOKEN=re.compile(r"[A-Za-z0-9_-]{1,80}")
def get_board(token):
    if not TOKEN.fullmatch(token): raise ValueError("board token")
    url="https://boards-api.greenhouse.io/v1/boards/"+token+"/jobs"
    with build_opener(NoRedirect()).open(Request(url,headers={"Accept":"application/json","User-Agent":"LaunchLayer research review"}),timeout=8) as r:
        data=r.read(1_000_001)
    if len(data)>1_000_000: raise ValueError("bounded response")
    return json.loads(data)
def collect(targets, at, fetch=get_board):
    if not isinstance(targets,list) or len(targets)>10: raise ValueError("max ten verified boards")
    current=aware(at); candidates=[]; coverage={}
    for t in targets:
        if set(t)!={"domain","board_token","owner_verified"} or t["owner_verified"] is not True: raise ValueError("verified board mapping required")
        domain=t["domain"]; token=t["board_token"]
        if not isinstance(domain,str) or not DOMAIN.fullmatch(domain) or ".." in domain or not isinstance(token,str) or not TOKEN.fullmatch(token) or domain in coverage: raise ValueError("board mapping")
        try:
            response=fetch(token)
            jobs=response["jobs"]
            if not isinstance(jobs,list) or len(jobs)>2000: raise ValueError("jobs")
            total=response.get("meta",{}).get("total")
            coverage[domain]="OBSERVED" if type(total) is int and total==len(jobs) else "PARTIAL"
            for j in jobs[:2000]:
                title=j.get("title","")
                if not isinstance(title,str) or not ROLE.search(title): continue
                # Job updates are not buying intent. Do not retain descriptions or contact data.
                if j.get("internal_job_id") is None or type(j.get("id")) is not int: continue
                try: updated=aware(j["updated_at"])
                except (ValueError,KeyError,TypeError): continue
                if not timedelta(0)<=current-updated<=timedelta(days=45): continue
                candidates.append(dict(domain=domain,source_url="https://boards-api.greenhouse.io/v1/boards/"+token+"/jobs/"+str(j["id"]),observed_at=at,intent_kind="FIT_HYPOTHESIS",fit=25,intent=5,recency=15 if current-updated<=timedelta(days=7) else 5,value=0,access=0))
        except Exception: coverage[domain]="UNAVAILABLE"
    return {"state":"OBSERVED" if coverage and all(x=="OBSERVED" for x in coverage.values()) else "PARTIAL" if any(x in ("OBSERVED","PARTIAL") for x in coverage.values()) else "NOT_OBSERVED" if not coverage else "UNAVAILABLE","coverage":coverage,"candidates":rank(candidates,at),"scope":"Employment signal only; no confirmed procurement, permission, or budget"}
def account_queue(data):
    out=[]
    for cid,c in data["companies"].items():
        contacts=[(k,x) for k,x in data["contacts"].items() if x["company_id"]==cid]
        ids={k for k,x in contacts}
        acts=[x for x in data["activities"].values() if x["contact_id"] in ids]
        inbound=sum(x["direction"]=="INBOUND" for x in acts); outbound=sum(x["direction"]=="OUTBOUND" for x in acts)
        deals=[x for x in data["deals"].values() if x.get("company_id")==cid]
        out.append({"company":c["name"],"domain":c["domain"],"contacts":len(contacts),"outbound":outbound,"inbound":inbound,
                    "next_action":"REVIEW_INBOUND" if inbound else "RECONCILE_EXISTING_THREAD" if outbound else "RESEARCH_ACCOUNT_FIT",
                    "send_authorized":False})
    return sorted(out,key=lambda x:(-x["inbound"],-x["outbound"],x["domain"]))
def buyer_queue(report):
    if report is None:return {"state":"NOT_OBSERVED","candidate_count":None,"items":[]}
    coverage=report.get("coverage",{})
    complete=bool(coverage) and all(x=="OK" for x in coverage.values()) and report.get("procurement_coverage")=="OBSERVED"
    items=[]
    for key,action in (("candidates","VERIFY_PUBLIC_REQUEST"),("procurement_candidates","VERIFY_TENDER_ELIGIBILITY")):
        for row in report.get(key,[])[:20]:
            items.append({"reference":row["reference"],"url":row["url"],"topic":row["topic"],"posted":row["posted"],"next_action":action,"send_authorized":False})
    return {"state":"OBSERVED" if complete else "PARTIAL","candidate_count":len(items) if complete else None,"items":items,"scope":"Bounded public requests only; not qualified leads"}
def main():
    p=parser(__doc__);p.add_argument("--boards",type=Path);p.add_argument("--refresh-public-requests",action="store_true");a=p.parse_args()
    def report():
        _,table,crm=connect(a.owner)
        data,rev=crm.read()
        if not rev:return {"state":"NOT_MIGRATED"}
        targets=[]
        if a.boards:
            path=a.boards.resolve()
            if ROOT in path.parents or path.stat().st_size>16000: raise ValueError("private board input")
            targets=json.loads(path.read_text())
        at=now()
        try:
            if a.refresh_public_requests:
                import sys
                sys.path.insert(0,str(ROOT/"nick-fury"))
                import black_widow as bw
                report=bw.discover_buyers(at,procurement=bw.fts_releases)
            else:
                import native_sales_tick as tick
                import gmail_outbound as o
                report=tick.discovery(table,at.astimezone(o.IST).date().isoformat(),at)
            requests=buyer_queue(report)
        except Exception:requests={"state":"HELD","candidate_count":None,"items":[]}
        return {"state":"OBSERVED","accounts":account_queue(data),"public_board_signals":collect(targets,at.isoformat()),"public_requests":requests,"send_authorized":False}
    run_private(a.private_output,report)
if __name__=="__main__":main()
