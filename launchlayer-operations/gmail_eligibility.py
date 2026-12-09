"""Staged, fail-closed first-contact Gmail eligibility and durable reservations.
No Lambda handler or CLI send action. The existing code-release role is not granted
credentials, invocation or data access. Future trusted runtime must be separately reviewed.
"""
import hashlib
import hmac
import json
import re
import uuid
from email.utils import getaddresses
from datetime import datetime, timedelta
from urllib.parse import quote, urlencode
import gmail_outbound as outbound

READ_PARAMETER="/launchlayer/gmail/oauth"
CRM_PARAMETER="/launchlayer/hubspot/contacts-read"
CRM="https://api.hubapi.com"
CRM_ID_HASH="fd2dfa0313a6823926322bf3da8ec00bfbaad7972ca47e14de9235b7064f0bc9"
READ_SCOPE="https://www.googleapis.com/auth/gmail.readonly"
APPROVAL="sales#approval#v2#"
RECIPIENT="sales#recipient#v2#"
CONSENT="sales#consent#v2#"
SUPPRESS="sales#suppress#v2#"
ADDRESS=re.compile(r"[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,63}")
HEX=re.compile(r"[0-9a-f]{64}")
MAX_APPROVAL_AGE=timedelta(hours=24)
MAX_CONSENT_AGE=timedelta(days=30)

def now(): return datetime.now(outbound.IST)
def hash_text(text): return hashlib.sha256(text.encode()).hexdigest()
def address(value):
    if not isinstance(value,str) or value!=value.strip().lower() or len(value)>254 or not ADDRESS.fullmatch(value):
        raise ValueError("invalid canonical recipient")
    if value==outbound.MAILBOX or value.endswith("@launchlayer.in"):
        raise ValueError("self outreach prohibited")
    return value
def fresh(value,max_age,clock=now):
    try:
        t=datetime.fromisoformat(value)
        return t.tzinfo is not None and timedelta(0)<=clock()-t<=max_age
    except (TypeError,ValueError):
        return False
def secure_json(ssm,name):
    item=ssm.get_parameter(Name=name,WithDecryption=True)["Parameter"]
    if item["Type"]!="SecureString":
        raise PermissionError("SecureString required")
    data=json.loads(item["Value"])
    if not isinstance(data,dict):raise ValueError("credential shape")
    return data

class ReadMailbox:
    """Dedicated read-only OAuth; no write path, no body or attachment retrieval."""
    def __init__(self,config,request=outbound.request_json):
        fields=("client_id","client_secret","refresh_token")
        if any(not isinstance(config.get(k),str) or not config[k] for k in fields):
            raise ValueError("read credential incomplete")
        token=request(outbound.TOKEN,{"Content-Type":"application/x-www-form-urlencoded"},
                      urlencode({k:config[k] for k in fields}|{"grant_type":"refresh_token"}).encode())
        if set(token.get("scope","").split())!={READ_SCOPE}:
            raise PermissionError("exact gmail.readonly grant required")
        self.request=request
        self.headers={"Authorization":"Bearer "+token["access_token"],"Accept":"application/json"}
        self.identity()
    def identity(self):
        profile=self.request(outbound.GMAIL+"/profile",self.headers)
        if str(profile.get("emailAddress","")).lower()!=outbound.MAILBOX:
            raise PermissionError("wrong read mailbox")
        return outbound.MAILBOX
    def clear_history(self,email):
        self.identity()
        email=address(email)
        # Include spam/trash and broad literal address match as well as sender/
        # recipient fields. Any hit (even bounce, unsubscribe or draft) holds
        # first contact. No automatic follow-ups or alias expansion.
        q='in:anywhere {from:'+email+' to:'+email+' cc:'+email+' bcc:'+email+' "'+email+'"}'
        response=self.request(outbound.GMAIL+"/messages?"+urlencode({"q":q,"includeSpamTrash":"true","maxResults":"1"}),self.headers)
        return (isinstance(response,dict) and type(response.get("resultSizeEstimate")) is int
                and response["resultSizeEstimate"]==0 and not response.get("messages")
                and not response.get("nextPageToken"))

    def inbound_review(self,email):
        """Staged read-only metadata probe. Any incomplete or ambiguous result holds follow-up."""
        self.identity()
        email=address(email)
        q="in:anywhere from:"+email
        response=self.request(outbound.GMAIL+"/messages?"+urlencode({"q":q,"includeSpamTrash":"true","maxResults":"20"}),self.headers)
        rows=response.get("messages",[])
        if not isinstance(rows,list) or len(rows)>20 or response.get("nextPageToken") or type(response.get("resultSizeEstimate")) is not int or response["resultSizeEstimate"]!=len(rows):
            return {"state":"INCOMPLETE_HOLD","matches":None,"followup_allowed":False}
        matches=[]
        for row in rows:
            ident=row.get("id","")
            if not isinstance(ident,str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}",ident):
                return {"state":"AMBIGUOUS_HOLD","matches":None,"followup_allowed":False}
            path=outbound.GMAIL+"/messages/"+ident+"?"+urlencode([("format","metadata"),("metadataHeaders","From"),("metadataHeaders","Auto-Submitted"),("metadataHeaders","List-Unsubscribe")])
            message=self.request(path,self.headers)
            headers=message.get("payload",{}).get("headers",[])
            if not isinstance(headers,list) or message.get("id")!=ident:
                return {"state":"AMBIGUOUS_HOLD","matches":None,"followup_allowed":False}
            senders=getaddresses([x.get("value","") for x in headers if x.get("name","").lower()=="from"])
            if len(senders)!=1 or senders[0][1].lower()!=email:
                return {"state":"AMBIGUOUS_HOLD","matches":None,"followup_allowed":False}
            labels=message.get("labelIds",[])
            auto=any(x.get("name","").lower() in ("auto-submitted","list-unsubscribe") for x in headers)
            matches.append({"reference":hash_text(ident),"classification":"AUTOMATED_OR_LIST_REVIEW" if auto else "INBOUND_NEEDS_REVIEW","spam_or_trash":any(x in labels for x in ("SPAM","TRASH"))})
        return {"state":"INBOUND_REVIEW_REQUIRED" if matches else "NO_MATCH_OBSERVED","matches":matches,"followup_allowed":False}

