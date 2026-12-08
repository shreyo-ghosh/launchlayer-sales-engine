"""Shared private read-only operator boundary for R5. No provider writes."""
import argparse
import json
import os
from pathlib import Path
import re
import sys
from datetime import datetime, timezone
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"launchlayer-operations"))
sys.path.insert(0,str(ROOT/"friday-next"))
ACCOUNT="197517025619"
REGION="ap-south-1"
def connect(owner, session=None):
    if not isinstance(owner,str) or not re.fullmatch(r"user#[A-Za-z0-9_-]{1,128}",owner):
        raise ValueError("exact owner required")
    if session is None:
        import boto3
        session=boto3.Session(region_name=REGION)
    if session.region_name!=REGION: raise ValueError("Mumbai required")
    who=session.client("sts").get_caller_identity()
    if who["Account"]!=ACCOUNT or who["Arn"].endswith(":root"): raise PermissionError("non-root account operator required")
    import native_crm
    db=session.resource("dynamodb")
    table=db.Table("launchlayer-friday-next")
    crm=native_crm.CRM(table,owner)
    return session,table,crm
def parser(description):
    p=argparse.ArgumentParser(description=description)
    p.add_argument("--owner",required=True)
    p.add_argument("--private-output",type=Path,required=True)
    return p
def run_private(path, function):
    path=path.expanduser().resolve()
    if path==ROOT or ROOT in path.parents: raise ValueError("private output outside repo required")
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,"w",encoding="utf-8") as f:
        try:
            result=function()
            json.dump(result,f,ensure_ascii=False,indent=2)
            print(json.dumps({"state":result["state"],"private_report_written":True}))
        except Exception as exc:
            json.dump({"state":"HELD","reason":type(exc).__name__},f)
            raise SystemExit(1) from None
def now(): return datetime.now(timezone.utc)
