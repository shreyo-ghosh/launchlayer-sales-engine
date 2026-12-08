"""Independent read-only verification of all mapped production Lambda source packages.
Called after CI/CD deploy; never invokes functions or reads provider/ledger data.
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"bootstrap"))
import avengers_cd as cd
import boto3
from botocore.config import Config

def verify(client,release):
    checks=[]
    for name in cd.FUNCTIONS:
        config,raw=cd.download(client,name)
        expected=cd.candidate_sources(name)
        if cd.package_sources(raw,name)!=expected:raise ValueError("source mismatch: "+name)
        source_hash=cd.sha(json.dumps({n:cd.sha(raw) for n,raw in expected.items()},sort_keys=True).encode()) if name==cd.WORKER else cd.sha(next(iter(expected.values())))
        checks.append({"function":name,"source_sha256":source_hash,"package_sha256":cd.sha(raw),"runtime":"python3.12","state":"VERIFIED"})
    return {"release":release,"deployment_gate":"PASS","functions":checks,"production_gate":"UNVERIFIED","business_gate":"UNVERIFIED","scope":"Actual Lambda package reads; no invocation or business acceptance"}
def main():
    p=argparse.ArgumentParser();p.add_argument("--release",required=True);p.add_argument("--output",required=True);a=p.parse_args()
    if a.release!=cd.git("rev-parse","HEAD").decode().strip() or a.release!=cd.current_main():raise SystemExit("Superseded or mismatched release")
    s=boto3.Session(region_name=cd.REGION)
    if s.client("sts").get_caller_identity()["Account"]!=cd.ACCOUNT:raise SystemExit("Wrong account")
    try:report=verify(s.client("lambda",config=Config(retries={"total_max_attempts":1},connect_timeout=5,read_timeout=25)),a.release)
    except Exception as exc:raise SystemExit("Deployment verification failed: "+type(exc).__name__)
    if a.release!=cd.current_main():raise SystemExit("Superseded release")
    Path(a.output).write_text(json.dumps(report,indent=2)+"\n")
    print(json.dumps(report,indent=2))
if __name__=="__main__":main()
