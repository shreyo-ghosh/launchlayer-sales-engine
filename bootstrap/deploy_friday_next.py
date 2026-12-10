"""Provision the isolated FRIDAY preview from private SSM and S3 state.

Run only with an authorized non-root AWS administrator. No legacy resource
changes. Secrets never enter the command line or normal output.
"""
import argparse
from contextlib import contextmanager
import json
import os
import re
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
STATE_KEY = "terraform/friday-next/terraform.tfstate"


def diagnostic_category(stdout,stderr):
    # Classify locally; never echo Terraform output, which can include secrets.
    value=(stdout+"\n"+stderr).lower()
    checks=(
        (("no space left on device","disk quota exceeded"),"DISK_SPACE"),
        (("invalid backend configuration argument","invalid backend configuration","invalid value for input variable","invalid expression"),"BACKEND_CONFIGURATION"),
        (("unsupported terraform core version","unsupported terraform version"),"TERRAFORM_VERSION"),
        (("accessdenied","access denied","statuscode: 403","status code: 403","forbidden"),"AWS_ACCESS_DENIED"),
        (("expiredtoken","expired token","invalidclienttokenid","no valid credential sources","unable to locate credentials"),"AWS_CREDENTIALS"),
        (("error acquiring the state lock","conditionalcheckfailedexception","preconditionfailed"),"STATE_LOCK"),
        (("failed to query available provider packages","failed to install provider","could not retrieve the list of available versions","failed to download provider","registry.terraform.io","releases.hashicorp.com"),"PROVIDER_INSTALL_OR_NETWORK"),
        (("backend initialization required","backend configuration changed"),"BACKEND_RECONFIGURATION"),
        (("timeout","deadline exceeded","connection reset","temporary failure in name resolution"),"NETWORK_TIMEOUT"),
    )
    for needles,label in checks:
        if any(n in value for n in needles):return label
    return "UNCLASSIFIED"


def backend_config():
    # Use typed HCL for list-valued settings instead of CLI string coercion.
    return "\n".join((f"bucket = {json.dumps(BUCKET)}",f"key = {json.dumps(STATE_KEY)}",f"region = {json.dumps(REGION)}",
        "encrypt = true","use_lockfile = true",f"allowed_account_ids = [{json.dumps(ACCOUNT)}]"))+"\n"



@contextmanager
def preserve_identity():
    # Release-local override only. Normal infrastructure reconciliation remains
    # unchanged. Neither Google provider details nor signup code are in scope.
    path=MODULE/"executive_release_override.tf"
    with path.open("x",encoding="utf-8") as handle:
        handle.write('resource "aws_cognito_identity_provider" "google" {\n  lifecycle {\n    ignore_changes = [provider_details]\n  }\n}\nresource "aws_lambda_function" "signup" {\n  lifecycle {\n    ignore_changes = [filename, source_code_hash]\n  }\n}\n')
    try:
        yield
    finally:
        path.unlink()


def function_settings(config):
    # Exclude revision, code metadata, status and other transient API fields.
    fields=("FunctionName","Runtime","Role","Handler","Timeout","MemorySize","Architectures",
        "Environment","VpcConfig","Layers","EphemeralStorage","LoggingConfig","TracingConfig",
        "KMSKeyArn","DeadLetterConfig","FileSystemConfigs","PackageType","SnapStart","Description")
    return {k:config.get(k) for k in fields}


def known_difference(before,after,unknown):
    # Computed attributes can be unknown while planning a code update.
    if unknown is True:
        return False
    if isinstance(before,dict) and isinstance(after,dict):
        return any(known_difference(before.get(k),after.get(k),unknown.get(k,False) if isinstance(unknown,dict) else False) for k in set(before)|set(after))
    if isinstance(before,list) and isinstance(after,list) and len(before)==len(after):
        return any(known_difference(a,b,unknown[i] if isinstance(unknown,list) and i<len(unknown) else False) for i,(a,b) in enumerate(zip(before,after)))
    return before!=after


ANALYTICS_ENV=("ANALYTICS_LIVE_ENABLED","ANALYTICS_OWNER")
OWNER_PATTERN=re.compile(r"user#[A-Za-z0-9_-]{1,128}")


def has_unknown(v):
    return v is True or (isinstance(v,dict) and any(has_unknown(x) for x in v.values())) or (isinstance(v,list) and any(has_unknown(x) for x in v))


def expected_analytics_env(owner):
    # Live analytics is on exactly when an owner was supplied at apply time.
    return {"ANALYTICS_LIVE_ENABLED":"true" if owner else "false","ANALYTICS_OWNER":owner}


def environment_parts(value):
    # Terraform JSON holds at most one {"variables": {...}} block. Messages never carry values.
    if value is None or value==[]:
        return {},{}
    if not isinstance(value,list) or len(value)!=1 or not isinstance(value[0],dict):
        raise SystemExit("STOP: unexpected FRIDAY environment shape")
    rest=dict(value[0]);variables=rest.pop("variables",None) or {}
    if not isinstance(variables,dict) or not all(isinstance(k,str) and isinstance(v,str) for k,v in variables.items()):
        raise SystemExit("STOP: unresolved FRIDAY environment value")
    return variables,rest


