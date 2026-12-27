# Part 2 native acceptance

**HOLD.** Do not dispatch, apply infrastructure or activate on the strength of this PR.
The frozen MP4 is 11,780,891 bytes, SHA-256
`fb51a9dc05d1e0d223be8d4a01d637747abe0145b464b649f7ea5bf585c22f0b`.
THOR machine inspection passed all eight checks on 27 December. It grants no rights,
creative review, channel access or release authorization. No credentials, ballots,
private media, session URLs or Terraform plans belong in Git or CI logs.

See the [34-finding reconciliation and PR disposition](part2-thor-review.md).
The scope below is preview only. No auto-deploy, apply, registration or publish
command is authorized.

## Private finished-media intake

1. On the private producer, verify `sha256sum video.mp4` and `wc -c <video.mp4`
   against the values above. Do not re-encode. Use the approved JPEG (at most
   2,000,000 bytes) and UTF-8 metadata (at most 16,000 bytes). Require exactly
   Instagram and YouTube keys, each with publish_at, title, copy, tags and
   synthetic_disclosure. Use a future half-hour slot from 07:00 through 19:30
   IST. Keep the same due time for the pair. Do not reuse the expired slot.
2. Prepare privately, without uploading anything, from the directory containing
   these three files. This creates the manifest exclusively.

```bash
python - <<'PY'
from pathlib import Path
import hashlib,json
def sha(name):
    return hashlib.sha256(Path(name).read_bytes()).hexdigest()
video=sha("video.mp4")
if video!="fb51a9dc05d1e0d223be8d4a01d637747abe0145b464b649f7ea5bf585c22f0b" or Path("video.mp4").stat().st_size!=11780891:
    raise SystemExit("STOP wrong Part 2 bytes")
if not 0<Path("cover.jpg").stat().st_size<=2000000 or not Path("cover.jpg").read_bytes().startswith(b"\xff\xd8"):
    raise SystemExit("STOP invalid JPEG")
if not 0<Path("metadata.json").stat().st_size<=16000:
    raise SystemExit("STOP metadata size")
meta=json.loads(Path("metadata.json").read_bytes())
if set(meta)!={"Instagram","YouTube"} or any(set(v)!={"publish_at","title","copy","tags","synthetic_disclosure"} for v in meta.values()):
    raise SystemExit("STOP metadata shape")
if meta["Instagram"]["publish_at"]!=meta["YouTube"]["publish_at"]:
    raise SystemExit("STOP different slots")
with open("finished.json","x") as out:
    json.dump(dict(schema=1,profile="short",video_sha256=video,cover_sha256=sha("cover.jpg"),
                   metadata_sha256=sha("metadata.json")),out,sort_keys=True)
PY
```

3. Only after private-ingest authorization, let the existing trusted producer
   conditionally create the three inputs followed by finished.json under
   `owner-voice/v1/incoming/SLOT/` in the private versioned bucket. Require
   If-None-Match *, no production.json, no prior claim, and no overwrite.
   Check provider history independently before staging. On uncertainty freeze.
   The hosted worker must inspect the exact bytes and return WAITING_REVIEW.
   Do not supply legacy ballots. Preserve the review, MP4 and JPEG VersionIds.
4. For each isolated reviewer generate a **draft** policy with
   `python launchlayer-operations/reviewer_policy.py --managed-version REVIEW_VERSION --role ROLE --slot SLOT --bundle review.json --video video.mp4 --cover cover.jpg --output ROLE-policy.json`.
   Substitute the exact protected values. Grant no unversioned read, key export,
   provider access, role chaining or invocation. The Business Owner receives
   prerequisite envelopes via the independent read-only collector.

## Terraform preview

Use an isolated reviewed checkout, Python 3.12, Node 22, Terraform 1.13,
and the existing protected OIDC role for each operation. Keep automatic release
paused across the stack until infrastructure is reconciled. These commands are
for Bash. Stop on a mismatched SHA, unexpected identity, permissions or drift.

