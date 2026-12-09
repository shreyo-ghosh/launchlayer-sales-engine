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
from email.utils import getaddresses
from urllib.parse import urlencode
from decimal import Decimal, InvalidOperation
import gmail_eligibility as e
import gmail_outbound as o

SCHEMA=1
SUB="native-r4.1"
STAGES=("QUALIFIED","DISCOVERY","PROPOSAL","WON","LOST")
LIMITS={"companies":100,"contacts":150,"deals":100,"activities":400}
OPTOUT_RE=re.compile(r"\b(unsubscribe|opt[\s-]?out|stop emailing|remove me|do not contact|do not email|not interested)\b",re.I)
BOUNCE_RE=re.compile(r"(mailer-daemon|delivery status notification|undeliverable|address not found|bounce)",re.I)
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
    return d.astimezone(timezone.utc).replace(microsecond=0).isoformat()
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
        if set(manifest)!={"source","companies","contacts","deals","activities"} or manifest["source"] not in ("HUBSPOT_EXPORT","OWNER_REVIEWED","HUBSPOT_GMAIL_RECONCILED"):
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
            if set(raw)!={"source_id","email","domain","name","title","opt_out"} or (raw["opt_out"] is not None and type(raw["opt_out"]) is not bool):raise ValueError("contact fields")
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
    def no_prior_outbound(self,contact_id):
        try:
            data,_=self.read()
            return not any(a.get("contact_id")==contact_id and a.get("direction")=="OUTBOUND" for a in data.get("activities",{}).values())
        except Exception:return False
    def add_activity(self,data,raw):
        if set(raw)!={"email","provider_id","thread_id","direction","at","subject"} or raw["direction"] not in ("OUTBOUND","INBOUND"):raise ValueError("activity fields")
        contact=ident("contact",e.address(raw["email"]))
        if contact not in data["contacts"]:raise ValueError("unknown activity contact")
        pid=provider_id(raw["provider_id"]);key=ident("gmail",pid)
        row={"contact_id":contact,"provider_id":pid,"thread_id":provider_id(raw["thread_id"]),"direction":raw["direction"],"at":time_value(raw["at"]),"subject":bounded(raw["subject"],200)}
        if key in data["activities"]:
            old=data["activities"][key]
            if old==row:return
            same_meta={k:v for k,v in old.items() if k!="at"}=={k:v for k,v in row.items() if k!="at"}
            if not same_meta or abs((datetime.fromisoformat(old["at"])-datetime.fromisoformat(row["at"])).total_seconds())>60:
                raise ValueError("activity conflict")
            return
        data["activities"][key]=row
    def record_confirmed(self,raw):
        data,rev=self.read();self.add_activity(data,raw);self.save(data,rev)
        return {"state":"RECORDED"}
    def grant_permission(self,ledger,email,evidence_sha256,*,confirm=False):
        """Owner attestation to existing explicit permission, never permission discovery."""
        if confirm is not True or not e.HEX.fullmatch(evidence_sha256):raise PermissionError("explicit permission evidence confirmation required")
        email=e.address(email);data,rev=self.read();cid=ident("contact",email);contact=data["contacts"].get(cid)
        if not contact or contact.get("email")!=email or contact.get("permission")=="SUPPRESSED":raise PermissionError("contact unavailable or suppressed")
        now=self.clock().isoformat()
        consent={"pk":e.CONSENT+e.hash_text(email),"state":"EXPLICIT_EMAIL_PERMISSION","verified_by":o.MAILBOX,"email":email,"contact_id":cid,"subscription_id":SUB,"verified_at":now,"evidence_sha256":evidence_sha256}
        contact.update(permission="EXPLICIT_EMAIL_PERMISSION",verified_at=now,evidence_sha256=evidence_sha256)
        raw=json.dumps(data,sort_keys=True,ensure_ascii=False,separators=(",",":"))
        if len(raw.encode())>200000:raise ValueError("CRM byte limit")
        owner=self.key[:-len("#crm-v1")]
        checks=[{"ConditionCheck":{"TableName":self.table.name,"Key":{"pk":e.friday_recipient_key(owner,email)},"ConditionExpression":"attribute_not_exists(pk)"}}]
        for target in (email,email.rsplit("@",1)[1]):
            checks.append({"ConditionCheck":{"TableName":ledger.name,"Key":{"pk":e.SUPPRESS+e.hash_text(target)},"ConditionExpression":"attribute_not_exists(pk)"}})
        # No silent replacement of earlier consent, including legacy/expired evidence.
        ledger.meta.client.transact_write_items(TransactItems=[
            {"Put":{"TableName":self.table.name,"Item":{"pk":self.key,"rev":rev+1,"data":raw,"updated_at":now},"ConditionExpression":"rev=:r","ExpressionAttributeValues":{":r":rev}}},
            {"Put":{"TableName":ledger.name,"Item":consent,"ConditionExpression":"attribute_not_exists(pk)"}},*checks])
        return {"state":"EXPLICIT_PERMISSION_RECORDED","contact_id":cid}
    def sync_mail(self,mailbox,*,confirm=False):
        """Exact Gmail metadata reconciliation only; no sending and no reply inference."""
        mailbox.identity();data,rev=self.read()
        if not rev:raise ValueError("migration required")
        counts={"contacts_checked":0,"activities_observed":0,"held":0}
        for contact in data["contacts"].values():
            email=contact.get("email")
            if not email:continue
            counts["contacts_checked"]+=1
            try:
                result=mailbox.request(o.GMAIL+"/messages?"+urlencode({"q":"in:anywhere {from:"+email+" to:"+email+"}","includeSpamTrash":"true","maxResults":"100"}),mailbox.headers)
                rows=result.get("messages",[])
                if not isinstance(rows,list) or len(rows)>100 or result.get("nextPageToken") or type(result.get("resultSizeEstimate")) is not int or result["resultSizeEstimate"]!=len(rows):raise ValueError("incomplete mailbox window")
                batch=[]
                for row in rows:
                    pid=provider_id(row["id"])
                    query=urlencode([("format","metadata"),("metadataHeaders","From"),("metadataHeaders","To"),("metadataHeaders","Subject")])
                    msg=mailbox.request(o.GMAIL+"/messages/"+pid+"?"+query,mailbox.headers)
                    if msg.get("id")!=pid:raise ValueError("message mismatch")
                    labels=msg.get("labelIds")
                    if not isinstance(labels,list):raise ValueError("labels missing")
                    if "DRAFT" in labels:continue
                    if "SPAM" in labels or "TRASH" in labels:raise ValueError("message requires review")
                    headers=msg.get("payload",{}).get("headers",[])
                    if not isinstance(headers,list):raise ValueError("headers missing")
                    vals=lambda name:[x.get("value","") for x in headers if x.get("name","").lower()==name]
                    frm=[a.lower() for _,a in getaddresses(vals("from"))]
                    to=[a.lower() for _,a in getaddresses(vals("to"))]
                    if "SENT" in labels and frm in ([o.MAILBOX],["launchlayer.techh@gmail.com"]) and email in to:direction="OUTBOUND"
                    elif frm==[email] and "SENT" not in labels and any(a in to for a in (o.MAILBOX,"launchlayer.techh@gmail.com")):direction="INBOUND"
                    else:raise ValueError("ambiguous participant")
                    at=datetime.fromtimestamp(int(msg["internalDate"])/1000,timezone.utc).isoformat()
                    subj=bounded(" ".join(vals("subject")),200)
                    batch.append({"email":email,"provider_id":pid,"thread_id":provider_id(msg["threadId"]),"direction":direction,"at":at,"subject":subj,"opt_out":direction=="INBOUND" and (bool(OPTOUT_RE.search(subj)) or bool(BOUNCE_RE.search(subj)))})
                # Validate whole contact batch before merging; no partial contact import.
                candidate={**data,"contacts":{k:dict(v) for k,v in data["contacts"].items()},"activities":dict(data["activities"])}
                for activity in batch:
                    opt_out=activity.pop("opt_out",False)
                    self.add_activity(candidate,activity)
                    if opt_out:
                        cid_opt=ident("contact",email)
                        if cid_opt in candidate["contacts"]:
                            candidate["contacts"][cid_opt]["permission"]="SUPPRESSED"
                            counts["auto_suppressed"]=counts.get("auto_suppressed",0)+1
                data=candidate;counts["activities_observed"]+=len(batch)
            except Exception:counts["held"]+=1
        if confirm:self.save(data,rev)
        return {"state":"RECORDED" if confirm else "PREVIEW",**counts,"followup_execution":False}
    def suppress_contact(self,email,reason="OPT_OUT",*,ledger=None):
        email=e.address(email);data,rev=self.read();cid=ident("contact",email);now=self.clock().isoformat()
        if cid in data["contacts"]:
            data["contacts"][cid]["permission"]="SUPPRESSED"
            data["contacts"][cid]["suppressed_reason"]=bounded(reason,100)
            if rev:self.save(data,rev)
        owner=self.key[:-len("#crm-v1")]
        try:
            self.table.put_item(Item={"pk":e.friday_recipient_key(owner,email),"reason":bounded(reason,100),"at":now,"expires":int(self.clock().timestamp())+365*86400})
        except Exception:
            pass
        if ledger is not None:
            ledger.put_item(Item={"pk":e.SUPPRESS+e.hash_text(email),"reason":bounded(reason,100),"email":email,"at":now})
        return {"state":"SUPPRESSED","contact_id":cid}
    def engaged_thread_candidates(self,*,min_followup_days=3,max_auto_followups=2):
        data,rev=self.read()
        if not rev:return []
        out=[];now=self.clock()
        for cid,c in sorted(data["contacts"].items()):
            email=c.get("email")
            if not email or c.get("permission")=="SUPPRESSED":continue
            rows=sorted([a for a in data["activities"].values() if a["contact_id"]==cid],key=lambda x:x["at"])
            if not rows:continue
            inbound=[a for a in rows if a["direction"]=="INBOUND"]
            outbound=[a for a in rows if a["direction"]=="OUTBOUND"]
            if not inbound:continue
            last=rows[-1]
            if last["direction"]=="INBOUND":
                out.append({"kind":"WARM_REPLY","contact_id":cid,"email":email,"thread_id":last["thread_id"],"last_provider_id":last["provider_id"],"subject":last["subject"],"last_at":last["at"],"permission":c.get("permission")})
            elif len(outbound)<=max_auto_followups and (now-datetime.fromisoformat(last["at"]))>=timedelta(days=min_followup_days):
                out.append({"kind":"WARM_FOLLOWUP","contact_id":cid,"email":email,"thread_id":last["thread_id"],"last_provider_id":last["provider_id"],"subject":last["subject"],"last_at":last["at"],"permission":c.get("permission")})
        return out
    def enrich_companies(self,candidates,*,confirm=False):
        data,rev=self.read()
        if not rev:return {"state":"NOT_MIGRATED","added":0}
        added=0;skipped=0
        for row in candidates:
            if len(data["companies"])>=LIMITS["companies"]:break
            try:
                dom=domain(row["domain"])
                key=ident("company",dom)
                if key in data["companies"]:skipped+=1;continue
                name=bounded(row.get("name") or dom,200)
                sid=provider_id(str(row.get("source_id") or key[:24]))
                data["companies"][key]={"domain":dom,"name":name,"source_id":sid,"source":"ENRICHED_OBSERVATION"}
                added+=1
            except Exception:
                continue
        if confirm and added:self.save(data,rev)
        return {"state":"ENRICHED" if (confirm and added) else "PREVIEW","added":added,"skipped_duplicate":skipped,"permission_inferred":False}
    def followup_review(self):
        data,rev=self.read()
        if not rev:return {"state":"NOT_MIGRATED"}
        due=[]
        for cid,c in data["contacts"].items():
            if c.get("permission")!="EXPLICIT_EMAIL_PERMISSION":continue
            rows=[a for a in data["activities"].values() if a["contact_id"]==cid]
            sent=[a for a in rows if a["direction"]=="OUTBOUND"]
            if len(sent)!=1 or any(a["direction"]=="INBOUND" for a in rows):continue
            last=sent[0]
            if self.clock()-datetime.fromisoformat(last["at"])>=timedelta(days=7):
                due.append({"contact_id":cid,"thread_id":last["thread_id"],"provider_id":last["provider_id"],"state":"REVIEW_REQUIRED"})
        return {"state":"OBSERVED","due":due,"followup_execution":False}
    def summary(self):
        data,rev=self.read()
        if not rev:return {"state":"NOT_MIGRATED"}
        counts={k:len(data[k]) for k in LIMITS}
        return {"state":"OBSERVED","counts":counts,"stages":{s:sum(d["stage"]==s for d in data["deals"].values()) for s in STAGES},"outbound":sum(a["direction"]=="OUTBOUND" for a in data["activities"].values()),"inbound":sum(a["direction"]=="INBOUND" for a in data["activities"].values()),"cash_received":None}
