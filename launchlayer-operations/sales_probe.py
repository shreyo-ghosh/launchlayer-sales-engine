"""Private read-only AWS credential check for Daredevil; no sending or CRM writes.
Run under a reviewed operator role with existing SSM permissions, not CI release role.
"""
import argparse
import json
from datetime import datetime,timezone
import gmail_eligibility as e
import gmail_outbound as o
def observe(ssm,request=o.request_json):
    checks={}
    try:
        mailbox=e.ReadMailbox(e.secure_json(ssm,e.READ_PARAMETER),request)
        mailbox.identity()
        checks["Gmail"]={"state":"VERIFIED","scope":"Exact gmail.readonly identity"}
    except Exception as exc:checks["Gmail"]={"state":"UNAVAILABLE","reason":type(exc).__name__}
    try:
        crm=e.CRMReader(e.secure_json(ssm,e.CRM_PARAMETER),request)
        info=crm.get("/account-info/v3/details")
        if e.hash_text(str(info.get("portalId","")))!=e.CRM_ID_HASH:raise PermissionError("wrong portal")
        data=crm.get("/crm/v3/objects/contacts?limit=1&properties=hs_object_id")
        if not isinstance(data.get("results"),list):raise ValueError("invalid contacts response")
        checks["HubSpot"]={"state":"VERIFIED","scope":"Exact portal and contact list read; no consent or write verification"}
    except Exception as exc:checks["HubSpot"]={"state":"UNAVAILABLE","reason":type(exc).__name__}
    return {"observed_at":datetime.now(timezone.utc).isoformat(),"checks":checks,"sending_enabled":False}
def main():
    p=argparse.ArgumentParser();p.add_argument("--output",required=True);a=p.parse_args()
    import boto3
    from botocore.config import Config
    s=boto3.Session(region_name="ap-south-1")
    if s.client("sts").get_caller_identity()["Account"]!="197517025619":raise SystemExit("Wrong AWS account")
    result=observe(s.client("ssm",config=Config(retries={"total_max_attempts":1},connect_timeout=3,read_timeout=5)))
    with open(a.output,"x",encoding="utf-8") as out:json.dump(result,out,indent=2)
    print(json.dumps(result,indent=2))
    if any(x["state"]!="VERIFIED" for x in result["checks"].values()):raise SystemExit(1)
if __name__=="__main__":main()
