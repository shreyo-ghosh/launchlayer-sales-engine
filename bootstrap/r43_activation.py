"""R4.3 operator package and live read-only preflight.
Never emits provider credentials, customer data, or Lambda environment values.
No AWS mutations; package output must be private and outside the repository.
"""
import argparse
import hashlib
import json
import os
import re
import sys
import zipfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
ACCOUNT="197517025619"
REGION="ap-south-1"
WORKFLOW="launchlayer-friday-next"
LEDGER="launchlayer-sales-dev-ledger"
FILES={name:"launchlayer-operations/"+name for name in ("native_sales_tick.py","daredevil.py","native_crm.py","gmail_eligibility.py","gmail_outbound.py","sales_signature.py")}
FILES["chat.py"]="friday-next/chat.py"
SLOTS=("08:00","12:00","16:00","19:00")
def package(out):
    out=out.expanduser().resolve()
    if ROOT in out.parents or out.exists():raise ValueError("new private output outside repo required")
    fd=os.open(out,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
    with os.fdopen(fd,"wb") as f,zipfile.ZipFile(f,"w",compression=zipfile.ZIP_DEFLATED) as z:
        for name,path in sorted(FILES.items()):
            raw=(ROOT/path).read_bytes()
            compile(raw,name,"exec")
            info=zipfile.ZipInfo(name,date_time=(2026,1,1,0,0,0))
            info.compress_type=zipfile.ZIP_DEFLATED;info.external_attr=0o600<<16
            z.writestr(info,raw)
    return {"state":"PACKAGED","files":len(FILES),"sha256":hashlib.sha256(out.read_bytes()).hexdigest()}
def preflight(session,owner,*,probe=False):
    if not re.fullmatch(r"user#[A-Za-z0-9_-]{1,128}",owner):raise ValueError("exact authenticated FRIDAY owner required")
    who=session.client("sts").get_caller_identity()
    if who["Account"]!=ACCOUNT or who["Arn"].endswith(":root"):raise PermissionError("existing non-root account operator required")
    db=session.resource("dynamodb")
    table=db.Table(WORKFLOW)
    row=table.get_item(Key={"pk":owner+"#crm-v1"},ConsistentRead=True).get("Item")
    counts=None
    if row:
        v=json.loads(row["data"])
        if v.get("schema")!=1 or any(not isinstance(v.get(k),dict) for k in ("companies","contacts","deals","activities")):raise ValueError("native CRM shape")
        counts={k:len(v[k]) for k in ("companies","contacts","deals","activities")}
    lc=session.client("lambda");iam=session.client("iam");ssm=session.client("ssm")
    result={"state":"OBSERVED","crm_counts":counts,"crm_migrated":row is not None,"lambda":{},"roles":{},"parameters":{},"mailbox_probe":"NOT_RUN"}
    for name in ("launchlayer-friday-next","launchlayer-nick-fury","launchlayer-vision","launchlayer-daredevil"):
        try:
            cfg=lc.get_function_configuration(FunctionName=name)
            env=cfg.get("Environment",{}).get("Variables",{})
            if name!="launchlayer-daredevil":
                checks={"state":cfg.get("State"),"last_update":cfg.get("LastUpdateStatus"),"expected_role":cfg.get("Role")==f"arn:aws:iam::{ACCOUNT}:role/{name}"}
                if name=="launchlayer-nick-fury":checks["dispatch_configured"]=env.get("DAREDEVIL_FUNCTION")=="launchlayer-daredevil"
                if name=="launchlayer-vision":checks["native_configured"]=env.get("NATIVE_CRM_MODE")=="true" and env.get("NATIVE_CRM_OWNER")==owner
                result["lambda"][name]=checks
            else:
                result["lambda"][name]={"state":cfg.get("State"),"handler_matches":cfg.get("Handler")=="native_sales_tick.handler","owner_matches":env.get("NATIVE_CRM_OWNER")==owner,"sending_enabled":env.get("NATIVE_SEND_ENABLED")=="true"}
        except lc.exceptions.ResourceNotFoundException:result["lambda"][name]={"state":"ABSENT"}
    for name in ("launchlayer-nick-fury","launchlayer-vision","launchlayer-daredevil"):
        try:iam.get_role(RoleName=name);result["roles"][name]="PRESENT"
        except iam.exceptions.NoSuchEntityException:result["roles"][name]="ABSENT"
    # Describe metadata only; do not print values, ARNs or key IDs.
    for name in ("/launchlayer/gmail/oauth","/launchlayer/gmail/send-oauth"):
        rows=ssm.describe_parameters(ParameterFilters=[{"Key":"Name","Option":"Equals","Values":[name]}],MaxResults=10)
        exact=[p for p in rows.get("Parameters",[]) if p.get("Name")==name]
        result["parameters"][name]={"state":"PRESENT" if len(exact)==1 else "ABSENT_OR_AMBIGUOUS","secure":len(exact)==1 and exact[0].get("Type")=="SecureString","default_key":len(exact)==1 and exact[0].get("KeyId") in (None,"alias/aws/ssm")}
    if probe:
        sys.path.insert(0,str(ROOT/"launchlayer-operations"))
        import gmail_eligibility as e
        try:
            mb=e.ReadMailbox(e.secure_json(ssm,e.READ_PARAMETER))
            mb.identity();result["mailbox_probe"]="VERIFIED_READONLY"
        except Exception as exc:result["mailbox_probe"]="HELD_"+type(exc).__name__
    result["send_authorized_by_preflight"]=False
    return result
def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("operation",choices=("package","preflight"));p.add_argument("--out",type=Path);p.add_argument("--owner");p.add_argument("--probe-mailbox",action="store_true")
    a=p.parse_args()
    try:
        if a.operation=="package":
            if not a.out:raise ValueError("output required")
            result=package(a.out)
        else:
            import boto3
            result=preflight(boto3.Session(region_name=REGION),a.owner or "",probe=a.probe_mailbox)
        print(json.dumps(result,indent=2))
    except Exception as exc:
        print(json.dumps({"state":"HELD","reason":type(exc).__name__}))
        raise SystemExit(1) from None
if __name__=="__main__":main()