class CRMReader:
    """Exact portal, contact and selected communication subscription; read-only."""
    def __init__(self,config,request=outbound.request_json):
        token=config.get("access_token")
        sub=config.get("subscription_id")
        if not isinstance(token,str) or not token or not isinstance(sub,str) or not re.fullmatch(r"[1-9][0-9]{0,18}",sub):
            raise ValueError("CRM token and owner-selected subscription type required")
        self.sub=sub
        self.request=request
        self.headers={"Authorization":"Bearer "+token,"Accept":"application/json"}
    def get(self,path):
        return self.request(CRM+path,self.headers)
    def eligible(self,email,contact_id,subscription_id):
        email=address(email)
        if not isinstance(contact_id,str) or not re.fullmatch(r"[1-9][0-9]{0,18}",contact_id) or subscription_id!=self.sub:
            return False
        info=self.get("/account-info/v3/details")
        if hash_text(str(info.get("portalId","")))!=CRM_ID_HASH:
            return False
        optout="hs_email_optout_"+self.sub
        record=self.get("/crm/v3/objects/contacts/"+contact_id+"?"+urlencode({"properties":"email,hs_email_optout,"+optout,"archived":"false"}))
        props=record.get("properties",{})
        if record.get("id")!=contact_id or record.get("archived") is not False or props.get("email","").lower()!=email:
            return False
        # Missing/null/unknown opt-out fields cannot be read as permission.
        if props.get("hs_email_optout")!="false" or props.get(optout)!="false":
            return False
        prefs=self.get("/communication-preferences/v3/status/email/"+quote(email,safe=""))
        if str(prefs.get("recipient","")).lower()!=email:
            return False
        statuses=prefs.get("subscriptionStatuses")
        if not isinstance(statuses,list) or not statuses:
            return False
        selected=[s for s in statuses if str(s.get("id",""))==self.sub]
        return len(selected)==1 and selected[0].get("status")=="SUBSCRIBED"

def friday_recipient_key(owner_key,email):
    if not isinstance(owner_key,str) or not re.fullmatch(r"user#[A-Za-z0-9_-]{1,128}",owner_key):
        raise ValueError("trusted FRIDAY principal required")
    # Exact same JSON-string fingerprint algorithm as FRIDAY chat.fingerprint.
    return owner_key+"#sales-suppression-v1#recipient#"+outbound.fingerprint(address(email))

