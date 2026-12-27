"""Code-only release: compare known source, save private versioned backup, CAS update.
No Lambda invocation, IAM, environment, schedule, credential, or ledger changes.
"""
import argparse
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import urllib.request
import zipfile
import boto3
from botocore.config import Config

ROOT=Path(__file__).resolve().parents[1]
ACCOUNT="197517025619"
REGION="ap-south-1"
BUCKET="launchlayer-sales-dev-"+ACCOUNT+"-"+REGION
MAPPING={"launchlayer-friday-next":"friday-next/chat.py",
    "launchlayer-nick-fury":"nick-fury/manager.py",
    "launchlayer-black-widow":"nick-fury/black_widow.py",
    "launchlayer-doctor-strange":"nick-fury/doctor_strange.py",
    "launchlayer-spiderman":"nick-fury/spiderman.py",
    "launchlayer-iron-man":"nick-fury/iron_man.py",
    "launchlayer-hawkeye":"nick-fury/hawkeye.py",
    "launchlayer-captain-america":"nick-fury/captain_america.py",
    "launchlayer-vision":"nick-fury/vision.py"}
MAX=5_000_000
HAWKEYE="launchlayer-hawkeye"
def archive_limit(name):
    return 12_000_000 if name==HAWKEYE else MAX

def hawkeye_runtime():
    root=ROOT/"nick-fury/dist/hawkeye-bundle"
    files={p.relative_to(root).as_posix():p.read_bytes() for p in root.rglob("*")
           if p.is_file() and p.relative_to(root).as_posix()!="hawkeye.py"}
    if not {"managed_review.py","final_media_review.py","cryptography/hazmat/bindings/_rust.abi3.so",
            "_cffi_backend.cpython-312-aarch64-linux-gnu.so"}<=files.keys():
        raise ValueError("build the reviewed arm64 Hawkeye bundle before release")
    for n,data in files.items():
        if n.endswith(".so") and (data[:6]!=b"\x7fELF\x02\x01" or data[18:20]!=b"\xb7\x00"):
            raise ValueError("expected arm64 ELF")
    return files
WORKER="launchlayer-daredevil"
from r43_activation import FILES as WORKER_FILES
FUNCTIONS=tuple(MAPPING)+(WORKER,)
def paths(name):
    return WORKER_FILES if name==WORKER else {Path(MAPPING[name]).name:MAPPING[name]}
def expected_handler(name):
    return "native_sales_tick.handler" if name==WORKER else Path(MAPPING[name]).stem+".handler"
def worker_review_only(c):
    env=c.get("Environment",{}).get("Variables",{})
    if c.get("Role")!=f"arn:aws:iam::{ACCOUNT}:role/{WORKER}" or env.get("NATIVE_SEND_ENABLED")!="false" or not re.fullmatch(r"user#[A-Za-z0-9_-]{1,128}",env.get("NATIVE_CRM_OWNER","")):
        raise ValueError("worker must retain exact review-only settings")
def package_sources(raw,name):
    if name==HAWKEYE:
        if len(raw)>archive_limit(name):raise ValueError("Hawkeye archive size")
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            if z.namelist()==["hawkeye.py"]:
                return {"hawkeye.py":source(raw,"hawkeye.py")}
            runtime=hawkeye_runtime()
            if len(z.namelist())!=len(runtime)+1 or set(z.namelist())!=set(runtime)|{"hawkeye.py"}:
                raise ValueError("unexpected Hawkeye layout")
            for n,data in runtime.items():
                if z.getinfo(n).file_size!=len(data) or z.read(n)!=data:
                    raise ValueError("Hawkeye runtime drift requires reviewed Terraform rollout")
            if z.getinfo("hawkeye.py").file_size>MAX:raise ValueError("handler size")
            return {"hawkeye.py":z.read("hawkeye.py")}
    if name!=WORKER:
        n=next(iter(paths(name)))
        return {n:source(raw,n)}
    if len(raw)>MAX:raise ValueError("archive size")
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        if len(z.namelist())!=len(WORKER_FILES) or set(z.namelist())!=set(WORKER_FILES):raise ValueError("worker package layout")
        if any(z.getinfo(n).file_size>MAX for n in WORKER_FILES):raise ValueError("worker member size")
        return {n:z.read(n) for n in WORKER_FILES}
def candidate_sources(name):
    return {n:(ROOT/p).read_bytes() for n,p in paths(name).items()}
def build_package(name,contents):
    if set(contents)!=set(paths(name)):raise ValueError("candidate package layout")
    if name==HAWKEYE:
        contents={**hawkeye_runtime(),**contents}
    elif name!=WORKER:
        n=next(iter(contents));return package(n,contents[n])
    out=io.BytesIO()
    with zipfile.ZipFile(out,"w",compression=zipfile.ZIP_DEFLATED) as z:
        for n,raw in sorted(contents.items()):
            if n.endswith(".py"):compile(raw,n,"exec")
            entry=zipfile.ZipInfo(n,date_time=(2026,1,1,0,0,0))
            entry.compress_type=zipfile.ZIP_DEFLATED;entry.external_attr=0o600<<16
            z.writestr(entry,raw)
    return out.getvalue()
