"""Provision the isolated FRIDAY preview from private SSM and S3 state.

Run only with an authorized non-root AWS administrator. No legacy resource
changes. Secrets never enter the command line or normal output.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import urllib.request
import urllib.error
from botocore.config import Config

import boto3

ACCOUNT = "197517025619"
REGION = "ap-south-1"
BUCKET = f"launchlayer-sales-dev-{ACCOUNT}-{REGION}"
DOMAIN = f"launchlayer-friday-{ACCOUNT}"
PARAMETER = "/launchlayer/friday/sso-oauth"
MODULE = Path(__file__).resolve().parent.parent / "friday-next"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true",
                        help="Apply the validated isolated plan without interactive confirmation")
    parser.add_argument("--executive", action="store_true", help="Update existing FRIDAY chat package and policy; never deploy standalone Spider-Man")
    args = parser.parse_args()
    if not args.executive:
        raise SystemExit("STOP: use --executive for this revision; standalone content deployment is superseded")
    if not shutil.which("terraform"):
        raise SystemExit("STOP: install Terraform 1.13.x from the official distribution")
    session = boto3.Session(region_name=REGION)
    identity = session.client("sts").get_caller_identity()
    if identity["Account"] != ACCOUNT or identity["Arn"].endswith(":root"):
        raise SystemExit("STOP: expected non-root identity in LaunchLayer AWS account")
    s3 = session.client("s3")
    owner = {"ExpectedBucketOwner": ACCOUNT}
    if s3.get_bucket_versioning(Bucket=BUCKET, **owner).get("Status") != "Enabled":
        raise SystemExit("STOP: private versioned state bucket required")
    if not all(s3.get_public_access_block(Bucket=BUCKET, **owner)["PublicAccessBlockConfiguration"].get(k)
               for k in ("BlockPublicAcls", "IgnorePublicAcls", "BlockPublicPolicy", "RestrictPublicBuckets")):
        raise SystemExit("STOP: state bucket must block public access")
    parameter = session.client("ssm").get_parameter(Name=PARAMETER, WithDecryption=True)["Parameter"]
    if parameter["Type"] != "SecureString":
        raise SystemExit("STOP: SSO credential must be a SecureString")
    secret = json.loads(parameter["Value"])
    if not all(isinstance(secret.get(k), str) and secret[k].strip() for k in ("client_id", "client_secret")):
        raise SystemExit("STOP: missing SSO client credentials")
    profile = session.client("bedrock").get_inference_profile(
        inferenceProfileIdentifier="apac.amazon.nova-micro-v1:0")
    if profile.get("status") != "ACTIVE":
        raise SystemExit("STOP: Nova Micro profile unavailable")
    destinations = [x["modelArn"] for x in profile["models"]]
    if not destinations or not all(x.endswith("::foundation-model/amazon.nova-micro-v1:0") for x in destinations):
        raise SystemExit("STOP: unexpected model destinations")
    os.umask(0o077)
    env = {k: v for k,v in os.environ.items() if not k.startswith(("TF_VAR_", "TF_CLI_ARGS", "TF_LOG"))}
    env.update(AWS_REGION=REGION, AWS_DEFAULT_REGION=REGION, TF_IN_AUTOMATION="1",
        TF_VAR_account_id=ACCOUNT, TF_VAR_domain_prefix=DOMAIN,
        TF_VAR_google_client_id=secret["client_id"], TF_VAR_google_client_secret=secret["client_secret"],
        TF_VAR_bedrock_destinations=json.dumps(destinations))
    # Honor the existing explicit free-tier confirmation; never activate billing.
    worker = session.client("lambda").get_function_configuration(FunctionName="launchlayer-sales-dev-worker")
    confirmed = worker.get("Environment", {}).get("Variables", {}).get("GEMINI_FREE_TIER_CONFIRMED") == "true"
    env["TF_VAR_spiderman_gemini_confirmed"] = "true" if confirmed else "false"
    print("Executive integration only; standalone Spider-Man excluded.")
    fn=session.client("lambda",config=Config(retries={"total_max_attempts":1},read_timeout=45))
    for name in ("launchlayer-friday-next","launchlayer-nick-fury","launchlayer-black-widow","launchlayer-doctor-strange","launchlayer-spiderman","launchlayer-iron-man","launchlayer-hawkeye","launchlayer-captain-america","launchlayer-vision"):
        if fn.get_function_configuration(FunctionName=name).get("State")!="Active":
            raise SystemExit("STOP: required existing Lambda not active: "+name)
    def run(*cmd, accept=(0,)):
        # Terraform plan/state output can contain the OAuth client secret.
        # Never emit raw output, including errors. Report only the operation.
        p = subprocess.run(["terraform", *cmd], cwd=MODULE, env=env,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if p.returncode not in accept:
            raise SystemExit("STOP: Terraform " + cmd[0] + " failed; inspect privately, never share raw logs")
        return p.stdout
    with tempfile.TemporaryDirectory(prefix="friday-private-") as directory:
        plan = str(Path(directory) / "preview.tfplan")
        run("init", "-input=false", "-reconfigure",
            "-backend-config=bucket="+BUCKET,
            "-backend-config=key=terraform/friday-next/terraform.tfstate",
            "-backend-config=region="+REGION,
            "-backend-config=encrypt=true", "-backend-config=use_lockfile=true",
            "-backend-config=allowed_account_ids=[\""+ACCOUNT+"\"]")
        run("validate", "-no-color")
        run("plan", "-input=false", "-no-color", "-target=aws_lambda_function.chat", "-out="+plan)
        doc = json.loads(run("show", "-json", plan))
        changes = [(r["address"], r["change"]["actions"])
                   for r in doc.get("resource_changes", []) if r.get("mode") == "managed"]
        if any("delete" in actions for _, actions in changes):
            raise SystemExit("STOP: unexpected deletion or replacement")
        allowed={"aws_lambda_function.chat","aws_lambda_function.signup","aws_iam_role_policy.chat"}
        if any(actions!=["no-op"] and (address not in allowed or actions!=["update"]) for address,actions in changes):
            raise SystemExit("STOP: executive update must modify only existing chat package and chat policy")
        # Signup shares the chat archive. Permit only code-package changes, not its identity settings.
        for change in doc.get("resource_changes",[]):
            if change.get("address")=="aws_lambda_function.signup" and change["change"]["actions"]==["update"]:
                before,after=change["change"]["before"],change["change"]["after"]
                for field in ("function_name","role","handler","runtime","architectures","memory_size","timeout","environment","vpc_config","layers"):
                    if before.get(field)!=after.get(field):
                        raise SystemExit("STOP: signup configuration changed")
        # Cognito identity configuration, standalone content generation and schedules are not in scope.
        print("=== ISOLATED FRIDAY PREVIEW PLAN ===")
        for address, actions in changes:
            print(address, ",".join(actions))
        if not args.apply:
            print("PLAN ONLY. No resources changed.")
            return
        # Explicit --apply authorizes the validated saved plan; no interactive prompt.
        run("apply", "-input=false", "-no-color", plan)
        config = json.loads(run("output", "-json", "public_browser_config"))
        # Only explicitly approved public client configuration fields.
        print("PUBLIC_BROWSER_CONFIG="+json.dumps({k:config[k] for k in ("domain","client_id","endpoint","redirect")}))
        current=fn.get_function_configuration(FunctionName="launchlayer-friday-next")
        if current.get("State")!="Active" or current.get("LastUpdateStatus")!="Successful":
            raise SystemExit("STOP: chat update not confirmed")
        response=fn.invoke(FunctionName="launchlayer-friday-next",InvocationType="RequestResponse",Payload=b'{"action":"friday_executive_preview"}')
        if response.get("FunctionError"):
            raise SystemExit("STOP: executive ledger preview failed")
        report=json.loads(response["Payload"].read())
        if report.get("status") not in ("OBSERVED","NOT_RUN"):
            raise SystemExit("STOP: executive ledger read not verified")
        print("LIVE FRIDAY PREVIEW:",json.dumps({"day":report["day"],"status":report["status"],"workflow":report.get("workflow"),"vision_report_date":(report.get("vision") or {}).get("day"),"agent_states":{a["agent"]:a["status"] for a in report.get("agents",[])}}))
        request=urllib.request.Request(config["endpoint"],data=b'{"action":"executive_status"}',headers={"Content-Type":"application/json"},method="POST")
        try:
            with urllib.request.urlopen(request,timeout=10):
                raise SystemExit("STOP: unauthenticated request was not rejected")
        except urllib.error.HTTPError as exc:
            if exc.code!=401:
                raise SystemExit("STOP: expected HTTP 401; got "+str(exc.code)) from None
        print("PASS: unauthenticated executive status request rejected")
        print("PASS: nine existing Lambda functions active; FRIDAY executive ledger read verified")
        print("NO LEGACY LAMBDA CHANGES; NO EMAILS OR POSTS SENT; NO MODEL CALLS BY PREVIEW")


if __name__ == "__main__":
    main()
