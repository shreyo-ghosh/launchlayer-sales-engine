"""Explicit operator-run AWS Cost Explorer query; no credential storage or writes.
The account total is not LaunchLayer-specific. Cost Explorer API requests can incur charges.
"""
import argparse
import json
from datetime import datetime,timezone,timedelta
from decimal import Decimal,InvalidOperation
from pathlib import Path
ACCOUNT="197517025619"
def report(client,now,*,project_tagged=False):
    end=now.date()
    start=end.replace(day=1)
    # Completed UTC days, end exclusive; no current partial day assumed.
    if end==start:return {"state":"UNAVAILABLE","reason":"No completed days in current month"}
    filters={}
    if project_tagged:
        tags=client.list_cost_allocation_tags(TagKeys=["Project"],Status="Active")
        if tags.get("NextToken") or len([x for x in tags.get("CostAllocationTags",[]) if x.get("TagKey")=="Project" and x.get("Status")=="Active"])!=1:
            raise ValueError("Project allocation tag not confirmed active")
        filters["Filter"]={"Tags":{"Key":"Project","Values":["LaunchLayer"],"MatchOptions":["EQUALS","CASE_SENSITIVE"]}}
    data=client.get_cost_and_usage(TimePeriod={"Start":start.isoformat(),"End":end.isoformat()},Granularity="MONTHLY",Metrics=["UnblendedCost"],**filters)
    rows=data.get("ResultsByTime")
    if data.get("NextPageToken") or not isinstance(rows,list) or len(rows)!=1:raise ValueError("Incomplete billing response")
    row=rows[0]
    if row["TimePeriod"]!={"Start":start.isoformat(),"End":end.isoformat()}:raise ValueError("Unexpected cost period")
    cost=row["Total"]["UnblendedCost"];amount=Decimal(cost["Amount"])
    if not amount.is_finite() or cost["Unit"]!="USD" or type(row.get("Estimated")) is not bool:raise ValueError("Invalid billing response")
    return {"state":"OBSERVED","observed_at":now.isoformat(),"period":row["TimePeriod"],"amount":format(amount,"f"),"currency":"USD","estimated":row["Estimated"],"scope":"Tagged Project=LaunchLayer costs only; untagged/shared costs excluded; coverage not verified" if project_tagged else "Whole AWS account, unblended cost, completed UTC days; not LaunchLayer-only or final invoice","project_budget_inr":500,"budget_compliance":"UNVERIFIED_ALLOCATION_COVERAGE_AND_FX" if project_tagged else "UNVERIFIED_NO_PROJECT_ALLOCATION_OR_FX"}
def main():
    p=argparse.ArgumentParser();p.add_argument("--confirm-billing-query",action="store_true");p.add_argument("--output",required=True);p.add_argument("--project-tagged",action="store_true");a=p.parse_args()
    if not a.confirm_billing_query:raise SystemExit("Explicit approval of potentially chargeable Cost Explorer request required")
    import boto3
    from botocore.config import Config
    config=Config(retries={"total_max_attempts":1},connect_timeout=5,read_timeout=15)
    session=boto3.Session()
    if session.client("sts",config=config).get_caller_identity()["Account"]!=ACCOUNT:raise SystemExit("Wrong AWS account")
    try:result=report(session.client("ce",region_name="us-east-1",config=config),datetime.now(timezone.utc),project_tagged=a.project_tagged)
    except Exception as exc:result={"state":"UNAVAILABLE","reason":type(exc).__name__,"budget_compliance":"UNVERIFIED"}
    with open(a.output,"x",encoding="utf-8") as out:json.dump(result,out,indent=2)
    print(json.dumps(result,indent=2))
    if result["state"]!="OBSERVED":raise SystemExit(1)
if __name__=="__main__":main()
