"""Read-only exact FRIDAY analytics IAM verification. No AWS mutation."""
import json
import re
import subprocess

ACCOUNT = "197517025619"
ROLE = "launchlayer-friday-analytics-verify"
POLICY = "invoke-analytics-collector"
TRUST = {"Version": "2012-10-17", "Statement": [{
    "Effect": "Allow",
    "Principal": {"Federated": f"arn:aws:iam::{ACCOUNT}:oidc-provider/token.actions.githubusercontent.com"},
    "Action": "sts:AssumeRoleWithWebIdentity",
    "Condition": {"StringEquals": {
        "token.actions.githubusercontent.com:aud": "sts.amazonaws.com",
        "token.actions.githubusercontent.com:sub": "repo:shreyo-ghosh@90380532/launchlayer-sales-engine@1486013292:ref:refs/heads/main"
    }}
}]}
INVOKE = {"Version": "2012-10-17", "Statement": [{
    "Effect": "Allow", "Action": "lambda:InvokeFunction",
    "Resource": f"arn:aws:lambda:ap-south-1:{ACCOUNT}:function:launchlayer-friday-next"
}]}


class VerificationError(Exception):
    pass


def read(*args):
    label = "/".join(args[:2])
    try:
        result = subprocess.run(["aws", *args, "--region", "ap-south-1", "--output", "json", "--no-cli-pager"],
                                capture_output=True, text=True, timeout=25, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise VerificationError(label + ": " + type(exc).__name__) from None
    if result.returncode:
        # Only emit a known error category, never raw CLI stderr or policy contents.
        known = ("AccessDeniedException", "AccessDenied", "UnauthorizedOperation",
                 "NoSuchEntity", "ExpiredToken", "InvalidClientTokenId", "Throttling")
        category = next((x for x in known if re.search(r"\b"+x+r"\b", result.stderr or "")), "CLI_ERROR")
        raise VerificationError(f"{label}: {category} (exit {result.returncode})")
    try:
        return json.loads(result.stdout)
    except ValueError:
        raise VerificationError(label + ": invalid JSON") from None


def verify(reader=read):
    def require(ok, label):
        if not ok:
            raise VerificationError(label + ": MISMATCH")
        print("PASS:", label)

    require(reader("sts", "get-caller-identity")["Account"] == ACCOUNT, "AWS account")
    role = reader("iam", "get-role", "--role-name", ROLE)["Role"]
    require(role["Arn"] == f"arn:aws:iam::{ACCOUNT}:role/{ROLE}", "role ARN")
    require(role["AssumeRolePolicyDocument"] == TRUST, "exact immutable OIDC trust")
    require(reader("iam", "list-role-policies", "--role-name", ROLE)["PolicyNames"] == [POLICY], "inline policy inventory")
    require(not reader("iam", "list-attached-role-policies", "--role-name", ROLE)["AttachedPolicies"], "managed policy inventory")
    require(reader("iam", "get-role-policy", "--role-name", ROLE, "--policy-name", POLICY)["PolicyDocument"] == INVOKE,
            "exact Lambda invoke-only policy")
    require(not role.get("PermissionsBoundary"), "permissions boundary")
    print("PASS: exact live analytics IAM readback; no AWS changes. Baseline not modified.")


if __name__ == "__main__":
    try:
        verify()
    except VerificationError as exc:
        print("STOP:", exc)
        raise SystemExit(1) from None
    except (KeyError, ValueError, TypeError) as exc:
        print("STOP: unexpected response shape:", type(exc).__name__)
        raise SystemExit(1) from None
