"""Read-only original thread verification; never sends or claims a slot."""
from urllib.parse import urlencode
from email.utils import getaddresses
from r5_operator import connect,parser,run_private
import gmail_eligibility as e
import gmail_outbound as o
import native_crm as n
from followup import next_review

def thread_evidence(mailbox,thread_id,original_id,email):
    mailbox.identity()
    thread_id=n.provider_id(thread_id);original_id=n.provider_id(original_id);email=e.address(email)
    query=urlencode([("format","metadata"),("metadataHeaders","From"),("metadataHeaders","To")])
    row=mailbox.request(o.GMAIL+"/threads/"+thread_id+"?"+query,mailbox.headers)
    messages=row.get("messages")
    if row.get("id")!=thread_id or not isinstance(messages,list) or len(messages)!=1:return False
    m=messages[0]
    if m.get("id")!=original_id or m.get("threadId")!=thread_id or "SENT" not in m.get("labelIds",[]) or any(x in m.get("labelIds",[]) for x in ("DRAFT","SPAM","TRASH")):return False
    headers=m.get("payload",{}).get("headers",[])
    if not isinstance(headers,list):return False
    def addr(name):
        return [a.lower() for _,a in getaddresses([h.get("value","") for h in headers if h.get("name","").lower()==name])]
    return addr("from")==[o.MAILBOX] and addr("to")==[email]
def inspect(crm,mailbox,clock=e.now):
    data,rev=crm.read()
    if not rev:return {"state":"NOT_MIGRATED"}
    out=[]
    for item in crm.followup_review()["due"][:5]:
        cid=item["contact_id"];c=data["contacts"][cid];email=c.get("email")
        try:
            verified=thread_evidence(mailbox,item["thread_id"],item["provider_id"],email)
            inbound=mailbox.inbound_review(email)
            permission=crm.eligible(email,cid,crm.sub)
            old=data["activities"].get(item["provider_id"])
            # Existing CRM indexes activities by a derived ID, so match exact provider reference.
            matches=[v for v in data["activities"].values() if v["provider_id"]==item["provider_id"] and v["contact_id"]==cid and v["direction"]=="OUTBOUND"]
            if len(matches)!=1:raise ValueError("original activity")
            if not verified or inbound["state"]!="NO_MATCH_OBSERVED" or permission is not True:raise PermissionError("thread held")
            result=next_review(matches[0]["at"],clock().isoformat(),0,thread_verified=True,mailbox_complete=True,reply_seen=False,opted_out=False,permission_current=True)
            out.append({"contact_id":cid,"thread_id":item["thread_id"],"state":result["state"],"send_authorized":False})
        except Exception:out.append({"contact_id":cid,"state":"HELD","send_authorized":False})
    return {"state":"OBSERVED","items":out,"scope":"Existing due contacts only, one original outbound; separate suppression/transport gates still required","writes":0}
def main():
    p=parser(__doc__);a=p.parse_args()
    def report():
        session,_,crm=connect(a.owner)
        mailbox=e.ReadMailbox(e.secure_json(session.client("ssm"),e.READ_PARAMETER))
        return inspect(crm,mailbox)
    run_private(a.private_output,report)
if __name__=="__main__":main()