class Eligibility:
    def __init__(self,table,mailbox,crm,clock=now,*,friday_table=None,owner_key=None):
        self.table,self.mailbox,self.crm,self.clock=table,mailbox,crm,clock
        self.friday_table,self.owner_key=friday_table,owner_key
    def get(self,key):
        return self.table.get_item(Key={"pk":key},ConsistentRead=True).get("Item")
    def __call__(self,row):
        try:
            p=row["payload"]
            email=address(p["recipient"])
            if row["status"] not in ("APPROVED","SENDING") or p.get("sender")!=outbound.MAILBOX or p.get("followup_of") or p.get("domain")!=email.rsplit("@",1)[1]:
                return False
            if not fresh(row.get("approved_at"),MAX_APPROVAL_AGE,self.clock):
                return False
            if row.get("approved_by")!=outbound.MAILBOX or not hmac.compare_digest(outbound.fingerprint(p),row["fingerprint"]):
                return False
            if self.get(SUPPRESS+hash_text(email)) or self.get(SUPPRESS+hash_text(p["domain"])):
                return False
            if self.friday_table is not None and self.friday_table.get_item(Key={"pk":friday_recipient_key(self.owner_key,email)},ConsistentRead=True).get("Item"):
                return False
            consent=self.get(CONSENT+hash_text(email))
            # Written by future authenticated owner flow; never inferred from
            # public discovery, mere CRM existence, or a provider's default status.
            if not consent or consent.get("state")!="EXPLICIT_EMAIL_PERMISSION" or consent.get("verified_by")!=outbound.MAILBOX:
                return False
            if consent.get("email")!=email or consent.get("contact_id")!=p.get("contact_id") or consent.get("subscription_id")!=p.get("subscription_id"):
                return False
            if not fresh(consent.get("verified_at"),MAX_CONSENT_AGE,self.clock) or not HEX.fullmatch(str(consent.get("evidence_sha256",""))):
                return False
            if p.get("consent_sha256")!=consent["evidence_sha256"]:
                return False
            claimed=self.get(RECIPIENT+hash_text(email))
            if row["status"]=="APPROVED" and claimed:
                return False
            if row["status"]=="SENDING" and (not claimed or claimed.get("approval_key")!=row["pk"] or claimed.get("claim_id")!=row.get("claim_id")):
                return False
            if callable(getattr(type(self.crm),"no_prior_outbound",None)) and self.crm.no_prior_outbound(p["contact_id"]) is not True:
                return False
            return self.crm.eligible(email,p["contact_id"],p["subscription_id"]) is True and self.mailbox.clear_history(email) is True
        except Exception:
            return False

