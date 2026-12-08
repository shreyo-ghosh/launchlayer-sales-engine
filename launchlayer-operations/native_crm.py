"""R4.1 private native CRM, using the existing FRIDAY DynamoDB table.
Bounded CAS aggregate; no TTL, no provider writes, no consent inferred by import.
Run with an authorized operator. Never place migration manifests in this repository.
"""
import argparse
import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from decimal import Decimal, InvalidOperation
import gmail_eligibility as e
import gmail_outbound as o

SCHEMA=1
SUB="native-r4.1"
STAGES=("QUALIFIED","DISCOVERY","PROPOSAL","WON","LOST")
LIMITS={"companies":100,"contacts":150,"deals":100,"activities":400}
def utc():return datetime.now(timezone.utc)
def owner_key(owner):
    if not isinstance(owner,str) or not re.fullmatch(r"user#[A-Za-z0-9_-]{1,128}",owner):raise ValueError("verified FRIDAY principal required")
    return owner+"#crm-v1"
def ident(kind,value):return hashlib.sha256((kind+":"+value).encode()).hexdigest()
def bounded(value,n=500):
    if not isinstance(value,str) or len(value)>n:raise ValueError("invalid text field")
    return value.strip()
def domain(value):
    value=bounded(value,253).lower()
    if not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?\.[a-z]{2,63}",value):raise ValueError("invalid domain")
    return value
def provider_id(value):
    if not isinstance(value,str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}",value):raise ValueError("invalid provider ID")
    return value
def time_value(value):
    d=datetime.fromisoformat(value)
    if d.tzinfo is None:raise ValueError("timezone required")
    return d.astimezone(timezone.utc).isoformat()
