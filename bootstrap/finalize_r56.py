#!/usr/bin/env python3
"""One-time R5.6 administrator bootstrap. No Lambda update or invocation."""
import argparse
import base64
import hashlib
import json
import urllib.request
from datetime import datetime, timezone

import boto3
from botocore.exceptions import ClientError

ACCOUNT = "197517025619"
REGION = "ap-south-1"
BUCKET = f"launchlayer-sales-dev-{ACCOUNT}-{REGION}"
ROLE = "launchlayer-sales-dev-github-deploy"
HOST = "token.actions.githubusercontent.com"
FUNCTIONS = ("launchlayer-sales-dev-worker", "launchlayer-friday",
             "launchlayer-sales-dev-orchestrator")
PROVIDER = f"arn:aws:iam::{ACCOUNT}:oidc-provider/{HOST}"
PREFIX = "releases/"

def missing(exc, *codes):
    return exc.response["Error"]["Code"] in codes

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--production-protected", action="store_true",
                        help="Attest that GitHub production is restricted to main with required review")
    args = parser.parse_args()
    if not args.production_protected:
        raise SystemExit("STOP: configure GitHub production environment protection first")
    session = boto3.Session(region_name=REGION)
    identity = session.client("sts").get_caller_identity()
    if identity["Account"] != ACCOUNT or identity["Arn"].endswith(":root"):
        raise SystemExit("STOP: expected non-root identity in target AWS account")
    iam, s3, fn = (session.client(x) for x in ("iam", "s3", "lambda"))
    oidc = iam.get_open_id_connect_provider(OpenIDConnectProviderArn=PROVIDER)
    if "sts.amazonaws.com" not in oidc["ClientIDList"]:
        raise SystemExit("STOP: unexpected OIDC audience")
    owner = {"ExpectedBucketOwner": ACCOUNT}
    # Reuse only the known bucket. Never overwrite another account's bucket.
    try:
        s3.head_bucket(Bucket=BUCKET, **owner)
    except ClientError as exc:
        if not missing(exc, "404", "NoSuchBucket", "NotFound"):
            raise
        s3.create_bucket(Bucket=BUCKET,
                         CreateBucketConfiguration={"LocationConstraint": REGION})
        s3.put_public_access_block(Bucket=BUCKET, **owner,
            PublicAccessBlockConfiguration=dict(BlockPublicAcls=True,
                IgnorePublicAcls=True, BlockPublicPolicy=True, RestrictPublicBuckets=True))
        s3.put_bucket_encryption(Bucket=BUCKET, **owner,
            ServerSideEncryptionConfiguration={"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"}}]})
    if s3.get_bucket_location(Bucket=BUCKET, **owner)["LocationConstraint"] != REGION:
        raise SystemExit("STOP: unexpected bucket region")
    block = s3.get_public_access_block(Bucket=BUCKET, **owner)["PublicAccessBlockConfiguration"]
    if not all(block.get(k) is True for k in ("BlockPublicAcls","IgnorePublicAcls","BlockPublicPolicy","RestrictPublicBuckets")):
        raise SystemExit("STOP: bucket is not fully private")
    try:
        if s3.get_bucket_policy_status(Bucket=BUCKET, **owner)["PolicyStatus"]["IsPublic"]:
            raise SystemExit("STOP: public bucket policy")
    except ClientError as exc:
        if not missing(exc, "NoSuchBucketPolicy"):
            raise
    encryption = s3.get_bucket_encryption(Bucket=BUCKET, **owner)
    if any(r["ApplyServerSideEncryptionByDefault"]["SSEAlgorithm"] != "AES256"
           for r in encryption["ServerSideEncryptionConfiguration"]["Rules"]):
        raise SystemExit("STOP: existing encryption requires separate key permission review")
    if s3.get_bucket_versioning(Bucket=BUCKET, **owner).get("Status") != "Enabled":
        s3.put_bucket_versioning(Bucket=BUCKET, **owner, VersioningConfiguration={"Status":"Enabled"})
    if s3.get_bucket_versioning(Bucket=BUCKET, **owner).get("Status") != "Enabled":
        raise SystemExit("STOP: versioning not verified")
    print("PASS: private Mumbai bucket, encryption and versioning")
    records = []
    for name in FUNCTIONS:
        info = fn.get_function(FunctionName=name)
        cfg = info["Configuration"]
        if cfg["State"] != "Active" or cfg["LastUpdateStatus"] != "Successful":
            raise SystemExit("STOP: function not ready: " + name)
        with urllib.request.urlopen(info["Code"]["Location"], timeout=60) as response:
            raw = response.read(50_000_001)
        if not 0 < len(raw) <= 50_000_000:
            raise SystemExit("STOP: unsupported ZIP size")
        digest = hashlib.sha256(raw)
        if base64.b64encode(digest.digest()).decode() != cfg["CodeSha256"]:
            raise SystemExit("STOP: live ZIP checksum mismatch")
        key = f"{PREFIX}{name}/{digest.hexdigest()}.zip"
        try:
            head = s3.head_object(Bucket=BUCKET, Key=key, **owner)
            version = head.get("VersionId")
        except ClientError as exc:
            if not missing(exc, "404","NoSuchKey","NotFound"):
                raise
            version = s3.put_object(Bucket=BUCKET, Key=key, Body=raw, **owner,
                ServerSideEncryption="AES256", ChecksumSHA256=cfg["CodeSha256"]).get("VersionId")
        if not version or version == "null":
            raise SystemExit("STOP: release has no version; allow S3 versioning to propagate")
        result = s3.get_object(Bucket=BUCKET, Key=key, VersionId=version, **owner)
        with result["Body"] as body:
            saved = body.read(50_000_001)
        if hashlib.sha256(saved).digest() != digest.digest():
            raise SystemExit("STOP: S3 package checksum mismatch")
        if fn.get_function_configuration(FunctionName=name)["CodeSha256"] != cfg["CodeSha256"]:
            raise SystemExit("STOP: concurrent Lambda code change")
        records.append(dict(function=name,sha256=digest.hexdigest(),version=version,
                            key=key,timeout=cfg["Timeout"],memory=cfg["MemorySize"],
                            handler=cfg["Handler"],runtime=cfg["Runtime"]))
        print("PASS: verified private backup:", name, digest.hexdigest())
    manifest = dict(at=datetime.now(timezone.utc).isoformat(), region=REGION, releases=records)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    mkey = f"releases/manifests/r56-{stamp}.json"
    s3.put_object(Bucket=BUCKET,Key=mkey,Body=json.dumps(manifest,indent=2).encode(),
                  ContentType="application/json",ServerSideEncryption="AES256",**owner)
    trust = {"Version":"2012-10-17","Statement":[{"Effect":"Allow",
        "Action":"sts:AssumeRoleWithWebIdentity","Principal":{"Federated":PROVIDER},
        "Condition":{"StringEquals":{HOST+":aud":"sts.amazonaws.com",
        HOST+":sub":"repo:shreyo-ghosh@90380532/launchlayer-sales-engine@1486013292:environment:production"}}}]}
    policy = {"Version":"2012-10-17","Statement":[
        {"Effect":"Allow","Action":["lambda:GetFunctionConfiguration","lambda:UpdateFunctionCode"],
         "Resource":[f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:{n}" for n in FUNCTIONS]},
        {"Effect":"Allow","Action":["s3:GetObjectVersion"],
         "Resource":f"arn:aws:s3:::{BUCKET}/releases/*"}]}
    try:
        role = iam.get_role(RoleName=ROLE)["Role"]
        if role["AssumeRolePolicyDocument"] != trust:
            raise SystemExit("STOP: existing deployment role trust differs")
    except iam.exceptions.NoSuchEntityException:
        iam.create_role(RoleName=ROLE,AssumeRolePolicyDocument=json.dumps(trust),MaxSessionDuration=3600)
    name = "verified-lambda-code-only"
    if iam.list_attached_role_policies(RoleName=ROLE)["AttachedPolicies"]:
        raise SystemExit("STOP: unexpected attached role policies")
    if set(iam.list_role_policies(RoleName=ROLE)["PolicyNames"]) - {name}:
        raise SystemExit("STOP: unexpected inline role policies")
    try:
        if iam.get_role_policy(RoleName=ROLE,PolicyName=name)["PolicyDocument"] != policy:
            raise SystemExit("STOP: existing deployment policy differs")
    except iam.exceptions.NoSuchEntityException:
        iam.put_role_policy(RoleName=ROLE,PolicyName=name,PolicyDocument=json.dumps(policy))
    print("PASS: scoped deployment role provisioned")
    print("Private manifest:", mkey)
    print("Role ARN:", f"arn:aws:iam::{ACCOUNT}:role/{ROLE}")
    print("NO LAMBDA CODE CHANGED; NO EMAILS SENT; NO PERMANENT KEYS CREATED")

if __name__ == "__main__":
    main()