def assert_environment(before,after,unknown,owner):
    """Allow only the two analytics variables, set exactly from the owner supplied at apply time."""
    if has_unknown(unknown):
        raise SystemExit("STOP: unresolved FRIDAY environment value")
    if owner and not OWNER_PATTERN.fullmatch(owner):
        raise SystemExit("STOP: ANALYTICS_OWNER must look like user#<subject>")
    old,old_rest=environment_parts(before);new,new_rest=environment_parts(after)
    if old_rest!=new_rest:
        raise SystemExit("STOP: unexpected FRIDAY environment change")
    for key in set(old)|set(new):
        if key not in ANALYTICS_ENV and ((key in old)!=(key in new) or old.get(key)!=new.get(key)):
            raise SystemExit("STOP: unrelated FRIDAY environment variable changed")
    for key,value in expected_analytics_env(owner).items():
        if key in new:
            mismatch=new[key]!=value
        else:
            mismatch=bool(owner) or key in old  # missing is fine only when off and never set
        if mismatch:
            raise SystemExit("STOP: analytics environment does not match the owner supplied at apply time")
    return dict(new)


def verify_owner(owner,daredevil_config):
    # The owner must be the one Daredevil already uses; the value is never printed.
    if not owner:
        return
    live=((daredevil_config or {}).get("Environment") or {}).get("Variables",{}).get("NATIVE_CRM_OWNER")
    if not live or live!=owner:
        raise SystemExit("STOP: ANALYTICS_OWNER does not match the live Daredevil owner")


def expected_after_apply(before,planned_env):
    # Pre-apply settings with the environment replaced by exactly the variables the plan allowed.
    out=json.loads(json.dumps(function_settings(before)))
    out["Environment"]={"Variables":dict(planned_env)}
    return out