def empty():return {"schema":SCHEMA,"companies":{},"contacts":{},"deals":{},"activities":{}}
class CRM:
    sub=SUB
    def __init__(self,table,owner,clock=utc):
        if table.name!="launchlayer-friday-next":raise ValueError("existing FRIDAY table required")
        self.table,self.key,self.clock=table,owner_key(owner),clock
    def read(self):
        row=self.table.get_item(Key={"pk":self.key},ConsistentRead=True).get("Item")
        if not row:return empty(),0
        data=json.loads(row["data"])
        if data.get("schema")!=SCHEMA or set(data)!=set(empty()) or any(not isinstance(data[k],dict) or len(data[k])>limit for k,limit in LIMITS.items()):raise ValueError("invalid CRM record")
        return data,int(row["rev"])
    def save(self,data,rev):
        if any(len(data[k])>v for k,v in LIMITS.items()):raise ValueError("CRM capacity reached; no data overwritten")
        raw=json.dumps(data,sort_keys=True,ensure_ascii=False,separators=(",",":"))
        if len(raw.encode())>200000:raise ValueError("CRM byte limit; partition before growing")
        item={"pk":self.key,"rev":rev+1,"data":raw,"updated_at":self.clock().isoformat()}
        kwargs={"Item":item,"ConditionExpression":"attribute_not_exists(pk)" if rev==0 else "rev=:rev"}
        if rev:kwargs["ExpressionAttributeValues"]={":rev":rev}
        self.table.put_item(**kwargs)
    def import_manifest(self,manifest,*,confirm=False):
        """Explicit owner-reviewed private migration. Idempotent; conflicts abort entire batch."""
        if set(manifest)!={"source","companies","contacts","deals","activities"} or manifest["source"] not in ("HUBSPOT_EXPORT","OWNER_REVIEWED"):
            raise ValueError("exact migration manifest required")
        data,rev=self.read()
        def add(kind,key,row):
            if key in data[kind]:
                if data[kind][key]!=row:raise ValueError("record conflict; reconcile privately")
            else:data[kind][key]=row
        for raw in manifest["companies"]:
            if set(raw)!={"source_id","domain","name"}:raise ValueError("company fields")
            dom=domain(raw["domain"]);key=ident("company",dom)
            add("companies",key,{"domain":dom,"name":bounded(raw["name"],200),"source_id":provider_id(raw["source_id"]),"source":manifest["source"]})
        for raw in manifest["contacts"]:
            if set(raw)!={"source_id","email","domain","name","title","opt_out"} or raw["opt_out"] not in (True,False,None):raise ValueError("contact fields")
            dom=domain(raw["domain"]);company=ident("company",dom)
            if company not in data["companies"]:raise ValueError("company missing")
            email=e.address(raw["email"]) if raw["email"] else None
            if email and email.rsplit("@",1)[1]!=dom:raise ValueError("contact domain mismatch")
            key=ident("contact",email or manifest["source"]+":"+provider_id(raw["source_id"]))
            row={"email":email,"company_id":company,"name":bounded(raw["name"],200),"title":bounded(raw["title"],200),"source_id":provider_id(raw["source_id"]),"source":manifest["source"],"permission":"SUPPRESSED" if raw["opt_out"] is True else "UNKNOWN"}
            # Re-import never overwrites local permission or erases opt-outs.
            old=data["contacts"].get(key)
            if old:
                if any(old.get(k)!=v for k,v in row.items() if k!="permission"):raise ValueError("contact conflict")
                if row["permission"]=="SUPPRESSED":old["permission"]="SUPPRESSED"
            else:add("contacts",key,row)
        for raw in manifest["deals"]:
            if set(raw)!={"source_id","domain","name","stage","currency","amount","closed_at","campaign"}:raise ValueError("deal fields")
            company=ident("company",domain(raw["domain"]))
            if company not in data["companies"] or raw["stage"] not in STAGES:raise ValueError("deal relationship or stage")
            cur=bounded(raw["currency"],3)
            try:amt=Decimal(raw["amount"]) if raw["amount"] is not None else None
            except (InvalidOperation,TypeError):raise ValueError("invalid amount")
            if amt is not None and (not re.fullmatch("[A-Z]{3}",cur) or not amt.is_finite() or not 0<=amt<=Decimal("100000000000000")):raise ValueError("invalid amount")
            closed=time_value(raw["closed_at"]) if raw["closed_at"] else None
            if raw["stage"]=="WON" and not closed:raise ValueError("close date required")
            campaign=bounded(raw["campaign"],80)
            if campaign and not re.fullmatch("[a-z0-9-]{1,80}",campaign):raise ValueError("campaign")
            key=ident("deal",manifest["source"]+":"+provider_id(raw["source_id"]))
            add("deals",key,{"company_id":company,"name":bounded(raw["name"],200),"stage":raw["stage"],"currency":cur,"amount":format(amt,"f") if amt is not None else None,"closed_at":closed,"campaign":campaign,"source_id":raw["source_id"],"source":manifest["source"]})
        for raw in manifest["activities"]:
            self.add_activity(data,raw)
        if any(len(data[k])>v for k,v in LIMITS.items()) or len(json.dumps(data,ensure_ascii=False).encode())>200000:raise ValueError("migration capacity exceeded")
        if confirm:self.save(data,rev)
        return {"state":"IMPORTED" if confirm else "PREVIEW","counts":{k:len(data[k]) for k in LIMITS},"permission_inferred":False}
    def reconcile(self,email,dom):
        email=e.address(email)
        if domain(dom)!=email.rsplit("@",1)[1]:raise ValueError("domain mismatch")
        data,_=self.read();key=ident("contact",email);contact=data["contacts"].get(key)
        company=ident("company",dom)
        if contact and (contact["email"]!=email or contact["company_id"]!=company or company not in data["companies"]):raise ValueError("contact association mismatch")
        return {"contact_id":key if contact else None,"company_id":company if company in data["companies"] else None}
    def eligible(self,email,contact_id,subscription_id):
        try:
            if subscription_id!=SUB:return False
            data,_=self.read()
            contact=data["contacts"].get(ident("contact",e.address(email)))
            return bool(contact and contact_id==ident("contact",email) and contact.get("email")==email and contact.get("permission")=="EXPLICIT_EMAIL_PERMISSION" and e.fresh(contact.get("verified_at"),e.MAX_CONSENT_AGE,self.clock) and e.HEX.fullmatch(contact.get("evidence_sha256","")))
        except Exception:return False
    def add_activity(self,data,raw):
        if set(raw)!={"email","provider_id","thread_id","direction","at","subject"} or raw["direction"] not in ("OUTBOUND","INBOUND"):raise ValueError("activity fields")
        contact=ident("contact",e.address(raw["email"]))
        if contact not in data["contacts"]:raise ValueError("unknown activity contact")
        pid=provider_id(raw["provider_id"]);key=ident("gmail",pid)
        row={"contact_id":contact,"provider_id":pid,"thread_id":provider_id(raw["thread_id"]),"direction":raw["direction"],"at":time_value(raw["at"]),"subject":bounded(raw["subject"],200)}
        if key in data["activities"] and data["activities"][key]!=row:raise ValueError("activity conflict")
        data["activities"][key]=row
    def record_confirmed(self,raw):
        data,rev=self.read();self.add_activity(data,raw);self.save(data,rev)
        return {"state":"RECORDED"}
    def summary(self):
        data,rev=self.read()
        if not rev:return {"state":"NOT_MIGRATED"}
        counts={k:len(data[k]) for k in LIMITS}
        return {"state":"OBSERVED","counts":counts,"stages":{s:sum(d["stage"]==s for d in data["deals"].values()) for s in STAGES},"outbound":sum(a["direction"]=="OUTBOUND" for a in data["activities"].values()),"inbound":sum(a["direction"]=="INBOUND" for a in data["activities"].values()),"cash_received":None}
def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("operation",choices=("import","summary"));p.add_argument("--owner",required=True)
    p.add_argument("--input",type=Path);p.add_argument("--confirm-import",action="store_true")
    a=p.parse_args()
    import boto3
    s=boto3.Session(region_name="ap-south-1");who=s.client("sts").get_caller_identity()
    if who["Account"]!="197517025619" or who["Arn"].endswith(":root"):raise SystemExit("Expected authorized non-root operator")
    crm=CRM(s.resource("dynamodb").Table("launchlayer-friday-next"),a.owner)
    try:
        if a.operation=="import":
            if not a.input or a.input.stat().st_size>250000:raise ValueError("bounded private manifest required")
            result=crm.import_manifest(json.loads(a.input.read_text(encoding="utf-8")),confirm=a.confirm_import)
        else:result=crm.summary()
        print(json.dumps(result))
    except Exception as exc:
        print(json.dumps({"state":"HELD","reason":type(exc).__name__}))
        raise SystemExit(1) from None
if __name__=="__main__":main()
