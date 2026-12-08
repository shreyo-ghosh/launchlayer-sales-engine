"""Operator-only live IAM inventory; no secrets, mutations or invocation."""
import json
import boto3
from datetime import datetime,timezone
from botocore.config import Config
ROLES=("launchlayer-avengers-github-cd","launchlayer-sales-dev-github-plan","launchlayer-friday-next","launchlayer-nick-fury","launchlayer-spiderman","launchlayer-hawkeye","launchlayer-vision")
def inventory(iam):
    out={}
    for name in ROLES:
        try:
            role=iam.get_role(RoleName=name)["Role"]
            inline=iam.list_role_policies(RoleName=name);attached=iam.list_attached_role_policies(RoleName=name)
            if inline.get("IsTruncated") or attached.get("IsTruncated"):raise ValueError("incomplete policy listing")
            statements=[]
            for policy in inline["PolicyNames"]:
                for s in iam.get_role_policy(RoleName=name,PolicyName=policy)["PolicyDocument"]["Statement"]:
                    statements.append({"effect":s["Effect"],"actions":s.get("Action"),"resources":s.get("Resource"),"conditional":bool(s.get("Condition"))})
            out[name]={"state":"OBSERVED","inline":statements,"attached_count":len(attached["AttachedPolicies"]),"permissions_boundary_present":bool(role.get("PermissionsBoundary")),"scope":"Policy declarations only, not effective authorization"}
        except Exception as exc:out[name]={"state":"UNAVAILABLE","reason":type(exc).__name__}
    return out
def main():
    s=boto3.Session(region_name="ap-south-1")
    if s.client("sts").get_caller_identity()["Account"]!="197517025619":raise SystemExit("Wrong AWS account")
    print(json.dumps({"observed_at":datetime.now(timezone.utc).isoformat(),"roles":inventory(s.client("iam",config=Config(retries={"total_max_attempts":1},connect_timeout=3,read_timeout=10)))},indent=2))
if __name__=="__main__":main()
