"""Offline review of exact baseline and candidate worker packages. No AWS writes."""
import argparse,hashlib,io,json,sys,zipfile
from pathlib import Path
from r5_operator import ROOT,run_private
sys.path.insert(0,str(ROOT/"bootstrap"))
from r43_activation import FILES
LIMIT=5_000_000
def members(raw):
    if len(raw)>LIMIT:raise ValueError("archive bound")
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        if len(z.namelist())!=len(FILES) or set(z.namelist())!=set(FILES):raise ValueError("exact worker package required")
        if any(z.getinfo(n).file_size>LIMIT for n in FILES):raise ValueError("member bound")
        return {n:hashlib.sha256(z.read(n)).hexdigest() for n in sorted(FILES)}
def plan(baseline,candidate,expected):
    a,b=members(baseline),members(candidate)
    old=hashlib.sha256(baseline).hexdigest();new=hashlib.sha256(candidate).hexdigest()
    if old!=expected:raise ValueError("baseline digest mismatch")
    desired={n:hashlib.sha256((ROOT/p).read_bytes()).hexdigest() for n,p in FILES.items()}
    if b!=desired:raise ValueError("candidate does not match checkout")
    return {"state":"REVIEW_REQUIRED","baseline_sha256":old,"candidate_sha256":new,"changed_members":[n for n in a if a[n]!=b[n]],"member_sha256":b,"deployment_authorized":False,"requires":["live code and configuration readback","private versioned rollback archive","exact owner review","separate scoped release role acceptance","post-update verification"],"writes":0}
def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--baseline",type=Path,required=True);p.add_argument("--candidate",type=Path,required=True);p.add_argument("--baseline-sha256",required=True);p.add_argument("--private-output",type=Path,required=True);a=p.parse_args()
    def read(path):
        path=path.resolve()
        if ROOT in path.parents or path.stat().st_size>LIMIT:raise ValueError("private bounded package required")
        return path.read_bytes()
    run_private(a.private_output,lambda:plan(read(a.baseline),read(a.candidate),a.baseline_sha256))
if __name__=="__main__":main()