def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("operation",choices=("import","summary","sync-mail","followups","permission"));p.add_argument("--owner",required=True)
    p.add_argument("--input",type=Path);p.add_argument("--confirm-import",action="store_true")
    p.add_argument("--confirm-sync",action="store_true");p.add_argument("--confirm-explicit-permission",action="store_true")
    a=p.parse_args()
    import boto3
    s=boto3.Session(region_name="ap-south-1");who=s.client("sts").get_caller_identity()
    if who["Account"]!="197517025619" or who["Arn"].endswith(":root"):raise SystemExit("Expected authorized non-root operator")
    crm=CRM(s.resource("dynamodb").Table("launchlayer-friday-next"),a.owner)
    try:
        if a.operation=="import":
            if not a.input or a.input.stat().st_size>250000:raise ValueError("bounded private manifest required")
            result=crm.import_manifest(json.loads(a.input.read_text(encoding="utf-8")),confirm=a.confirm_import)
        elif a.operation=="sync-mail":
            mailbox=e.ReadMailbox(e.secure_json(s.client("ssm"),e.READ_PARAMETER))
            result=crm.sync_mail(mailbox,confirm=a.confirm_sync)
        elif a.operation=="followups":result=crm.followup_review()
        elif a.operation=="permission":
            if not a.input or a.input.stat().st_size>4096:raise ValueError("private evidence input required")
            value=json.loads(a.input.read_text())
            if set(value)!={"email","evidence_sha256"}:raise ValueError("exact permission input required")
            result=crm.grant_permission(s.resource("dynamodb").Table("launchlayer-sales-dev-ledger"),**value,confirm=a.confirm_explicit_permission)
        else:result=crm.summary()
        print(json.dumps(result))
    except Exception as exc:
        print(json.dumps({"state":"HELD","reason":type(exc).__name__}))
        raise SystemExit(1) from None
if __name__=="__main__":main()
