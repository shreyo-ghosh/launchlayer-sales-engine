"""Deploy only Nick Fury in a separate locked Terraform state; no secret values printed."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import urllib.request
import urllib.error
import boto3

ACCOUNT="197517025619"
REGION="ap-south-1"
BUCKET=f"launchlayer-sales-dev-{ACCOUNT}-{REGION}"
API="p42hd7ku10"
CLIENT="6bdf9208s7ck2oefk0uben2qoc"
MODULE=Path(__file__).resolve().parent.parent/"nick-fury"

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--apply",action="store_true")
    parser.add_argument("--black-widow",action="store_true",help="Deploy the Black Widow research handoff")
    args=parser.parse_args()
    if (MODULE/"black_widow.tf").exists() and not args.black_widow:
        raise SystemExit("STOP: this revision includes Black Widow; use --black-widow")
    session=boto3.Session(region_name=REGION)
    caller=session.client("sts").get_caller_identity()
    if caller["Account"]!=ACCOUNT or caller["Arn"].endswith(":root"):
        raise SystemExit("STOP: unexpected account or root identity")
    s3=session.client("s3")
    if s3.get_bucket_versioning(Bucket=BUCKET,ExpectedBucketOwner=ACCOUNT).get("Status")!="Enabled":
        raise SystemExit("STOP: versioned private bucket required")
    block=s3.get_public_access_block(Bucket=BUCKET,ExpectedBucketOwner=ACCOUNT)["PublicAccessBlockConfiguration"]
    if not all(block.get(k) for k in ("BlockPublicAcls","IgnorePublicAcls","BlockPublicPolicy","RestrictPublicBuckets")):
        raise SystemExit("STOP: public access block required")
    api=session.client("apigatewayv2")
    config=api.get_api(ApiId=API)
    if config["ProtocolType"]!="HTTP" or config["Name"]!="launchlayer-friday-next":
        raise SystemExit("STOP: existing FRIDAY API identity mismatch")
    if not api.get_stage(ApiId=API,StageName="$default").get("AutoDeploy"):
        raise SystemExit("STOP: FRIDAY stage is not configured for automatic deployment")
    routes=api.get_routes(ApiId=API)["Items"]
    route=next((r for r in routes if r["RouteKey"]=="POST /chat"),{})
    if route.get("AuthorizationType")!="JWT":
        raise SystemExit("STOP: existing JWT authorizer not verified")
    auth=api.get_authorizer(ApiId=API,AuthorizerId=route["AuthorizerId"])
    jwt=auth.get("JwtConfiguration",{})
    issuer=jwt.get("Issuer","")
    if auth.get("AuthorizerType")!="JWT" or jwt.get("Audience")!=[CLIENT] or not issuer.startswith("https://cognito-idp.ap-south-1.amazonaws.com/ap-south-1_"):
        raise SystemExit("STOP: Google SSO authorizer mismatch")
    for name in ("launchlayer-friday-next","launchlayer-sales-dev-ledger"):
        if session.client("dynamodb").describe_table(TableName=name)["Table"]["TableStatus"]!="ACTIVE":
            raise SystemExit("STOP: required ledger unavailable")
    os.umask(0o077)
    env={k:v for k,v in os.environ.items() if not k.startswith(("TF_VAR_","TF_CLI_ARGS","TF_LOG"))}
    env.update(AWS_REGION=REGION,AWS_DEFAULT_REGION=REGION,TF_IN_AUTOMATION="1",
               TF_VAR_account_id=ACCOUNT,TF_VAR_api_id=API,TF_VAR_authorizer_id=auth["AuthorizerId"],
               TF_VAR_issuer=issuer,TF_VAR_client_id=CLIENT)
    def run(*cmd):
        result=subprocess.run(["terraform",*cmd],cwd=MODULE,env=env,capture_output=True,text=True)
        if result.returncode:
            raise SystemExit("STOP: Terraform "+cmd[0]+" failed; inspect private diagnostics")
        return result.stdout
    with tempfile.TemporaryDirectory(prefix="nick-fury-") as tmp:
        path=str(Path(tmp)/"plan")
        run("init","-input=false","-reconfigure","-backend-config=bucket="+BUCKET,
            "-backend-config=key=terraform/nick-fury/terraform.tfstate","-backend-config=region="+REGION,
            "-backend-config=encrypt=true","-backend-config=use_lockfile=true")
        run("validate","-no-color")
        run("plan","-input=false","-no-color","-out="+path)
        changes=json.loads(run("show","-json",path)).get("resource_changes",[])
        allowed={"aws_cloudwatch_log_group","aws_iam_role","aws_iam_role_policy","aws_lambda_function",
                 "aws_lambda_function_event_invoke_config","aws_cloudwatch_event_rule","aws_lambda_permission",
                 "aws_cloudwatch_event_target","aws_apigatewayv2_integration","aws_apigatewayv2_route"}
        for item in changes:
            if item.get("mode")!="managed":
                continue
            actions=item["change"]["actions"]
            if item["type"] not in allowed or "delete" in actions:
                raise SystemExit("STOP: unexpected change "+item["address"])
            if args.black_widow and actions!=["no-op"] and item["address"] not in {"aws_lambda_function.manager","aws_cloudwatch_log_group.black_widow","aws_iam_role.black_widow","aws_iam_role_policy.black_widow","aws_lambda_function.black_widow","aws_lambda_function_event_invoke_config.black_widow","aws_iam_role_policy.dispatch_research"}:
                raise SystemExit("STOP: unexpected Black Widow change "+item["address"])
            print(item["address"],",".join(actions))
        if not args.apply:
            print("PLAN ONLY")
            return
        approval="DEPLOY BLACK WIDOW" if args.black_widow else "DEPLOY NICK FURY"
        if input("Type "+approval+": ").strip()!=approval:
            raise SystemExit("Cancelled")
        run("apply","-input=false","-no-color",path)
    print("DEPLOYED: Black Widow and Nick Fury research dispatch; legacy agents unchanged" if args.black_widow else "DEPLOYED: Nick Fury only; existing FRIDAY and agents unchanged")
    fn=session.client("lambda")
    response=fn.invoke(FunctionName="launchlayer-nick-fury",InvocationType="RequestResponse",
                       Payload=json.dumps({"action":"nick_fury_tick"}).encode())
    if response.get("FunctionError"):
        raise SystemExit("STOP: Nick Fury live invocation failed; inspect CloudWatch privately")
    result=json.loads(response["Payload"].read())
    if result.get("status")!="MANAGED":
        raise SystemExit("STOP: live manager acceptance failed: "+str(result.get("status")))
    row=session.resource("dynamodb").Table("launchlayer-friday-next").get_item(
        Key={"pk":"nickfury#plan#"+result["day"]},ConsistentRead=True).get("Item",{})
    plan=json.loads(row.get("data","{}"))
    if len(plan.get("tasks",[]))!=8 or len({t["assignment_id"] for t in plan["tasks"]})!=8:
        raise SystemExit("STOP: live assignment ledger verification failed")
    print("PASS: eight unique persisted assignments")
    endpoint=config["ApiEndpoint"]+"/nick-fury"
    request=urllib.request.Request(endpoint,data=b'{"action":"nick_fury_status"}',headers={"Content-Type":"application/json"},method="POST")
    try:
        with urllib.request.urlopen(request,timeout=10):
            raise SystemExit("STOP: unauthenticated request was not rejected")
    except urllib.error.HTTPError as e:
        if e.code!=401:
            raise SystemExit("STOP: expected HTTP 401; got "+str(e.code)) from None
    print("PASS: unauthenticated status request rejected")
    print("LIVE MANAGER RESULT:",json.dumps(result))
    if args.black_widow:
        table=session.resource("dynamodb").Table("launchlayer-friday-next")
        key="nickfury#result#"+result["day"]+"#research"
        if plan["tasks"][0]["status"]=="WAITING":
            print("RESEARCH NOT DUE: scheduled at 07:15 IST; no live research acceptance yet")
        else:
            end=time.monotonic()+65
            record={}
            while time.monotonic()<end:
                item=table.get_item(Key={"pk":key},ConsistentRead=True).get("Item",{})
                record=json.loads(item.get("data","{}"))
                if record.get("status") in ("COMPLETE","BLOCKED","FAILED"):
                    break
                time.sleep(3)
            if record.get("status") not in ("COMPLETE","BLOCKED","FAILED"):
                raise SystemExit("STOP: research result not available; check CloudWatch privately")
            report=record.get("report",{})
            print("LIVE RESEARCH RESULT:",json.dumps({"status":record["status"],"discussions":len(report.get("discussions",[])),"official_updates":len(report.get("official_updates",[])),"buyer_candidates":len(report.get("buyer_candidates",[])),"coverage":report.get("coverage",{}),"reason":record.get("reason")}))
            response=fn.invoke(FunctionName="launchlayer-nick-fury",InvocationType="RequestResponse",Payload=json.dumps({"action":"nick_fury_tick"}).encode())
            if response.get("FunctionError"):
                raise SystemExit("STOP: manager reconciliation failed")
            print("RECONCILED MANAGER:",response["Payload"].read().decode())
            plan=json.loads(table.get_item(Key={"pk":"nickfury#plan#"+result["day"]},ConsistentRead=True)["Item"]["data"])
            if record["status"]=="COMPLETE" and plan["tasks"][0]["status"]=="COMPLETE":
                print("PASS: live research accepted by Nick Fury; strategy status:",plan["tasks"][1]["status"])
            else:
                print("RESEARCH NOT ACCEPTED:",plan["tasks"][0]["status"],"- no fabricated completion")
    print("NO EMAILS SENT; NO POSTS PUBLISHED; NO MODEL CALLS")

if __name__=="__main__":
    main()
