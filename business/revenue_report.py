"""Private financial projection from native CRM and optional receipt evidence.
No mutation, invoice issuance, or inferred cash collection.
"""
import json
from pathlib import Path
from decimal import Decimal
import re
from r5_operator import connect,parser,run_private,ROOT
from contracts import money
from revenue import receipts
STAGES=("QUALIFIED","DISCOVERY","PROPOSAL","WON","LOST")
def pipeline(data):
    stages={s:{"count":0,"known_value":{},"missing_value":0} for s in STAGES}
    for deal in data["deals"].values():
        row=stages[deal["stage"]];row["count"]+=1
        try:
            v=money(deal.get("amount"));c=deal.get("currency","")
            if v is None or not re.fullmatch(r"[A-Z]{3}",c):raise ValueError("value")
            row["known_value"][c]=row["known_value"].get(c,Decimal(0))+v
        except (ValueError,TypeError):row["missing_value"]+=1
    for row in stages.values():
        row["known_value"]={c:format(v,"f") for c,v in sorted(row["known_value"].items())}
    return stages
def main():
    p=parser(__doc__);p.add_argument("--receipts",type=Path);a=p.parse_args()
    def report():
        _,_,crm=connect(a.owner);data,rev=crm.read()
        if not rev:return {"state":"NOT_MIGRATED"}
        cash=receipts([],False)
        if a.receipts:
            path=a.receipts.resolve()
            if ROOT in path.parents or path.stat().st_size>200000:raise ValueError("private input required")
            manifest=json.loads(path.read_text())
            if set(manifest)!={"records","complete"} or type(manifest["complete"]) is not bool or not isinstance(manifest["records"],list) or len(manifest["records"])>500:raise ValueError("bounded receipt manifest")
            cash=receipts(manifest["records"],manifest["complete"])
        return {"state":"OBSERVED","pipeline":pipeline(data),"cash":cash,"invoice_state":"NOT_OBSERVED","project_cost_inr":None,"gross_profit":None,"writes":0}
    run_private(a.private_output,report)
if __name__=="__main__":main()
