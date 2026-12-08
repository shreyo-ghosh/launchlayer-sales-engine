"""THOR owner-private lead registry triage; no approval or automatic closure."""
from datetime import timedelta
from contracts import aware
from r5_operator import connect,parser,run_private,now
from live_business_review import observations
def registry_metrics(leads,revision,at):
    if not revision:return {"state":"NOT_OBSERVED","count":None,"fresh":None,"stale":None,"permission_inferred":False}
    fresh=0
    for row in leads.values():
        if row.get("state")!="REVIEW_REQUIRED" or row.get("permission")!="UNKNOWN":raise ValueError("invalid lead provenance")
        if timedelta(0)<=at-aware(row["observed_at"])<=timedelta(days=45):fresh+=1
    return {"state":"OBSERVED","count":len(leads),"fresh":fresh,"stale":len(leads)-fresh,"permission_inferred":False}
def main():
    p=parser(__doc__);a=p.parse_args()
    def report():
        _,table,crm=connect(a.owner);at=now()
        import chat
        result=observations(table,crm,a.owner,at)
        leads,rev=chat.r5_lead_load(table,a.owner)
        result["registry"]=registry_metrics(leads,rev,at)
        result["commercial_gate"]="REVIEW_REQUIRED"
        result["independent_closures"]=0
        return result
    run_private(a.private_output,report)
if __name__=="__main__":main()
