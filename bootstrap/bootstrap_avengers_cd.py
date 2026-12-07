"""One-time owner bootstrap for code-only GitHub Actions deployments.
Never changes existing roles, credentials, functions, or schedules.
"""
import argparse
import json
import re
import boto3
from botocore.exceptions import ClientError

ACCOUNT="197517025619"
REGION="ap-south-1"
ROLE="launchlayer-avengers-github-cd"
POLICY="avengers-code-release-only"
BUCKET="launchlayer-sales-dev-"+ACCOUNT+"-"+REGION
PROVIDER="arn:aws:iam::"+ACCOUNT+":oidc-provider/token.actions.githubusercontent.com"
SUB="repo:shreyo-ghosh@90380532/launchlayer-sales-engine@1486013292:ref:refs/heads/main"
AGENTS=("friday-next","nick-fury","black-widow","doctor-strange","spiderman","iron-man","hawkeye","captain-america","vision")
FUNCTIONS=["arn:aws:lambda:"+REGION+":"+ACCOUNT+":function:launchlayer-"+n for n in AGENTS]
BUCKET_ARN="arn:aws:s3:::"+BUCKET
TRUST={"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Federated":PROVIDER},"Action":"sts:AssumeRoleWithWebIdentity","Condition":{"StringEquals":{"token.actions.githubusercontent.com:aud":"sts.amazonaws.com","token.actions.githubusercontent.com:sub":SUB}}}]}
POL={"Version":"2012-10-17","Statement":[
 {"Effect":"Allow","Action":["lambda:GetFunction","lambda:GetFunctionConfiguration","lambda:UpdateFunctionCode"],"Resource":FUNCTIONS},
 {"Effect":"Allow","Action":["s3:GetBucketVersioning","s3:GetBucketPublicAccessBlock"],"Resource":BUCKET_ARN},
 {"Effect":"Allow","Action":["s3:PutObject","s3:GetObjectVersion"],"Resource":BUCKET_ARN+"/avengers-releases/*"}
]}

def canonical(x):return json.dumps(x,sort_keys=True,separators=(",",":"))
def missing(exc):return exc.response["Error"]["Code"]=="NoSuchEntity"

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--apply",action="store_true");a=p.parse_args()
    s=boto3.Session(region_name=REGION);iam=s.client("iam");s3=s.client("s3")
    identity=s.client("sts").get_caller_identity()
    if identity["Account"]!=ACCOUNT or identity["Arn"].endswith(":root"):
        raise SystemExit("STOP: expected authorized non-root LaunchLayer identity")
    provider=iam.get_open_id_connect_provider(OpenIDConnectProviderArn=PROVIDER)
    if "sts.amazonaws.com" not in provider["ClientIDList"]:raise SystemExit("STOP: existing OIDC audience not verified")
    # Derive no wildcard trust; require the immutable repository subject already used by the existing role.
    prior=iam.get_role(RoleName="launchlayer-sales-dev-github-deploy")["Role"]["AssumeRolePolicyDocument"]
    subjects=[st.get("Condition",{}).get("StringEquals",{}).get("token.actions.githubusercontent.com:sub") for st in prior.get("Statement",[])]
    if SUB.rsplit(":ref:",1)[0]+":environment:production" not in subjects:
        raise SystemExit("STOP: existing repository identity not verified")
    if s3.get_bucket_versioning(Bucket=BUCKET,ExpectedBucketOwner=ACCOUNT).get("Status")!="Enabled":raise SystemExit("STOP: private versioned release bucket required")
    block=s3.get_public_access_block(Bucket=BUCKET,ExpectedBucketOwner=ACCOUNT)["PublicAccessBlockConfiguration"]
    if not all(block.get(k) is True for k in ("BlockPublicAcls","IgnorePublicAcls","BlockPublicPolicy","RestrictPublicBuckets")):raise SystemExit("STOP: release bucket not private")
    try:role=iam.get_role(RoleName=ROLE)["Role"]
    except ClientError as exc:
        if not missing(exc):raise
        role=None
    if role:
        if canonical(role["AssumeRolePolicyDocument"])!=canonical(TRUST) or role.get("PermissionsBoundary"):
            raise SystemExit("STOP: existing role trust/boundary differs; no modification")
        attached=iam.list_attached_role_policies(RoleName=ROLE)
        inline=iam.list_role_policies(RoleName=ROLE)
        if attached.get("IsTruncated") or attached["AttachedPolicies"] or inline.get("IsTruncated") or set(inline["PolicyNames"])-{POLICY}:raise SystemExit("STOP: unexpected existing role permissions")
        if POLICY in inline["PolicyNames"] and canonical(iam.get_role_policy(RoleName=ROLE,PolicyName=POLICY)["PolicyDocument"])!=canonical(POL):
            raise SystemExit("STOP: existing release policy differs; no modification")
    print("PLAN: create dedicated branch-scoped OIDC role and exact code-release policy" if not role else "PLAN: existing role verified; reconcile missing policy only")
    print("Scope: nine existing Lambda code packages, versioned private backups; no IAM writes, invocation, SSM, ledger or Terraform-state permissions in CI")
    if not a.apply:return
    if not role:
        iam.create_role(RoleName=ROLE,AssumeRolePolicyDocument=json.dumps(TRUST),Description="GitHub main branch Avengers code-only releases",MaxSessionDuration=3600)
    if not role or POLICY not in inline["PolicyNames"]:
        iam.put_role_policy(RoleName=ROLE,PolicyName=POLICY,PolicyDocument=json.dumps(POL))
    print("PASS: dedicated OIDC role configured:",ROLE)
    print("No Lambda code, infrastructure, credentials or schedules changed. Run Avengers CI/CD from GitHub Actions.")

if __name__=="__main__":main()
