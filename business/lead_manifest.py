"""Convert bounded private account observations to exact FRIDAY registry candidates.
Explicit owner preview/commit in FRIDAY remains required.
"""
import argparse,json
from pathlib import Path
from r5_operator import ROOT,run_private
def manifest(report):
    if report.get("state")!="OBSERVED":raise ValueError("account report unavailable")
    board=report.get("public_board_signals",{})
    if board.get("state") not in ("OBSERVED","PARTIAL"):return []
    rows=[]
    for raw in board.get("candidates",[])[:50]:
        if raw.get("intent_kind")!="FIT_HYPOTHESIS" or raw.get("permission")!="UNKNOWN":raise ValueError("board provenance")
        rows.append({k:raw[k] for k in ("domain","source_url","observed_at","intent_kind","score","next_action")})
    return rows
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--report",type=Path,required=True);p.add_argument("--private-output",type=Path,required=True);a=p.parse_args()
    path=a.report.resolve()
    if ROOT in path.parents or path.stat().st_size>250000:raise ValueError("private report required")
    # Wrapper preserves private report, not an implicit owner write.
    run_private(a.private_output,lambda:{"state":"PREVIEW","leads":manifest(json.loads(path.read_text())),"permission_inferred":False})
if __name__=="__main__":main()