```bash
set -euo pipefail
umask 077
export AWS_REGION=ap-south-1 AWS_MAX_ATTEMPTS=1 AWS_PAGER=''
test "$(git rev-parse HEAD)" = "${APPROVED_SHA:?}"
test "$(aws sts get-caller-identity --query Account --output text)" = 197517025619
python -m pip install boto3 -r nick-fury/requirements-hawkeye.txt
python nick-fury/build_hawkeye_bundle.py
python -B -m unittest discover -s nick-fury
python -B -m unittest discover -s launchlayer-operations
python -B -m unittest discover -s bootstrap -p test_avengers_cd.py
node --test launchlayer-operations/test_verify_voice.mjs
terraform -chdir=nick-fury fmt -check
export TF_VAR_account_id=197517025619 TF_VAR_api_id=p42hd7ku10
export TF_VAR_client_id=6bdf9208s7ck2oefk0uben2qoc
export TF_VAR_authorizer_id="$(aws apigatewayv2 get-routes --api-id "$TF_VAR_api_id" --query "Items[?RouteKey=='POST /chat' && AuthorizationType=='JWT'].AuthorizerId | [0]" --output text)"
auth=$(aws apigatewayv2 get-authorizer --api-id "$TF_VAR_api_id" --authorizer-id "$TF_VAR_authorizer_id")
jq -e --arg c "$TF_VAR_client_id" '.AuthorizerType=="JWT" and .JwtConfiguration.Audience==[$c] and (.JwtConfiguration.Issuer|startswith("https://cognito-idp.ap-south-1.amazonaws.com/ap-south-1_"))' <<<"$auth" >/dev/null
export TF_VAR_issuer="$(jq -r .JwtConfiguration.Issuer <<<"$auth")"
profile=$(aws bedrock get-inference-profile --inference-profile-identifier apac.amazon.nova-micro-v1:0)
jq -e '.status=="ACTIVE" and (.models|length)>0' <<<"$profile" >/dev/null
export TF_VAR_strategy_bedrock_destinations="$(jq -c '[.models[].modelArn]' <<<"$profile")"
export TF_VAR_spiderman_gemini_confirmed="$(aws lambda get-function-configuration --function-name launchlayer-spiderman --query Environment.Variables.GEMINI_FREE_TIER_CONFIRMED --output text)"
[[ "$TF_VAR_spiderman_gemini_confirmed" =~ ^(true|false)$ ]]
terraform -chdir=nick-fury init -input=false -reconfigure \
  -backend-config=bucket=launchlayer-sales-dev-197517025619-ap-south-1 \
  -backend-config=key=terraform/nick-fury/terraform.tfstate \
  -backend-config=region=ap-south-1 -backend-config=encrypt=true -backend-config=use_lockfile=true
terraform -chdir=nick-fury validate
terraform -chdir=nick-fury plan -lock=false -input=false -json \
  -target=aws_lambda_function.hawkeye -target=aws_lambda_function.hawkeye_intake \
  -target=aws_lambda_function_event_invoke_config.hawkeye_intake \
  -target=aws_iam_role_policy.hawkeye_intake -target=aws_iam_role_policy.part2_media |
  jq -c 'select(.type=="planned_change" or .type=="change_summary") | [.change.resource.addr,.change.action,.changes]'
```

The read-only scoped preview returned four creates (intake execution role,
inline policy, Lambda and zero-retry event settings), two updates (publisher
policy and function), zero deletes. No saved executable plan. A full preview
also proposed changes to unrelated functions. Targeting only isolates the review.
Reconcile full state drift and replan under lock before a future authorized change.
The current proposal disables legacy actions on the shared Hawkeye function.
Require owner acceptance of that impact before deployment.

- Intake can only write native-reviewed-intake-v1, read the budget and relevant
  ledgers/claims, and has no provider or invocation privileges. No manager grant.
