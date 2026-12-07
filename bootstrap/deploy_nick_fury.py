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
    parser.add_argument("--apply",action="store_true",help="Apply the validated saved plan without interactive confirmation")
    parser.add_argument("--black-widow",action="store_true",help="Deploy the Black Widow research handoff")
    parser.add_argument("--doctor-strange",action="store_true",help="Deploy the campaign strategy handoff")
    parser.add_argument("--spiderman",action="store_true",help="Deploy the Gemini content handoff")
    parser.add_argument("--iron-man",action="store_true",help="Deploy technical draft review")
    parser.add_argument("--hawkeye",action="store_true",help="Deploy distribution readiness and explicit company-page publishing")
    parser.add_argument("--captain-america",action="store_true",help="Deploy community monitoring and reply review")
    parser.add_argument("--vision",action="store_true",help="Deploy commercial attribution and analytics")
    parser.add_argument("--buyer-upgrade",action="store_true",help="Upgrade only Black Widow and manager buyer discovery")
    args=parser.parse_args()
    if args.buyer_upgrade:
        if any((args.black_widow,args.doctor_strange,args.spiderman,args.iron_man,args.hawkeye,args.captain_america,args.vision)):
            raise SystemExit("STOP: buyer upgrade must be used alone")
        args.vision=True
    if (MODULE/"vision.tf").exists() and not args.vision:
        raise SystemExit("STOP: this revision includes Vision; use --vision")
    if (MODULE/"captain_america.tf").exists() and not (args.captain_america or args.vision):
        raise SystemExit("STOP: this revision includes Captain America; use --captain-america")
    if (MODULE/"hawkeye.tf").exists() and not (args.hawkeye or args.captain_america or args.vision):
        raise SystemExit("STOP: this revision includes Hawkeye; use --hawkeye")
    if (MODULE/"iron_man.tf").exists() and not (args.iron_man or args.hawkeye or args.captain_america or args.vision):
        raise SystemExit("STOP: this revision includes Iron Man; use --iron-man")
    if (MODULE/"spiderman.tf").exists() and not (args.spiderman or args.iron_man or args.hawkeye or args.captain_america or args.vision):
        raise SystemExit("STOP: this revision includes Spider-Man; use --spiderman")
    if (MODULE/"doctor_strange.tf").exists() and not (args.doctor_strange or args.spiderman or args.iron_man or args.hawkeye or args.captain_america or args.vision):
        raise SystemExit("STOP: this revision includes Doctor Strange; use --doctor-strange")
    if (MODULE/"black_widow.tf").exists() and not (args.black_widow or args.doctor_strange or args.spiderman or args.iron_man or args.hawkeye or args.captain_america or args.vision):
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
    if args.doctor_strange or args.spiderman or args.iron_man or args.hawkeye or args.captain_america or args.vision:
        profile=session.client("bedrock").get_inference_profile(inferenceProfileIdentifier="apac.amazon.nova-micro-v1:0")
        destinations=[x["modelArn"] for x in profile.get("models",[])]
        if profile.get("status")!="ACTIVE" or not destinations or not all(x.endswith("::foundation-model/amazon.nova-micro-v1:0") for x in destinations):
            raise SystemExit("STOP: Nova Micro inference profile unavailable")
        env["TF_VAR_strategy_bedrock_destinations"]=json.dumps(destinations)
    if args.iron_man or args.hawkeye or args.captain_america or args.vision:
        try:
            prior=session.client("lambda").get_function_configuration(FunctionName="launchlayer-spiderman")
        except session.client("lambda").exceptions.ResourceNotFoundException:
            raise SystemExit("STOP: deploy Spider-Man with its previous pinned script first") from None
        if prior.get("State")!="Active" or prior.get("Environment",{}).get("Variables",{}).get("GEMINI_FREE_TIER_CONFIRMED")!="true":
            raise SystemExit("STOP: Spider-Man must be active with its existing cost guard")
        env["TF_VAR_spiderman_gemini_confirmed"]="true"
    if args.spiderman and not (args.iron_man or args.hawkeye or args.captain_america or args.vision):
        worker=session.client("lambda").get_function_configuration(FunctionName="launchlayer-sales-dev-worker")
        confirmed=worker.get("Environment",{}).get("Variables",{}).get("GEMINI_FREE_TIER_CONFIRMED")=="true"
        if not confirmed:
            raise SystemExit("STOP: existing Gemini free-tier confirmation is not enabled; no model charges authorized")
        secret=session.client("ssm").get_parameter(Name="/launchlayer/gemini/api-key",WithDecryption=True)["Parameter"]
        if secret["Type"]!="SecureString" or not secret["Value"].strip():
            raise SystemExit("STOP: secure Gemini credential missing")
        del secret
        events=session.client("events")
        try:
            previous=events.describe_rule(Name="launchlayer-friday-next-spiderman")
        except events.exceptions.ResourceNotFoundException:
            previous={}
        if previous.get("State","").startswith("ENABLED"):
            raise SystemExit("STOP: standalone Spider-Man schedule is still enabled; reconcile duplicate generation first")
        env["TF_VAR_spiderman_gemini_confirmed"]="true"
        print("PASS: existing Gemini free-tier confirmation and SecureString credential")
    if args.hawkeye or args.captain_america or args.vision:
        prior=session.client("lambda").get_function_configuration(FunctionName="launchlayer-iron-man")
        if prior.get("State")!="Active":
            raise SystemExit("STOP: Iron Man must be deployed first")
        secret=session.client("ssm").get_parameter(Name="/launchlayer/publora/secure-key",WithDecryption=True)["Parameter"]
        if secret["Type"]!="SecureString" or not secret["Value"].strip():
            raise SystemExit("STOP: Publora SecureString unavailable")
        del secret
    if args.captain_america or args.vision:
        prior=session.client("lambda").get_function_configuration(FunctionName="launchlayer-hawkeye")
        if prior.get("State")!="Active":
            raise SystemExit("STOP: Hawkeye must be deployed first")
    if args.vision:
        prior=session.client("lambda").get_function_configuration(FunctionName="launchlayer-captain-america")
        if prior.get("State")!="Active":
            raise SystemExit("STOP: Captain America must be deployed first")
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
            if args.buyer_upgrade and actions!=["no-op"] and (actions!=["update"] or item["address"] not in {"aws_lambda_function.manager","aws_iam_role_policy.manager","aws_lambda_function.black_widow","aws_iam_role_policy.black_widow"}):
                print("SAFE PLAN BLOCKER:",item["address"],actions,flush=True)
                raise SystemExit("STOP: unexpected buyer upgrade change")
            if args.vision and not args.buyer_upgrade and actions!=["no-op"] and item["address"] not in {"aws_lambda_function.manager","aws_cloudwatch_log_group.vision","aws_iam_role.vision","aws_iam_role_policy.vision","aws_lambda_function.vision","aws_lambda_function_event_invoke_config.vision","aws_iam_role_policy.dispatch_attribution"}:
                raise SystemExit("STOP: unexpected Vision change "+item["address"])
            if args.captain_america and not args.vision and actions!=["no-op"] and item["address"] not in {"aws_lambda_function.manager","aws_cloudwatch_log_group.captain_america","aws_iam_role.captain_america","aws_iam_role_policy.captain_america","aws_lambda_function.captain_america","aws_lambda_function_event_invoke_config.captain_america","aws_iam_role_policy.dispatch_engagement"}:
                raise SystemExit("STOP: unexpected Captain America change "+item["address"])
            if args.hawkeye and not (args.captain_america or args.vision) and actions!=["no-op"] and item["address"] not in {"aws_lambda_function.manager","aws_iam_role_policy.manager","aws_cloudwatch_log_group.hawkeye","aws_iam_role.hawkeye","aws_iam_role_policy.hawkeye","aws_lambda_function.hawkeye","aws_lambda_function_event_invoke_config.hawkeye","aws_iam_role_policy.dispatch_delivery"}:
                raise SystemExit("STOP: unexpected Hawkeye change "+item["address"])
            if args.iron_man and not (args.hawkeye or args.captain_america or args.vision) and actions!=["no-op"] and item["address"] not in {"aws_lambda_function.manager","aws_cloudwatch_log_group.iron_man","aws_iam_role.iron_man","aws_iam_role_policy.iron_man","aws_lambda_function.iron_man","aws_lambda_function_event_invoke_config.iron_man","aws_iam_role_policy.dispatch_quality"}:
                raise SystemExit("STOP: unexpected Iron Man change "+item["address"])
            if args.spiderman and not (args.iron_man or args.hawkeye or args.captain_america or args.vision) and actions!=["no-op"] and item["address"] not in {"aws_lambda_function.manager","aws_cloudwatch_log_group.spiderman","aws_iam_role.spiderman","aws_iam_role_policy.spiderman","aws_lambda_function.spiderman","aws_lambda_function_event_invoke_config.spiderman","aws_iam_role_policy.dispatch_content"}:
                raise SystemExit("STOP: unexpected Spider-Man change "+item["address"])
            if args.doctor_strange and not (args.spiderman or args.iron_man or args.hawkeye or args.captain_america or args.vision) and actions!=["no-op"] and item["address"] not in {"aws_lambda_function.manager","aws_cloudwatch_log_group.doctor_strange","aws_iam_role.doctor_strange","aws_iam_role_policy.doctor_strange","aws_lambda_function.doctor_strange","aws_lambda_function_event_invoke_config.doctor_strange","aws_iam_role_policy.dispatch_strategy"}:
                raise SystemExit("STOP: unexpected Doctor Strange change "+item["address"])
            if args.black_widow and not (args.doctor_strange or args.spiderman or args.iron_man or args.hawkeye or args.captain_america or args.vision) and actions!=["no-op"] and item["address"] not in {"aws_lambda_function.manager","aws_cloudwatch_log_group.black_widow","aws_iam_role.black_widow","aws_iam_role_policy.black_widow","aws_lambda_function.black_widow","aws_lambda_function_event_invoke_config.black_widow","aws_iam_role_policy.dispatch_research"}:
                raise SystemExit("STOP: unexpected Black Widow change "+item["address"])
            print(item["address"],",".join(actions))
        if not args.apply:
            print("PLAN ONLY")
            return
        # Explicit --apply authorizes the validated saved plan; no interactive prompt.
        run("apply","-input=false","-no-color",path)
    print("DEPLOYED: independent buyer discovery; other specialists unchanged" if args.buyer_upgrade else "DEPLOYED: Vision and independent attribution dispatch; other specialists unchanged" if args.vision else "DEPLOYED: Captain America and independent manager engagement dispatch; other specialists unchanged" if args.captain_america else "DEPLOYED: Hawkeye and manager read-only distribution checks; other specialists unchanged" if args.hawkeye else "DEPLOYED: Iron Man and manager quality dispatch; previous specialists unchanged" if args.iron_man else "DEPLOYED: Spider-Man and manager content dispatch; existing specialists unchanged" if args.spiderman else "DEPLOYED: Doctor Strange and manager strategy dispatch; Black Widow and legacy agents unchanged" if args.doctor_strange else "DEPLOYED: Black Widow and Nick Fury research dispatch; legacy agents unchanged" if args.black_widow else "DEPLOYED: Nick Fury only; existing FRIDAY and agents unchanged")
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
    if args.black_widow and not (args.spiderman or args.iron_man or args.hawkeye or args.captain_america or args.vision):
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
    if args.doctor_strange and not (args.spiderman or args.iron_man or args.hawkeye or args.captain_america or args.vision):
        table=session.resource("dynamodb").Table("launchlayer-friday-next")
        day=result["day"]
        key="nickfury#result#"+day+"#strategy"
        if plan["tasks"][0]["status"]!="COMPLETE":
            print("STRATEGY NOT READY: accepted research required; live acceptance pending")
        elif plan["tasks"][1]["status"]=="WAITING":
            print("STRATEGY NOT DUE: scheduled at 08:00 IST; live acceptance pending")
        else:
            end=time.monotonic()+65
            record={}
            while time.monotonic()<end:
                row=table.get_item(Key={"pk":key},ConsistentRead=True).get("Item",{})
                record=json.loads(row.get("data","{}"))
                if record.get("status") in ("COMPLETE","BLOCKED","FAILED"):
                    break
                time.sleep(2)
            if record.get("status") not in ("COMPLETE","BLOCKED","FAILED"):
                raise SystemExit("STOP: strategy result unavailable; inspect CloudWatch privately")
            brief=record.get("brief",{})
            print("LIVE STRATEGY RESULT:",json.dumps({"status":record["status"],"topic":brief.get("selected_signal",{}).get("topic"),
                 "audience":brief.get("audience"),"offer":brief.get("offer"),"channels":list(brief.get("channels",{})),
                 "objective":brief.get("campaign_objective"),"mode":brief.get("strategy_mode"),"model":brief.get("model"),"history_observations":brief.get("measurement",{}).get("available_observations"),"reason":record.get("reason")}))
            response=fn.invoke(FunctionName="launchlayer-nick-fury",InvocationType="RequestResponse",Payload=json.dumps({"action":"nick_fury_tick"}).encode())
            if response.get("FunctionError"):
                raise SystemExit("STOP: manager reconciliation failed")
            print("RECONCILED MANAGER:",response["Payload"].read().decode())
            plan=json.loads(table.get_item(Key={"pk":"nickfury#plan#"+day},ConsistentRead=True)["Item"]["data"])
            if record["status"]=="COMPLETE" and plan["tasks"][1]["status"]=="COMPLETE" and brief.get("strategy_mode")=="NOVA_HYBRID":
                print("PASS: live campaign strategy accepted by Nick Fury; content status:",plan["tasks"][2]["status"])
            else:
                print("HYBRID ACCEPTANCE PENDING:",plan["tasks"][1]["status"],"- existing rules-only results are preserved; next eligible daily assignment will use Nova")
    if args.spiderman and not (args.iron_man or args.hawkeye or args.captain_america or args.vision):
        table=session.resource("dynamodb").Table("launchlayer-friday-next")
        day=result["day"]
        key="nickfury#result#"+day+"#content"
        if plan["tasks"][1]["status"]!="COMPLETE":
            print("CONTENT NOT READY: accepted strategy required; live acceptance pending")
        elif plan["tasks"][2]["status"]=="WAITING":
            print("CONTENT NOT DUE: scheduled at 08:30 IST; live acceptance pending")
        else:
            end=time.monotonic()+100
            record={}
            while time.monotonic()<end:
                row=table.get_item(Key={"pk":key},ConsistentRead=True).get("Item",{})
                record=json.loads(row.get("data","{}"))
                if record.get("status") in ("COMPLETE","BLOCKED","FAILED"):
                    break
                time.sleep(3)
            if record.get("status") not in ("COMPLETE","BLOCKED","FAILED"):
                raise SystemExit("STOP: content result unavailable; inspect CloudWatch privately")
            e=record.get("evidence",{})
            print("LIVE CONTENT RESULT:",json.dumps({"status":record["status"],"provider":e.get("provider"),"model":e.get("model"),
                "draft_count":len(record.get("drafts",[])),"channels":e.get("channels"),"reason":record.get("reason"),"http_status":record.get("http_status")}))
            response=fn.invoke(FunctionName="launchlayer-nick-fury",InvocationType="RequestResponse",Payload=json.dumps({"action":"nick_fury_tick"}).encode())
            if response.get("FunctionError"):
                raise SystemExit("STOP: manager reconciliation failed")
            print("RECONCILED MANAGER:",response["Payload"].read().decode())
            plan=json.loads(table.get_item(Key={"pk":"nickfury#plan#"+day},ConsistentRead=True)["Item"]["data"])
            if record["status"]=="COMPLETE" and plan["tasks"][2]["status"]=="COMPLETE" and e.get("provider")=="Gemini":
                print("PASS: live Gemini drafts accepted by Nick Fury; quality status:",plan["tasks"][3]["status"])
            else:
                print("CONTENT NOT ACCEPTED:",plan["tasks"][2]["status"],"- no fabricated completion")
    if args.iron_man and not (args.hawkeye or args.captain_america or args.vision):
        table=session.resource("dynamodb").Table("launchlayer-friday-next")
        day=result["day"]
        if plan["tasks"][2]["status"]!="COMPLETE":
            print("QUALITY NOT READY: accepted Gemini drafts required; live acceptance pending")
        elif plan["tasks"][3]["status"]=="WAITING":
            print("QUALITY NOT DUE: scheduled at 09:30 IST; live acceptance pending")
        else:
            key="nickfury#result#"+day+"#quality"
            end=time.monotonic()+95
            record={}
            while time.monotonic()<end:
                row=table.get_item(Key={"pk":key},ConsistentRead=True).get("Item",{})
                record=json.loads(row.get("data","{}"))
                if record.get("status") in ("COMPLETE","BLOCKED","FAILED"):
                    break
                time.sleep(3)
            if record.get("status") not in ("COMPLETE","BLOCKED","FAILED"):
                raise SystemExit("STOP: quality result unavailable; inspect CloudWatch privately")
            review=record.get("review",{})
            print("LIVE QUALITY RESULT:",json.dumps({"status":record["status"],"outcome":review.get("outcome"),"channels":[{"channel":x["channel"],"outcome":x["outcome"],"checks":len(x["checks"]),"issues":len(x["issues"])} for x in review.get("channels",[])],"coverage":record.get("coverage",{}),"reason":record.get("reason")}))
            response=fn.invoke(FunctionName="launchlayer-nick-fury",InvocationType="RequestResponse",Payload=json.dumps({"action":"nick_fury_tick"}).encode())
            if response.get("FunctionError"):
                raise SystemExit("STOP: manager reconciliation failed")
            print("RECONCILED MANAGER:",response["Payload"].read().decode())
            plan=json.loads(table.get_item(Key={"pk":"nickfury#plan#"+day},ConsistentRead=True)["Item"]["data"])
            if record["status"]=="COMPLETE" and plan["tasks"][3]["status"]=="COMPLETE":
                print("PASS: live review accepted by Nick Fury; owner approval status:",plan["tasks"][4]["status"])
            elif review.get("outcome")=="REVISE" and plan["tasks"][3]["status"]=="BLOCKED" and plan["tasks"][5]["status"]!="ASSIGNED":
                print("PASS: live reviewer requested revisions; publication correctly blocked")
            else:
                print("QUALITY ACCEPTANCE PENDING:",plan["tasks"][3]["status"])
    if args.hawkeye and not (args.captain_america or args.vision):
        day=result["day"]
        response=fn.invoke(FunctionName="launchlayer-hawkeye",InvocationType="RequestResponse",Payload=json.dumps({"action":"hawkeye_preflight","day":day}).encode())
        if response.get("FunctionError"):
            raise SystemExit("STOP: Hawkeye live preflight failed")
        report=json.loads(response["Payload"].read())
        print("LIVE HAWKEYE PREFLIGHT:",json.dumps(report))
        if report.get("status")=="CHECKED":
            print("PASS: live account and quota checks; no public submission")
        else:
            print("HAWKEYE PREFLIGHT NOT ACCEPTED")
        print("NO EMAILS SENT; NO POSTS PUBLISHED BY DEPLOYMENT; NO AUTOMATIC PUBLICATION ENABLED")
    elif args.captain_america and not args.vision:
        table=session.resource("dynamodb").Table("launchlayer-friday-next")
        day=result["day"]
        if plan["tasks"][6]["status"]=="WAITING":
            print("ENGAGEMENT NOT DUE: scheduled at 13:00 IST; live acceptance pending")
        else:
            key="nickfury#result#"+day+"#engagement"
            end=time.monotonic()+110
            record={}
            while time.monotonic()<end:
                row=table.get_item(Key={"pk":key},ConsistentRead=True).get("Item",{})
                record=json.loads(row.get("data","{}"))
                if record.get("status") in ("COMPLETE","BLOCKED","FAILED"):
                    break
                time.sleep(3)
            if record.get("status") not in ("COMPLETE","BLOCKED","FAILED"):
                raise SystemExit("STOP: engagement result unavailable")
            report=record.get("report",{})
            print("LIVE ENGAGEMENT RESULT:",json.dumps({"status":record["status"],"coverage":report.get("coverage",{}),"review_queue":len(report.get("candidates",[])),"buyer_candidates":report.get("buyer_candidates"),"qualified_leads":report.get("qualified_leads"),"replies_sent":report.get("replies_sent"),"reason":record.get("reason")}))
            response=fn.invoke(FunctionName="launchlayer-nick-fury",InvocationType="RequestResponse",Payload=json.dumps({"action":"nick_fury_tick"}).encode())
            if response.get("FunctionError"):
                raise SystemExit("STOP: manager reconciliation failed")
            print("RECONCILED MANAGER:",response["Payload"].read().decode())
            plan=json.loads(table.get_item(Key={"pk":"nickfury#plan#"+day},ConsistentRead=True)["Item"]["data"])
            if record["status"]=="COMPLETE" and plan["tasks"][6]["status"]=="COMPLETE":
                print("PASS: live engagement review accepted by Nick Fury")
            else:
                print("ENGAGEMENT ACCEPTANCE PENDING:",plan["tasks"][6]["status"])
        print("NO EMAILS SENT; NO POSTS OR REPLIES PUBLISHED BY DEPLOYMENT")
    elif args.buyer_upgrade:
        table=session.resource("dynamodb").Table("launchlayer-friday-next")
        day=result["day"]
        key="nickfury#buyers#"+day+"#v2"
        # A manual first observation is explicitly read-only at external sources.
        if not table.get_item(Key={"pk":key},ConsistentRead=True).get("Item"):
            from botocore.config import Config
            client=session.client("lambda",config=Config(retries={"total_max_attempts":1},read_timeout=65))
            response=client.invoke(FunctionName="launchlayer-black-widow",InvocationType="RequestResponse",Payload=json.dumps({"action":"black_widow_buyers","day":day}).encode())
            if response.get("FunctionError"):
                raise SystemExit("STOP: buyer discovery invocation failed")
        end=time.monotonic()+65
        record={}
        while time.monotonic()<end:
            record=json.loads(table.get_item(Key={"pk":key},ConsistentRead=True).get("Item",{}).get("data","{}"))
            if record.get("status") in ("OBSERVED","BLOCKED"):
                break
            time.sleep(2)
        report=record.get("report",{})
        coverage=report.get("coverage",{})
        print("LIVE BUYER DISCOVERY:",json.dumps({"status":record.get("status"),"candidates":len(report.get("candidates",[])),"queries_available":sum(v=="OK" for v in coverage.values()),"queries_total":len(coverage)}))
        if record.get("status")!="OBSERVED":
            raise SystemExit("STOP: live buyer discovery not accepted; no outbound actions")
        print("PASS: independent buyer discovery observation persisted; no emails or posts sent")
    elif args.vision:
        table=session.resource("dynamodb").Table("launchlayer-friday-next")
        day=result["day"]
        if plan["tasks"][7]["status"]=="WAITING":
            preview=fn.invoke(FunctionName="launchlayer-vision",InvocationType="RequestResponse",Payload=json.dumps({"action":"vision_preview","day":day}).encode())
            if preview.get("FunctionError"):
                raise SystemExit("STOP: Vision live read-only preview failed")
            report=json.loads(preview["Payload"].read())
            print("LIVE VISION PREVIEW:",json.dumps(report))
            if report.get("status")=="PREVIEW" and any(x.get("state")=="OBSERVED" for x in report.get("coverage",{}).values()):
                print("PASS: live commercial source observed; scheduled assignment remains WAITING until 17:00 IST")
            else:
                print("VISION LIVE SOURCE ACCEPTANCE PENDING")
        else:
            key="nickfury#result#"+day+"#attribution"
            end=time.monotonic()+75
            record={}
            while time.monotonic()<end:
                row=table.get_item(Key={"pk":key},ConsistentRead=True).get("Item",{})
                record=json.loads(row.get("data","{}"))
                if record.get("status") in ("COMPLETE","BLOCKED","FAILED"):
                    break
                time.sleep(3)
            if record.get("status") not in ("COMPLETE","BLOCKED","FAILED"):
                raise SystemExit("STOP: attribution result unavailable")
            report=record.get("report",{})
            print("LIVE VISION RESULT:",json.dumps({"status":record["status"],"coverage":report.get("coverage",{}),"campaigns":len(report.get("campaigns",[])),"matured_observations":len(report.get("metrics",[])),"ledger_state":report.get("ledger_state"),"reason":record.get("reason")}))
            response=fn.invoke(FunctionName="launchlayer-nick-fury",InvocationType="RequestResponse",Payload=json.dumps({"action":"nick_fury_tick"}).encode())
            if response.get("FunctionError"):
                raise SystemExit("STOP: manager reconciliation failed")
            print("RECONCILED MANAGER:",response["Payload"].read().decode())
            plan=json.loads(table.get_item(Key={"pk":"nickfury#plan#"+day},ConsistentRead=True)["Item"]["data"])
            if record["status"]=="COMPLETE" and plan["tasks"][7]["status"]=="COMPLETE":
                print("PASS: live attribution accepted by Nick Fury")
            else:
                print("VISION ACCEPTANCE PENDING:",plan["tasks"][7]["status"])
        print("NO EMAILS SENT; NO POSTS PUBLISHED; NO CRM OR CALENDAR WRITES")
    else:
        print("NO EMAILS SENT; NO POSTS PUBLISHED; REVIEW MODEL CALL BOUNDED TO ONE PER ASSIGNMENT" if args.iron_man else "NO EMAILS SENT; NO POSTS PUBLISHED; GEMINI CALL BOUNDED TO ONE PER ASSIGNMENT" if args.spiderman else "NO EMAILS SENT; NO POSTS PUBLISHED; STRATEGY MODEL CALL BOUNDED TO ONE PER ASSIGNMENT" if args.doctor_strange else "NO EMAILS SENT; NO POSTS PUBLISHED; NO MODEL CALLS")

if __name__=="__main__":
    main()
