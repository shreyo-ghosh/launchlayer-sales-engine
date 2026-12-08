"""THOR advisory observation of real private runtime evidence; no independent closure."""
from datetime import timedelta
import json
from r5_operator import connect,parser,run_private,now
from review import review
from contracts import aware
from hashlib import sha256
import gmail_outbound as o
SLOTS=("08:00","12:00","16:00","19:00")
def observations(table,crm,owner,at):
    data,rev=crm.read()
    day=at.astimezone(o.IST).date().isoformat()
    metrics={}
    row=table.get_item(Key={"pk":"nickfury#buyers#"+day+"#v2"},ConsistentRead=True).get("Item",{})
    try:
        envelope=json.loads(row["data"]);report=envelope["report"]
        if row.get("status")!="OBSERVED" or envelope.get("status")!="OBSERVED" or envelope.get("day")!=day or envelope.get("producer")!="Black Widow" or report.get("classifier")!="strict-procurement-v2" or o.fingerprint(report)!=envelope["report_sha256"] or not timedelta(0)<=at-aware(report["observed_at"])<=timedelta(hours=24):raise ValueError("discovery held")
        # Full-market coverage is not claimed; report counts are only bounded-source observations.
        coverage=report["coverage"]
        complete=bool(coverage) and all(v=="OK" for v in coverage.values()) and report.get("procurement_coverage")=="OBSERVED"
        metrics["candidates"]={"state":"OBSERVED" if complete else "PARTIAL","count":len(report["candidates"])+len(report["procurement_candidates"]) if complete else None}
    except (ValueError,TypeError,KeyError):metrics["candidates"]={"state":"NOT_OBSERVED" if not row else "HELD","count":None}
    if rev:
        metrics["won_deals"]={"state":"OBSERVED","count":sum(d["stage"]=="WON" for d in data["deals"].values())}
    slots={}
    for slot in SLOTS:
        item=table.get_item(Key={"pk":owner+"#native-sales-slot#"+day+"#"+slot},ConsistentRead=True).get("Item",{})
        state=item.get("state","NOT_OBSERVED")
        if state=="RUNNING":state="RUNNING_RECONCILE_IF_STALE"
        slots[slot]=state
    return {"state":"OBSERVED","day":day,"crm_migrated":bool(rev),"metrics":metrics,"slots":slots,
            "advisory":review(metrics),"scope":"Current IST day discovery/slots; lifetime CRM wins; positive replies, qualified meetings, costs and cash not independently verified","writes":0}
def main():
    p=parser(__doc__);a=p.parse_args()
    def report():
        _,table,crm=connect(a.owner)
        return observations(table,crm,a.owner,now())
    run_private(a.private_output,report)
if __name__=="__main__":main()