- Publisher gets the two named native parameters, legacy rule status, bounded
  ledger keys, two conditional durable media claims and log delivery. No third-party
  provider key. No activation flags. Only a separately authorized collector may
  invoke intake with signed managed envelopes.
- Default part2_media is null. Neither role receives S3 object access. Re-preview
  with a private TF_VAR_part2_media JSON object containing video_version,
  cover_sha256 and cover_version after intake. Expect two additional role policies
  scoped to GetObjectVersion on the exact two objects with s3:VersionId conditions.
  Verify denied access to all other versions, replacement ballots and signing keys.
  Keep role sessions protected by OIDC. Validate both identical arm64 packages
  on the target runtime and preserve prior backups before deployment.

## Private acceptance

1. Reconcile previous claims, provider history, pending containers, all used media,
   native receipts and reserves. Check Part 1 separately. Unknown state means hold.
   Confirm the monthly USD cap is at most 2.50 and both actual and forecast are within
   budget. The INR 120 per USD assumption includes billing overhead. Verify that bound
   and remaining free allowances against current billing before authorizing. No new
   paid features. Stop if the all-in INR 300 limit cannot be proven.
2. Use the existing private finished-media producer described in
   [hosted intake](p0-hosted-voice.md). Require the exact MP4 hash, JPEG and signed-off
   metadata, future scheduler-aligned time and genuine disclosures. No provider upload.
   Bind the protected slot, review VersionId and candidate fingerprints after hosted
   inspection. A new slot changes the fingerprint and requires new reviews.
3. Follow [reviewer custody](p0-managed-reviewer-rehearsal.md). Verify independent
   administrative control over four distinct public keys, object versions and denied
   cross-role access. Require THOR full playback, score at least 95 and opening at
   least 18, Pepper, Iron Man evidence and explicit owner rights, speaker, captions,
   script and disclosure approval. Seal conditionally. Never reuse generic approvals.
4. The default MANAGED_ENROLLMENT in hawkeye.py is empty. Enrollment is a separate
   protected release of both handlers after authorization. Map the exact slot to
   version, bundle and proofs (managed_review.sha of the respective objects) and
   keys (role to pinned public PEM). Do not commit private material. The separate
   collector needs version-only reads of the exact held receipt, ballots, review
   and media, bucket safety reads and only synchronous restricted invocation.
   Prove that the worker cannot publish or sign and the intake role cannot stage,
   set budget or read provider tokens. No automatic enrollment or signer provisioning.
5. All signatures must be fresh through the due time (less than one hour old).
   With protected VOICE_SLOT, REVIEW_VERSION, HOLD_VERSION, VOICE_PUBLIC_KEYS and
   independently approved AUTHORIZED_RECORD_SHA256 (managed_review.sha of the
   collected record), run once from that collector:
   `python -B launchlayer-operations/managed_handoff.py`.
   Expect two candidates and two verified objects. Timeout, partial response,
   conflicting state or elapsed window means freeze and reconcile. Never retry.
6. Separate activation approval is mandatory. Before activation verify budget
   source authenticity, account identities, channel scope, policy readback, exact
   scheduler configuration, daily quotas, publisher flags and legacy isolation.
   Require exactly the two expected staged fingerprints. Only the native scheduler
   may dispatch. No manual social uploads, replay, lock clearing or retiming.

Read-only status from the authorized observer:

```bash
work=$(mktemp -d)
day=$(TZ=Asia/Kolkata date +%F)
aws lambda invoke --function-name launchlayer-hawkeye --cli-binary-format raw-in-base64-out \
  --payload "$(jq -nc --arg day "$day" '{day:$day,action:"hawkeye_native_campaign_status"}')" \
  "$work/status.json" | jq -e '.StatusCode==200 and (has("FunctionError")|not)'
jq '{status,budget_fresh,counts,slots}' "$work/status.json"
```

Require two durable matching provider IDs and separate live native readback with
the correct account, visibility, media and publication time. A receipt alone is
insufficient. On uncertainty quarantine that channel and reconcile read-only.
Do not use a successful channel as justification to replay either one.