def known_package(name,live):
    if name!=WORKER:
        n,p=next(iter(paths(name).items()));return known_source(p,live[n])
    revisions=git("log","-n","100","--format=%H","HEAD","--",*paths(name).values()).decode().splitlines()
    for rev in revisions:
        try:
            if {n:git("show",rev+":"+p) for n,p in paths(name).items()}==live:return True
        except subprocess.CalledProcessError:continue
    return False
# Owner-confirmed Phase 2 Terraform deployment baseline. Bump only after reviewed infrastructure apply.
# R12: exact analytics IAM readback passed in the owner-authorized AWS CLI session.
INFRA_BASELINE="c4e79be20f0f704c2ae49917e17b311526f4b7ee"
def sha(raw):return hashlib.sha256(raw).hexdigest()
def b64(raw):return base64.b64encode(hashlib.sha256(raw).digest()).decode()
def git(*args):return subprocess.check_output(["git","-C",str(ROOT),*args])
def current_main():
    return git("ls-remote","origin","refs/heads/main").decode().split()[0]
def settings(c):
    keys=("FunctionName","Runtime","Role","Handler","Timeout","MemorySize","Architectures","Environment","VpcConfig","Layers","EphemeralStorage","LoggingConfig","TracingConfig","KMSKeyArn","DeadLetterConfig","FileSystemConfigs","PackageType","SnapStart","Description")
    return {k:c.get(k) for k in keys}
def source(raw,name):
    if len(raw)>MAX:raise ValueError("archive size")
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        if z.namelist()!=[name] or z.getinfo(name).file_size>MAX:raise ValueError("unexpected package layout")
        return z.read(name)
def package(name,content):
    out=io.BytesIO()
    with zipfile.ZipFile(out,"w",compression=zipfile.ZIP_DEFLATED,compresslevel=9) as z:
        entry=zipfile.ZipInfo(name,date_time=(1980,1,1,0,0,0))
        entry.compress_type=zipfile.ZIP_DEFLATED;entry.external_attr=0o100644<<16
        z.writestr(entry,content)
    return out.getvalue()
def known_source(path,live):
    # Do not overwrite an untracked/manual code version. Bound history reads.
    revisions=git("log","-n","100","--format=%H","HEAD","--",path).decode().splitlines()
    for rev in revisions:
        try:
            if git("show",rev+":"+path)==live:return True
        except subprocess.CalledProcessError:continue
    return False
def download(fn,name):
    info=fn.get_function(FunctionName=name);c=info["Configuration"]
    if c.get("State")!="Active" or c.get("LastUpdateStatus")!="Successful" or c.get("PackageType")!="Zip" or c.get("Runtime")!="python3.12":raise ValueError("function not ready")
    if c.get("FunctionArn")!="arn:aws:lambda:"+REGION+":"+ACCOUNT+":function:"+name:raise ValueError("unexpected function ARN")
    if c.get("Handler")!=expected_handler(name):raise ValueError("unexpected handler")
    if name==HAWKEYE and c.get("Architectures")!=["arm64"]:raise ValueError("Hawkeye requires arm64")
    if name==WORKER:worker_review_only(c)
    # AWS-generated signed download URL: never log.
    with urllib.request.urlopen(info["Code"]["Location"],timeout=20) as response:raw=response.read(archive_limit(name)+1)
    if len(raw)>archive_limit(name) or b64(raw)!=c["CodeSha256"]:raise ValueError("live package checksum mismatch")
    return c,raw
def key(name,digest):return "avengers-releases/"+name+"/"+digest+".zip"
def save(s3,name,raw):
    digest=sha(raw)
    r=s3.put_object(Bucket=BUCKET,Key=key(name,digest),Body=raw,ServerSideEncryption="AES256",ExpectedBucketOwner=ACCOUNT,ContentType="application/zip")
    version=r.get("VersionId")
    if not version or version=="null":raise ValueError("versioned backup not confirmed")
    saved=s3.get_object(Bucket=BUCKET,Key=key(name,digest),VersionId=version,ExpectedBucketOwner=ACCOUNT)["Body"].read(archive_limit(name)+1)
    if saved!=raw:raise ValueError("backup checksum mismatch")
    return {"sha256":digest,"version_id":version}
