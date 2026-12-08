"""Native CRM deal review and private proposal calculation. No stage writes."""
import json
from pathlib import Path
from r5_operator import connect,parser,run_private,ROOT
from conversion import qualification,proposal
NEXT={"QUALIFIED":"PREPARE_DISCOVERY_CALL","DISCOVERY":"REVIEW_SCOPE","PROPOSAL":"REVIEW_PROPOSAL_OR_BUYER_RESPONSE","WON":"VERIFY_INVOICE_AND_PAYMENT","LOST":"RECORD_LEARNING"}
def queue(data):
    return [{"deal_id":key,"stage":d["stage"],"company":data["companies"][d["company_id"]]["name"],"amount":d.get("amount"),"currency":d.get("currency"),"next_action":NEXT[d["stage"]],"owner_review_required":True} for key,d in sorted(data["deals"].items())]
def quote(data,request):
    if set(request)!={"deal_id","qualification","price","delivery_cost","min_margin_pct","currency"}:raise ValueError("quote shape")
    d=data["deals"][request["deal_id"]]
    if d["stage"] not in ("QUALIFIED","DISCOVERY","PROPOSAL") or request["currency"]!=d.get("currency") or request["currency"] not in ("INR","USD","GBP","EUR"):raise ValueError("deal or currency")
    q=qualification(request["qualification"])
    return {"qualification":q,"margin":proposal(request["price"],request["delivery_cost"],request["min_margin_pct"]),"owner_approval_required":True,"send_authorized":False}
def main():
    p=parser(__doc__);p.add_argument("--quote-input",type=Path);a=p.parse_args()
    def report():
        _,_,crm=connect(a.owner);data,rev=crm.read()
        if not rev:return {"state":"NOT_MIGRATED"}
        result={"state":"OBSERVED","actions":queue(data),"writes":0}
        if a.quote_input:
            path=a.quote_input.resolve()
            if ROOT in path.parents or path.stat().st_size>20000:raise ValueError("private input required")
            result["quote"]=quote(data,json.loads(path.read_text()))
        return result
    run_private(a.private_output,report)
if __name__=="__main__":main()
