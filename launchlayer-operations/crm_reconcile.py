"""Read-only exact prospect reconciliation; no CRM mutation, no consent inference.
Input and results remain local to the authorized operator; do not commit them.
"""
import argparse
import json
import re
from datetime import datetime,timezone
from urllib.parse import urlencode
from pathlib import Path
import gmail_eligibility as e
import gmail_outbound as o

def reconcile(crm,email,domain):
    email=e.address(email)
    if domain!=email.rsplit("@",1)[1] or not re.fullmatch(r"[a-z0-9.-]{3,253}",domain):raise ValueError("exact domain required")
    if e.hash_text(str(crm.get("/account-info/v3/details").get("portalId","")))!=e.CRM_ID_HASH:raise PermissionError("wrong portal")
    def search(kind,field,value):
        data=crm.request(e.CRM+"/crm/v3/objects/"+kind+"/search",dict(crm.headers,**{"Content-Type":"application/json"}),json.dumps({"filterGroups":[{"filters":[{"propertyName":field,"operator":"EQ","value":value}]}],"limit":2,"properties":[field]}).encode())
        rows=data.get("results")
        if not isinstance(rows,list) or type(data.get("total")) is not int or data["total"]!=len(rows) or data.get("paging",{}).get("next") or len(rows)>1:raise ValueError("ambiguous/incomplete CRM match")
        if not rows:return None
        row=rows[0]
        if row.get("properties",{}).get(field,"").lower()!=value or not re.fullmatch(r"[1-9][0-9]{0,18}",str(row.get("id",""))):raise ValueError("provider match invalid")
        return str(row["id"])
    contact=search("contacts","email",email);company=search("companies","domain",domain)
    return {"observed_at":datetime.now(timezone.utc).isoformat(),"contact_id":contact,"company_id":company,"state":"REVIEW_REQUIRED","write_authorized":False,"outreach_eligible":False,"scope":"Exact provider matches only; association, permission and consent not established"}
def main():
    p=argparse.ArgumentParser();p.add_argument("--input",type=Path,required=True);p.add_argument("--output",required=True);a=p.parse_args()
    import boto3
    s=boto3.Session(region_name="ap-south-1")
    if s.client("sts").get_caller_identity()["Account"]!="197517025619":raise SystemExit("Wrong AWS account")
    if a.input.stat().st_size>4096:raise SystemExit("Input too large")
    value=json.loads(a.input.read_text())
    if set(value)!={"email","domain"}:raise SystemExit("Exact private prospect input required")
    result=reconcile(e.CRMReader(e.secure_json(s.client("ssm"),e.CRM_PARAMETER)),value["email"],value["domain"])
    import os
    with os.fdopen(os.open(a.output,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),"w") as out:json.dump(result,out,indent=2)
    print("Private reconciliation result written; no CRM write or outreach authorized.")
if __name__=="__main__":main()
