"""R5 operator-only controlled worker release preview.
No AWS mutations; never emits signed URLs, environment values or credentials.
"""
import argparse,base64,hashlib,json,os,subprocess,sys
from pathlib import Path
from urllib.request import Request,build_opener,HTTPRedirectHandler
from r5_operator import ROOT,connect,run_private
from worker_release_plan import members,LIMIT
sys.path.insert(0,str(ROOT/"bootstrap"))
from r43_activation import FILES
FUNCTION="launchlayer-daredevil"
ACCOUNT="197517025619"
REGION="ap-south-1"
class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None
def digest(raw):return hashlib.sha256(raw).hexdigest()
def config_digest(c):
    fields=("FunctionName","FunctionArn","Runtime","Role","Handler","Timeout","MemorySize","Architectures","Environment","VpcConfig","Layers","EphemeralStorage","LoggingConfig","TracingConfig","KMSKeyArn","DeadLetterConfig","FileSystemConfigs","PackageType","SnapStart","Description")
    return digest(json.dumps({k:c.get(k) for k in fields},sort_keys=True,separators=(",",":")).encode())
def validate_config(c,owner):
    expected={"FunctionArn":f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:{FUNCTION}","FunctionName":FUNCTION,"State":"Active","LastUpdateStatus":"Successful","Runtime":"python3.12","PackageType":"Zip","Handler":"native_sales_tick.handler","Role":f"arn:aws:iam::{ACCOUNT}:role/{FUNCTION}"}
    if any(c.get(k)!=v for k,v in expected.items()) or not c.get("RevisionId"):raise ValueError("worker config")
    env=c.get("Environment",{}).get("Variables",{})
    if env.get("NATIVE_CRM_OWNER")!=owner or env.get("NATIVE_SEND_ENABLED")!="false":raise PermissionError("review-only owner required")
def private_archive(path,raw):
    path=path.expanduser().resolve()
    if ROOT in path.parents or path==ROOT:raise ValueError("private path")
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,"wb") as f:
        f.write(raw);f.flush();os.fsync(f.fileno())
    if path.read_bytes()!=raw:raise ValueError("backup readback")
def preview(session,owner,baseline_commit,candidate_path,backup_path):
    import re
    if not re.fullmatch(r"[a-f0-9]{40}",baseline_commit):raise ValueError("exact baseline commit")
    head=subprocess.check_output(["git","-C",str(ROOT),"rev-parse","HEAD"],text=True).strip()
    if subprocess.check_output(["git","-C",str(ROOT),"status","--porcelain"],text=True).strip():raise ValueError("clean checkout required")
    baseline={}
    for n,p in FILES.items():
        baseline[n]=digest(subprocess.check_output(["git","-C",str(ROOT),"show",baseline_commit+":"+p]))
    candidate_path=candidate_path.resolve()
    if ROOT in candidate_path.parents or candidate_path.stat().st_size>LIMIT:raise ValueError("private bounded candidate")
    candidate=candidate_path.read_bytes();desired={n:digest((ROOT/p).read_bytes()) for n,p in FILES.items()}
    if members(candidate)!=desired:raise ValueError("candidate source differs from checkout")
    fn=session.client("lambda")
    live=fn.get_function(FunctionName=FUNCTION);c=live["Configuration"]
    validate_config(c,owner)
    with build_opener(NoRedirect()).open(Request(live["Code"]["Location"]),timeout=20) as r:raw=r.read(LIMIT+1)
    if len(raw)>LIMIT or base64.b64encode(hashlib.sha256(raw).digest()).decode()!=c["CodeSha256"] or members(raw)!=baseline:raise ValueError("live archive differs from reviewed baseline")
    cfg=fn.get_function_configuration(FunctionName=FUNCTION)
    validate_config(cfg,owner)
    if cfg["RevisionId"]!=c["RevisionId"] or cfg["CodeSha256"]!=c["CodeSha256"] or config_digest(cfg)!=config_digest(c):raise ValueError("concurrent change")
    private_archive(backup_path,raw)
    plan={"function":FUNCTION,"baseline_commit":baseline_commit,"candidate_commit":head,"live_revision":c["RevisionId"],"configuration_sha256":config_digest(c),"live_zip_sha256":digest(raw),"candidate_zip_sha256":digest(candidate),"changed_members":[n for n in desired if desired[n]!=baseline[n]],"review_only":True}
    return {"state":"REVIEW_REQUIRED","plan":plan,"plan_sha256":digest(json.dumps(plan,sort_keys=True,separators=(",",":")).encode()),"local_backup_verified":True,"versioned_remote_backup_verified":False,"deployment_authorized":False,"writes_to_aws":0}
def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--owner",required=True);p.add_argument("--baseline-commit",required=True)
    p.add_argument("--candidate",type=Path,required=True);p.add_argument("--private-backup",type=Path,required=True);p.add_argument("--private-output",type=Path,required=True);a=p.parse_args()
    def report():
        session,_,_=connect(a.owner)
        return preview(session,a.owner,a.baseline_commit,a.candidate,a.private_backup)
    run_private(a.private_output,report)
if __name__=="__main__":main()