def assert_code_only(change,owner=""):
    """Return the planned environment variables (what the chat Lambda will have after apply)."""
    planned_env=None
    before=change["before"];after=change["after"];unknown=change.get("after_unknown") or {}
    package_fields={"filename","source_code_hash"}
    computed={"last_modified","code_sha256","source_code_size","version","qualified_arn","qualified_invoke_arn","signing_job_arn","signing_profile_version_arn","architectures","ephemeral_storage","logging_config","tracing_config"}
    # Any known difference outside code and computed metadata is a blocker.
    # Runtime configuration fields are still compared when their values are known.
    metadata=computed-{"architectures","ephemeral_storage","logging_config","tracing_config"}
    for k in sorted(set(before)|set(after)|set(unknown)):
        if k in package_fields or k in metadata:
            continue
        u=unknown.get(k,False)
        if k=="environment":
            planned_env=assert_environment(before.get(k),after.get(k),u,owner)
            continue
        if known_difference(before.get(k),after.get(k),u):
            raise SystemExit("STOP: unexpected FRIDAY configuration field "+k)
        if u and k not in computed:
            # An empty nested unknown map/list is not an unknown value.
            if has_unknown(u):
                raise SystemExit("STOP: unresolved FRIDAY configuration field "+k)
    if planned_env is None:
        raise SystemExit("STOP: FRIDAY environment was not checked")
    return planned_env


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true",
                        help="Apply the validated isolated plan without interactive confirmation")
    parser.add_argument("--executive", action="store_true", help="Update existing FRIDAY chat package and policy; never deploy standalone Spider-Man")
    parser.add_argument("--analytics-off", action="store_true", help="Explicitly switch live analytics off (required when it is on and no ANALYTICS_OWNER is given)")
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
    # Do not initialize an empty state or accidentally recreate the existing installation.
    try:
        obj=s3.head_object(Bucket=BUCKET,Key=STATE_KEY,ExpectedBucketOwner=ACCOUNT)
        if obj.get("ContentLength",0)<=0:
            raise SystemExit("STOP: existing FRIDAY remote state is empty")
    except Exception:
        raise SystemExit("STOP: existing FRIDAY remote state could not be verified (no state changes)") from None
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
        TF_VAR_bedrock_destinations=json.dumps(destinations),
        TF_VAR_analytics_owner=os.environ.get("ANALYTICS_OWNER", ""))
    # The owner is the only value that turns live analytics on; it is never committed to git.
    if env["TF_VAR_analytics_owner"] and not re.fullmatch(r"user#[A-Za-z0-9_-]{1,128}", env["TF_VAR_analytics_owner"]):
        raise SystemExit("STOP: ANALYTICS_OWNER must look like user#<subject>")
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
            category=diagnostic_category(p.stdout,p.stderr)
            free=shutil.disk_usage(MODULE).free//(1024*1024)
            print(f"SAFE DIAGNOSTIC: operation={cmd[0]} category={category} exit={p.returncode} free_disk_mib={free}",flush=True)
            raise SystemExit("STOP: Terraform "+cmd[0]+" failed; share only the SAFE DIAGNOSTIC line")
        return p.stdout
    chat_before=fn.get_function_configuration(FunctionName="launchlayer-friday-next")
    signup_before=fn.get_function_configuration(FunctionName="launchlayer-friday-next-signup")
    if chat_before.get("Handler")!="chat.handler" or signup_before.get("Handler")!="chat.signup":
        raise SystemExit("STOP: existing FRIDAY handler identity mismatch")
    owner=env["TF_VAR_analytics_owner"]
    if owner:
        verify_owner(owner,fn.get_function_configuration(FunctionName="launchlayer-daredevil"))
    live_on=((chat_before.get("Environment") or {}).get("Variables") or {}).get("ANALYTICS_LIVE_ENABLED")=="true"
    if live_on and not owner and not args.analytics_off:
        # Redeploying without the owner would silently switch live analytics off; make that an explicit choice.
        raise SystemExit("STOP: live analytics is on; supply ANALYTICS_OWNER, or pass --analytics-off to switch it off")
    with tempfile.TemporaryDirectory(prefix="friday-private-") as directory, preserve_identity():
        plan = str(Path(directory) / "preview.tfplan")
        backend=Path(directory)/"friday.s3.tfbackend"
        backend.write_text(backend_config())
        backend.chmod(0o600)
        print("Existing FRIDAY state verified; initializing unchanged S3 backend.",flush=True)
        run("init", "-input=false", "-reconfigure", "-no-color", "-backend-config="+str(backend))
        run("validate", "-no-color")
        run("plan", "-input=false", "-no-color", "-target=aws_lambda_function.chat",
            "-target=aws_iam_role.analytics_verify", "-target=aws_iam_role_policy.analytics_verify", "-out="+plan)
        doc = json.loads(run("show", "-json", plan))
        changes = [(r["address"], r["change"]["actions"])
                   for r in doc.get("resource_changes", []) if r.get("mode") == "managed"]
        # Resource addresses and top-level attribute names only: no values,
        # prior state, provider errors, OAuth material or plan JSON.
        print("=== SAFE FRIDAY PLAN SUMMARY ===",flush=True)
        for item in doc.get("resource_changes",[]):
            if item.get("mode")!="managed":
                continue
            change=item["change"];actions=change["actions"]
            if actions==["no-op"]:
                continue
            before=change.get("before") or {};after=change.get("after") or {}
            unknown=change.get("after_unknown") or {}
            fields=sorted(k for k in set(before)|set(after) if before.get(k)!=after.get(k))
            if isinstance(unknown,dict):
                fields=sorted(set(fields)|{k for k,v in unknown.items() if v})
            print("PLAN CHANGE:",json.dumps({"resource":item["address"],"actions":actions,"fields":fields}),flush=True)
        # Exact action per address: chat code/policy update; the daily check role and its one grant may be created.
        allowed={"aws_lambda_function.chat":["update"],"aws_iam_role_policy.chat":["update"],
                 "aws_iam_role.analytics_verify":["create"],"aws_iam_role_policy.analytics_verify":["create"]}
        unexpected=[(address,actions) for address,actions in changes if actions!=["no-op"] and allowed.get(address)!=actions]
        if unexpected:
            print("SAFE PLAN BLOCKERS:",json.dumps([{"resource":a,"actions":v} for a,v in unexpected]),flush=True)
            raise SystemExit("STOP: unexpected plan changes; share only PLAN CHANGE and SAFE PLAN BLOCKERS lines")
        planned_env=None
        for item in doc.get("resource_changes",[]):
            if item.get("address")=="aws_lambda_function.chat" and item["change"]["actions"]==["update"]:
                planned_env=assert_code_only(item["change"],owner)
        print("PASS: plan limited to FRIDAY chat code and chat policy; Cognito and signup unchanged",flush=True)
        if not args.apply:
            print("PLAN ONLY. No resources changed.")
            return
        # Explicit --apply authorizes the validated saved plan; no interactive prompt.
        run("apply", "-input=false", "-no-color", plan)
        config = json.loads(run("output", "-json", "public_browser_config"))
        # Only explicitly approved public client configuration fields.
        print("PUBLIC_BROWSER_CONFIG="+json.dumps({k:config[k] for k in ("domain","client_id","endpoint","redirect")}))
        current=fn.get_function_configuration(FunctionName="launchlayer-friday-next")
        # Without a chat update the runtime settings must be exactly the pre-apply ones.
        expected=function_settings(chat_before) if planned_env is None else expected_after_apply(chat_before,planned_env)
        if function_settings(current)!=expected:
            raise SystemExit("STOP: FRIDAY runtime settings differ after apply; inspect privately")
        signup_after=fn.get_function_configuration(FunctionName="launchlayer-friday-next-signup")
        if function_settings(signup_after)!=function_settings(signup_before) or signup_after.get("CodeSha256")!=signup_before.get("CodeSha256"):
            raise SystemExit("STOP: existing signup changed; inspect privately")
        print("PASS: FRIDAY runtime settings unchanged except the analytics switch; existing signup code unchanged")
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