class ApprovalStore:
    """Concrete private ledger adapter; reservation is atomic with recipient lock.
    No TTL on the lock; an uncertain or successful send cannot be silently retried.
    The future owner workflow must handle deletion/retention separately.
    """
    def __init__(self,table,clock=now,*,friday_table=None,owner_key=None,review_guard=None):
        self.table,self.clock=table,clock
        self.friday_table,self.owner_key=friday_table,owner_key
        self.review_guard=review_guard
        self.client=table.meta.client
        # The resource client serializes native values automatically.
    def get(self,key):
        if not isinstance(key,str) or not key.startswith(APPROVAL) or not HEX.fullmatch(key[len(APPROVAL):]):
            raise ValueError("invalid v2 approval key")
        row=self.table.get_item(Key={"pk":key},ConsistentRead=True).get("Item")
        if not row or row["pk"]!=key:
            raise LookupError("approval unavailable")
        return {**row,"payload":json.loads(row["data"])}
    def apply(self,key,action,**kw):
        row=self.get(key)
        if action=="RESERVE":
            if row["status"]!="APPROVED" or not hmac.compare_digest(outbound.fingerprint(row["payload"]),row["fingerprint"]):
                raise PermissionError("approval not reservable")
            email=address(row["payload"]["recipient"])
            claim=uuid.uuid4().hex
            p=row["payload"]
            review=self.review_guard() if self.review_guard is not None else None
            self.client.transact_write_items(TransactItems=[
                *([{"ConditionCheck":{"TableName":self.friday_table.name,"Key":{"pk":review["pk"]},"ConditionExpression":"rev=:r AND #d=:d","ExpressionAttributeNames":{"#d":"data"},"ExpressionAttributeValues":{":r":review["rev"],":d":review["data"]}}}] if review is not None else []),
                {"Put":{"TableName":self.table.name,"Item":{"pk":RECIPIENT+hash_text(email),"approval_key":key,"claim_id":claim,"reserved_at":self.clock().isoformat()},"ConditionExpression":"attribute_not_exists(pk)"}},
                {"Update":{"TableName":self.table.name,"Key":{"pk":key},
                  "UpdateExpression":"SET #s=:sending, claim_id=:claim, reserved_at=:at",
                  "ConditionExpression":"#s=:approved AND fingerprint=:hash AND #d=:data AND rev=:rev",
                  "ExpressionAttributeNames":{"#s":"status","#d":"data"},
                  "ExpressionAttributeValues":{":sending":"SENDING",":claim":claim,":at":self.clock().isoformat(),":approved":"APPROVED",":hash":row["fingerprint"],":data":row["data"],":rev":row["rev"]}}},
                *[{"ConditionCheck":{"TableName":self.table.name,"Key":{"pk":SUPPRESS+hash_text(target)},"ConditionExpression":"attribute_not_exists(pk)"}} for target in (email,p["domain"])],
                *([{"ConditionCheck":{"TableName":self.friday_table.name,"Key":{"pk":friday_recipient_key(self.owner_key,email)},"ConditionExpression":"attribute_not_exists(pk)"}}] if self.friday_table is not None else []),
                {"ConditionCheck":{"TableName":self.table.name,"Key":{"pk":CONSENT+hash_text(email)},
                 "ConditionExpression":"#s=:active AND evidence_sha256=:e AND email=:email AND contact_id=:contact AND subscription_id=:subscription AND verified_by=:owner",
                 "ExpressionAttributeNames":{"#s":"state"},
                 "ExpressionAttributeValues":{":active":"EXPLICIT_EMAIL_PERMISSION",":e":p["consent_sha256"],":email":email,":contact":p["contact_id"],":subscription":p["subscription_id"],":owner":outbound.MAILBOX}}}])
            return self.get(key)
        if action not in ("SENT","UNCERTAIN") or not isinstance(kw.get("claim_id"),str):
            raise ValueError("invalid transition")
        vals={":sending":"SENDING",":claim":kw["claim_id"],":state":action,":at":self.clock().isoformat()}
        expr="SET #s=:state, completed_at=:at"
        if action=="SENT":
            if not isinstance(kw.get("provider_id"),str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}",kw["provider_id"]):
                raise ValueError("invalid provider ID")
            vals[":id"]=kw["provider_id"];expr+=", provider_id=:id"
            thread=kw.get("thread_id")
            if thread is not None:
                if not isinstance(thread,str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}",thread):raise ValueError("invalid thread ID")
                vals[":thread"]=thread;expr+=", thread_id=:thread"
        self.table.update_item(Key={"pk":key},UpdateExpression=expr,ConditionExpression="#s=:sending AND claim_id=:claim",ExpressionAttributeNames={"#s":"status"},ExpressionAttributeValues=vals)
        return self.get(key)

def execute_approved(table,ssm,key,reviewed_hash,*,enabled=False,request=outbound.request_json,friday_table=None,owner_key=None,crm=None,review_guard=None):
    # Deliberately no operational caller yet. No tokens fetched if disabled.
    if enabled is not True:
        raise PermissionError("runtime outbound disabled")
    if friday_table is None or friday_table.name!="launchlayer-friday-next" or not isinstance(owner_key,str) or not re.fullmatch(r"user#[A-Za-z0-9_-]{1,128}",owner_key):
        raise PermissionError("trusted cross-runtime suppression store and principal required")
    store=ApprovalStore(table,friday_table=friday_table,owner_key=owner_key,review_guard=review_guard)
    row=store.get(key)
    if row["status"]!="APPROVED" or not hmac.compare_digest(row["fingerprint"],reviewed_hash):
        raise PermissionError("exact approval required")
    mailbox=ReadMailbox(secure_json(ssm,READ_PARAMETER),request=request)
    if crm is None:crm=CRMReader(secure_json(ssm,CRM_PARAMETER),request=request)
    eligibility=Eligibility(table,mailbox,crm,friday_table=friday_table,owner_key=owner_key)
    def gate(candidate):
        try:
            if candidate["payload"].get("friday_review") and review_guard is None:return False
            if review_guard is not None:review_guard()
            return eligibility(candidate)
        except Exception:return False
    if gate(row) is not True:
        raise PermissionError("eligibility not established")
    transport=outbound.load_transport(ssm,request=request)
    return outbound.execute(store,key,transport,reviewed_hash,eligible=gate,
                            quota=lambda:outbound.reserve_daily(table),enabled=True)