def update(fn,name,before,raw):
    result=fn.update_function_code(FunctionName=name,RevisionId=before["RevisionId"],ZipFile=raw,Publish=False)
    if result["CodeSha256"]!=b64(raw):raise ValueError("update response checksum mismatch")
    fn.get_waiter("function_updated_v2").wait(FunctionName=name,WaiterConfig={"Delay":3,"MaxAttempts":30})
    after=fn.get_function_configuration(FunctionName=name)
    if after.get("State")!="Active" or after.get("LastUpdateStatus")!="Successful" or after.get("CodeSha256")!=b64(raw) or settings(before)!=settings(after):raise ValueError("post-release verification failed")
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--operation",choices=("verify","deploy","rollback"),default="verify")
    p.add_argument("--function",choices=FUNCTIONS);p.add_argument("--backup-sha256");p.add_argument("--backup-version");p.add_argument("--expected-live-sha256")
    a=p.parse_args()
    if a.operation=="rollback":
        if not a.function or not a.backup_version or a.backup_version=="null" or not all(re.fullmatch(r"[0-9a-f]{64}",x or "") for x in (a.backup_sha256,a.expected_live_sha256)):raise SystemExit("STOP: rollback requires exact function, backup digest/version, expected live digest")
    elif any((a.function,a.backup_sha256,a.backup_version,a.expected_live_sha256)):raise SystemExit("STOP: rollback inputs are rollback-only")
    commit=git("rev-parse","HEAD").decode().strip()
    if commit!=current_main():
        if a.operation=="rollback":raise SystemExit("STOP: rollback cannot run on superseded main revision")
        print("SKIP: superseded main revision");return
    if a.operation!="rollback" and git("diff","--name-only",INFRA_BASELINE,commit,"--","nick-fury","friday-next").decode().splitlines():
        paths=git("diff","--name-only",INFRA_BASELINE,commit,"--","nick-fury","friday-next").decode().splitlines()
        changed=[p for p in paths if p.endswith((".tf",".tf.json",".tfvars",".terraform.lock.hcl"))]
        if changed:
            print("STOP: infrastructure differs from approved deployed baseline:",", ".join(changed))
            raise SystemExit(1)
    session=boto3.Session(region_name=REGION)
    if session.client("sts").get_caller_identity()["Account"]!=ACCOUNT:raise SystemExit("STOP: wrong account")
    cfg=Config(retries={"total_max_attempts":1},connect_timeout=5,read_timeout=25)
    fn=session.client("lambda",config=cfg);s3=session.client("s3",config=cfg)
    if s3.get_bucket_versioning(Bucket=BUCKET,ExpectedBucketOwner=ACCOUNT).get("Status")!="Enabled":raise SystemExit("STOP: versioned backup required")
    block=s3.get_public_access_block(Bucket=BUCKET,ExpectedBucketOwner=ACCOUNT)["PublicAccessBlockConfiguration"]
    if not all(block.get(k) is True for k in ("BlockPublicAcls","IgnorePublicAcls","BlockPublicPolicy","RestrictPublicBuckets")):raise SystemExit("STOP: backup bucket not private")
    changes=[]
    try:
        for name in FUNCTIONS:
            if a.operation=="rollback" and name!=a.function:continue
            c,raw=download(fn,name)
            live=package_sources(raw,name);candidate=candidate_sources(name)
            if a.operation=="rollback":
                if sha(raw)!=a.expected_live_sha256:raise ValueError("rollback baseline mismatch")
                target=s3.get_object(Bucket=BUCKET,Key=key(name,a.backup_sha256),VersionId=a.backup_version,ExpectedBucketOwner=ACCOUNT)["Body"].read(archive_limit(name)+1)
                if sha(target)!=a.backup_sha256:raise ValueError("rollback target checksum")
                package_sources(target,name)
            else:
                if live==candidate and (name!=HAWKEYE or len(zipfile.ZipFile(io.BytesIO(raw)).namelist())>1):
                    print("UNCHANGED:",name);continue
                if not known_package(name,live):raise ValueError("untracked live source: "+name)
                target=build_package(name,candidate)
                if name==HAWKEYE and package_sources(target,name)!=candidate:raise ValueError("Hawkeye package mismatch")
            if raw!=target:changes.append((name,c,raw,target))
        print("PLAN:",json.dumps([{"function":n,"before":sha(raw),"candidate":sha(target)} for n,c,raw,target in changes]))
        if a.operation=="verify":
            print("PASS: code release preflight only; no changes");return
        # Save and verify every current package before making any update.
        backups={}
        for name,c,raw,target in changes:
            backups[name]=save(s3,name,raw)
            print("ROLLBACK_REFERENCE:",json.dumps({"function":name,**backups[name],"expected_live_after":sha(target)}),flush=True)
        if commit!=current_main():raise ValueError("main changed before release")
        for name,c,raw,target in changes:
            if commit!=current_main():raise ValueError("main changed during release")
            # RevisionId makes the update compare-and-swap, including concurrent config changes.
            update(fn,name,c,target)
            print("PASS: code checksum and runtime configuration verified:",name,flush=True)
        print("PASS: release completed; no invocations, IAM changes, emails or posts")
    except Exception as exc:
        # AWS and HTTP exceptions can contain signed URLs or secret-bearing config.
        print("STOP: release failed:",type(exc).__name__,"; review safe plan/rollback references. No automatic retry or rollback.")
        raise SystemExit(1) from None
if __name__=="__main__":main()
