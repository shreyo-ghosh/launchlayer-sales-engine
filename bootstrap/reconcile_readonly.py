"""Read-only R5.6 inventory and Gmail consent preflight; never prints secret values."""
import json
import os
from pathlib import Path
import sys
import boto3
from botocore.exceptions import ClientError

ACCOUNT = "197517025619"
REGION = "ap-south-1"
BUCKET = f"launchlayer-sales-dev-{ACCOUNT}-{REGION}"
NAMES = ["launchlayer-sales-dev-worker", "launchlayer-sales-dev-orchestrator", "launchlayer-friday"]

def main():
    s = boto3.Session(region_name=REGION)
    if s.client("sts").get_caller_identity()["Account"] != ACCOUNT:
        raise SystemExit("STOP: unexpected AWS account")
    fn, iam, events, s3 = (s.client(x) for x in ("lambda", "iam", "events", "s3"))
    print("=== LIVE TERRAFORM BASELINE (no environment values) ===")
    for name in NAMES:
        c = fn.get_function_configuration(FunctionName=name)
        role = c["Role"].split("/")[-1]
        print(json.dumps({
            "function":name, "role":role, "code_sha256":c["CodeSha256"],
            "timeout":c["Timeout"], "memory":c["MemorySize"],
            "runtime":c["Runtime"], "handler":c["Handler"],
            "architectures":c.get("Architectures",[]),
            "environment_keys":sorted(c.get("Environment",{}).get("Variables",{})),
            "inline_policies":iam.list_role_policies(RoleName=role)["PolicyNames"]
        }))
    mapping = fn.list_event_source_mappings(FunctionName=NAMES[0])
    for m in mapping["EventSourceMappings"]:
        print(json.dumps({k:m.get(k) for k in ("UUID","State","BatchSize","FunctionResponseTypes","ScalingConfig","EventSourceArn")}))
    for name in ("launchlayer-sales-dev-micro","launchlayer-sales-dev-lite","launchlayer-friday"):
        r = events.describe_rule(Name=name)
        print(json.dumps({k:r.get(k) for k in ("Name","State","ScheduleExpression")}))
        for t in events.list_targets_by_rule(Rule=name)["Targets"]:
            # Report structure, not arbitrary target payloads.
            transformed = t.get("InputTransformer",{}).get("InputTemplate","")
            static = t.get("Input","")
            print(json.dumps({"target_id":t["Id"],"arn":t["Arn"],
                "input_type":"transformer" if transformed else "static" if static else "event",
                "review_action_present":"avengers_review" in (transformed or static)}))
    owner = {"ExpectedBucketOwner":ACCOUNT}
    print("Release bucket versioning:",s3.get_bucket_versioning(Bucket=BUCKET,**owner).get("Status"))
    print("=== TERRAFORM STATE LOCATION ===")
    matches = []
    for root, dirs, files in os.walk(Path.home()):
        depth = len(Path(root).relative_to(Path.home()).parts)
        dirs[:] = [d for d in dirs if not d.startswith(".") and depth < 5]
        for f in files:
            if f.endswith(".tfstate") and "launchlayer" in str(root).lower():
                p = Path(root)/f
                try:
                    data=json.loads(p.read_text())
                    print(json.dumps({"local_state":str(p),"serial":data.get("serial"),"resources":len(data.get("resources",[]))}))
                    matches.append(str(p))
                except (OSError,ValueError):
                    print("Unreadable state:",p)
    if not matches:
        print("No LaunchLayer state located in this CloudShell home (regional storage may differ).")
    print("=== GMAIL CONSENT PREFLIGHT ===")
    # This check does not retrieve the existing inbound credential.
    try:
        sys.path.insert(0,str(Path(__file__).resolve().parent.parent/"launchlayer-operations"))
        import gmail_outbound
        gmail_outbound.preflight()
    except SystemExit:
        print("Outbound OAuth not verified; sending stays disabled.")
    print("NO INFRASTRUCTURE CHANGED; NO EMAILS SENT; NO SECRET VALUES PRINTED")

if __name__ == "__main__":
    main()
