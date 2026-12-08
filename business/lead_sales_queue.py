"""Read owner-scoped durable lead candidates without granting contact rights."""
from r5_operator import connect,parser,run_private,now
from contracts import aware
from datetime import timedelta
def queue(rows,at):
    items=[]
    for ident,lead in rows.items():
        fresh=timedelta(0)<=at-aware(lead["observed_at"])<=timedelta(days=45)
        if lead.get("permission")!="UNKNOWN" or lead.get("state")!="REVIEW_REQUIRED":raise ValueError("invalid candidate")
        items.append({"lead_id":ident,"domain":lead["domain"],"score":lead["score"],"next_action":lead["next_action"] if fresh else "REFRESH_EVIDENCE","send_authorized":False})
    return sorted(items,key=lambda x:(-x["score"],x["lead_id"]))
def main():
    p=parser(__doc__);a=p.parse_args()
    def report():
        _,table,_=connect(a.owner)
        import chat
        rows,rev=chat.r5_lead_load(table,a.owner)
        return {"state":"OBSERVED" if rev else "NOT_OBSERVED","actions":queue(rows,now()),"send_authorized":False,"writes":0}
    run_private(a.private_output,report)
if __name__=="__main__":main()
