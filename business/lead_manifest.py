"""Convert bounded private account observations to exact FRIDAY registry candidates.
Explicit owner preview/commit in FRIDAY remains required.
"""
import argparse,json,re
from contracts import aware
from datetime import timedelta
from pathlib import Path
from r5_operator import ROOT,run_private
def manifest(report,mappings=None,at=None):
    if report.get("state")!="OBSERVED":raise ValueError("account report unavailable")
    board=report.get("public_board_signals",{})
    rows=[]
    for raw in board.get("candidates",[])[:50] if board.get("state") in ("OBSERVED","PARTIAL") else []:
        if raw.get("intent_kind")!="FIT_HYPOTHESIS" or raw.get("permission")!="UNKNOWN":raise ValueError("board provenance")
        rows.append({k:raw[k] for k in ("domain","source_url","observed_at","intent_kind","score","next_action")})
    if mappings is not None:
        if at is None or not isinstance(mappings,list) or len(mappings)>20:raise ValueError("bounded owner mappings")
        current=aware(at)
        public=report.get("public_requests",{})
        if public.get("state") not in ("OBSERVED","PARTIAL"):raise ValueError("public evidence unavailable")
        candidates={x["url"]:x for x in public.get("items",[])}
        used=set()
        for m in mappings:
            if set(m)!={"source_url","domain","owner_verified","verified_at"} or m["owner_verified"] is not True:raise ValueError("explicit company evidence review")
            url=m["source_url"];dom=m["domain"]
            if not isinstance(dom,str) or not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?\.[a-z]{2,63}",dom) or ".." in dom or url in used:raise ValueError("domain or duplicate mapping")
            row=candidates.get(url)
            if not row or not timedelta(0)<=current-aware(m["verified_at"])<=timedelta(days=1) or not timedelta(0)<=current-aware(row["posted"])<=timedelta(days=7):raise ValueError("fresh source and owner verification required")
            action=row["next_action"]
            if action=="VERIFY_PUBLIC_REQUEST":
                valid=re.fullmatch(r"https://news\.ycombinator\.com/item\?id=[0-9]{1,12}",url)
            elif action=="VERIFY_TENDER_ELIGIBILITY":
                valid=re.fullmatch(r"https://www\.find-tender\.service\.gov\.uk/Notice/[0-9]{6}-[0-9]{4}",url)
            else:valid=False
            if not valid:raise ValueError("source identity")
            rows.append({"domain":dom,"source_url":url,"observed_at":m["verified_at"],"intent_kind":"EXPLICIT_REQUEST","score":55,"next_action":action})
            used.add(url)
    if len(rows)>50:raise ValueError("batch limit")
    return rows
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--report",type=Path,required=True);p.add_argument("--private-output",type=Path,required=True);p.add_argument("--verified-mappings",type=Path);a=p.parse_args()
    path=a.report.resolve()
    if ROOT in path.parents or path.stat().st_size>250000:raise ValueError("private report required")
    mappings=None
    if a.verified_mappings:
        mp=a.verified_mappings.resolve()
        if ROOT in mp.parents or mp.stat().st_size>16000:raise ValueError("private mapping file required")
        mappings=json.loads(mp.read_text())
    from r5_operator import now
    # Wrapper preserves private report, not an implicit owner write.
    run_private(a.private_output,lambda:{"state":"PREVIEW","leads":manifest(json.loads(path.read_text()),mappings,now().isoformat()),"permission_inferred":False})
if __name__=="__main__":main()
