"""Apply only the listed read grants for Hawkeye and FRIDAY chat (Instagram, plus YouTube, Publora and Calendly for analytics).

Plans each stack targeted at one IAM policy and stops unless the only change is
the new ssm:GetParameter read grants. Nothing is applied without
--apply, and nothing is applied unless both plans pass. No secret is read or
printed; inputs the two policies do not use get inert placeholders.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ACCOUNT = "197517025619"
REGION = "ap-south-1"
BUCKET = f"launchlayer-sales-dev-{ACCOUNT}-{REGION}"
ROOT = Path(__file__).resolve().parent.parent
INSTAGRAM = f"arn:aws:ssm:{REGION}:{ACCOUNT}:parameter/launchlayer/instagram/"
UNUSED = "unused-by-targeted-iam-plan"
STACKS = {
    "nick-fury": {"address": "aws_iam_role_policy.hawkeye", "grants": {INSTAGRAM + "access-token"}},
    "friday-next": {"address": "aws_iam_role_policy.chat", "grants": {INSTAGRAM + "access-token", INSTAGRAM + "token-meta",
                    f"arn:aws:ssm:{REGION}:{ACCOUNT}:parameter/launchlayer/youtube/oauth",
                    f"arn:aws:ssm:{REGION}:{ACCOUNT}:parameter/launchlayer/publora/secure-key",
                    f"arn:aws:ssm:{REGION}:{ACCOUNT}:parameter/launchlayer/calendly/read-token"}},
}


def _listed(value):
    return sorted([value] if isinstance(value, str) else value)


def _statements(policy):
    doc = json.loads(policy) if isinstance(policy, str) else dict(policy)
    statements = doc.get("Statement", [])
    return doc, [dict(s) for s in ([statements] if isinstance(statements, dict) else statements)]


def _plain_read(statement):
    return (statement.get("Effect") == "Allow" and set(statement) <= {"Effect", "Action", "Resource"}
            and _listed(statement.get("Action", [])) == ["ssm:GetParameter"])


def _shape(policy, grants):
    # Canonical policy with the expected grants removed, so any other difference stops the apply.
    doc, statements = _statements(policy)
    kept = []
    for statement in statements:
        for key in ("Action", "Resource"):
            if key in statement:
                statement[key] = _listed(statement[key])
        if _plain_read(statement) and "Resource" in statement:
            statement["Resource"] = [r for r in statement["Resource"] if r not in grants]
            if not statement["Resource"]:
                continue
        kept.append(json.dumps(statement, sort_keys=True))
    doc["Statement"] = sorted(kept)
    return doc


def _granted(policy):
    # Grants only count from unconditional Allow statements, and any Deny touching SSM voids them.
    _, statements = _statements(policy)
    if any(s.get("Effect") != "Allow" and any(a == "*" or a.startswith("ssm:") for a in _listed(s.get("Action", s.get("NotAction", []))))
           for s in statements):
        return set()
    found = set()
    for statement in statements:
        if _plain_read(statement):
            found.update(_listed(statement.get("Resource", [])))
    return found


def check(changes, stack):
    """Return the IAM policy change to apply, None when already applied; stop on anything else."""
    spec = STACKS[stack]
    targets = [item for item in changes if item.get("mode") == "managed" and item.get("address") == spec["address"]]
    if len(targets) != 1:
        raise SystemExit(f"STOP: {stack} plan does not contain exactly one {spec['address']}")
    for item in changes:
        actions = item["change"]["actions"]
        if item.get("mode") != "managed" or actions == ["no-op"]:
            continue
        if item["address"] != spec["address"] or actions != ["update"]:
            raise SystemExit(f"STOP: {stack} plan has an unexpected change: {item['address']} {','.join(actions)}")
    item = targets[0]
    before, after = item["change"].get("before") or {}, item["change"].get("after") or {}
    if not isinstance(after.get("policy"), str):
        raise SystemExit(f"STOP: {stack} policy is not fully known in the plan")
    if not spec["grants"] <= _granted(after["policy"]):
        raise SystemExit(f"STOP: {stack} plan does not grant the expected Instagram names")
    if item["change"]["actions"] == ["no-op"]:
        return None
    if not isinstance(before.get("policy"), str):
        raise SystemExit(f"STOP: {stack} live policy is missing from the plan")
    if any(before.get(k) != after.get(k) for k in set(before) | set(after) if k != "policy"):
        raise SystemExit(f"STOP: {stack} plan changes more than the policy document")
    if _shape(before["policy"], spec["grants"]) != _shape(after["policy"], spec["grants"]):
        raise SystemExit(f"STOP: {stack} policy differs from the live policy beyond the Instagram read")
    return {"role": after.get("role"), "name": after.get("name")}


def _terraform(binary, module, env, *cmd):
    p = subprocess.run([binary, *cmd], cwd=module, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if p.returncode:
        # Plan and state output can hold secrets from other resources; show only error titles.
        titles = [line.strip() for line in (p.stderr + p.stdout).splitlines() if line.strip().startswith("Error:")]
        raise SystemExit(f"STOP: terraform {cmd[0]} failed in {module.name}: " + ("; ".join(titles[:3]) or "no error title"))
    return p.stdout


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Apply both checked plans")
    args = parser.parse_args()
    binary = shutil.which("terraform")
    if not binary:
        raise SystemExit("STOP: install Terraform 1.13.x")
    version = json.loads(subprocess.run([binary, "version", "-json"], capture_output=True, text=True, encoding="utf-8", errors="replace").stdout or "{}").get("terraform_version", "")
    if not version.startswith("1.13."):
        raise SystemExit("STOP: Terraform 1.13.x required; found " + (version or "unknown"))
    overrides = [str(f.relative_to(ROOT)) for stack in STACKS for f in (ROOT / stack).glob("*override.tf*")]
    if overrides:
        raise SystemExit("STOP: remove leftover override files first: " + ", ".join(overrides))
    import boto3
    session = boto3.Session(region_name=REGION)
    identity = session.client("sts").get_caller_identity()
    if identity["Account"] != ACCOUNT or identity["Arn"].endswith(":root"):
        raise SystemExit("STOP: expected a non-root identity in the LaunchLayer AWS account")
    s3 = session.client("s3")
    for stack in STACKS:
        if s3.head_object(Bucket=BUCKET, Key=f"terraform/{stack}/terraform.tfstate", ExpectedBucketOwner=ACCOUNT).get("ContentLength", 0) <= 0:
            raise SystemExit(f"STOP: {stack} remote state is empty")
    profile = session.client("bedrock").get_inference_profile(inferenceProfileIdentifier="apac.amazon.nova-micro-v1:0")
    destinations = [x["modelArn"] for x in profile.get("models", [])]
    if profile.get("status") != "ACTIVE" or not destinations or not all(x.endswith("::foundation-model/amazon.nova-micro-v1:0") for x in destinations):
        raise SystemExit("STOP: Nova Micro inference profile unavailable")
    base = {k: v for k, v in os.environ.items() if not k.startswith(("TF_VAR_", "TF_CLI_ARGS", "TF_LOG", "TF_WORKSPACE", "TF_DATA_DIR"))}
    base.update(AWS_REGION=REGION, AWS_DEFAULT_REGION=REGION, TF_IN_AUTOMATION="1", TF_VAR_account_id=ACCOUNT)
    inputs = {
        "nick-fury": dict(TF_VAR_api_id="p42hd7ku10", TF_VAR_client_id="6bdf9208s7ck2oefk0uben2qoc", TF_VAR_authorizer_id=UNUSED,
                          TF_VAR_issuer=UNUSED, TF_VAR_strategy_bedrock_destinations=json.dumps(destinations)),
        "friday-next": dict(TF_VAR_domain_prefix=f"launchlayer-friday-{ACCOUNT}", TF_VAR_google_client_id=UNUSED,
                            TF_VAR_google_client_secret=UNUSED, TF_VAR_bedrock_destinations=json.dumps(destinations)),
    }
    os.umask(0o077)
    with tempfile.TemporaryDirectory(prefix="ig-iam-") as tmp:
        pending = []
        for stack, spec in STACKS.items():
            module, env = ROOT / stack, {**base, **inputs[stack]}
            backend = Path(tmp) / f"{stack}.s3.tfbackend"
            backend.write_text("\n".join((f"bucket = {json.dumps(BUCKET)}", f"key = \"terraform/{stack}/terraform.tfstate\"",
                                          f"region = {json.dumps(REGION)}", "encrypt = true", "use_lockfile = true")) + "\n"
                               + (f"allowed_account_ids = [{json.dumps(ACCOUNT)}]\n" if stack == "friday-next" else ""))
            plan = str(Path(tmp) / f"{stack}.tfplan")
            _terraform(binary, module, env, "init", "-input=false", "-reconfigure", "-no-color", "-backend-config=" + str(backend))
            _terraform(binary, module, env, "plan", "-input=false", "-no-color", "-target=" + spec["address"], "-out=" + plan)
            change = check(json.loads(_terraform(binary, module, env, "show", "-json", plan)).get("resource_changes", []), stack)
            if change is None:
                print(f"{stack}: {spec['address']} already grants the Instagram read; nothing to apply")
            else:
                print(f"{stack}: {spec['address']} update adds ssm:GetParameter on " + ", ".join(sorted(g.rsplit("/", 1)[1] for g in spec["grants"])))
                pending.append((stack, module, env, plan, change))
        if not args.apply:
            print("PLAN ONLY: rerun with --apply to apply exactly these changes")
            return
        iam = session.client("iam")
        for stack, module, env, plan, change in pending:
            _terraform(binary, module, env, "apply", "-input=false", "-no-color", plan)
            live = iam.get_role_policy(RoleName=change["role"], PolicyName=change["name"])["PolicyDocument"]
            if not STACKS[stack]["grants"] <= _granted(live):
                raise SystemExit(f"STOP: {stack} applied but the live policy does not show the grant")
            print(f"APPLIED: {stack} {STACKS[stack]['address']}; live policy verified")
    print("DONE: only the IAM read grants changed. Next: bump INFRA_BASELINE in bootstrap/avengers_cd.py.")


if __name__ == "__main__":
    main()
