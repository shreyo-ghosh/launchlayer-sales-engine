# Part 2 native acceptance

**HOLD.** Do not dispatch, apply infrastructure or activate on the strength of this PR.
The frozen MP4 is 11,780,891 bytes, SHA-256
`fb51a9dc05d1e0d223be8d4a01d637747abe0145b464b649f7ea5bf585c22f0b`.
THOR machine inspection passed all eight checks on 27 December. It grants no rights,
creative review, channel access or release authorization. No credentials, ballots,
private media, session URLs or Terraform plans belong in Git or CI logs.

## Deployment preparation

Use an isolated approved main checkout, Python 3.12, Node 22, Terraform 1.13,
and the existing protected OIDC role for each operation. Keep automatic release
paused across the stack until infrastructure is reconciled. These commands are
for Bash. Stop on a mismatched SHA, unexpected identity, permissions or drift.

```bash
set -euo pipefail
umask 077
export AWS_REGION=ap-south-1 AWS_MAX_ATTEMPTS=1 AWS_PAGER=''
test "$(git rev-parse HEAD)" = "${APPROVED_SHA:?}"
test "$(git ls-remote origin refs/heads/main | cut -f1)" = "$APPROVED_SHA"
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
terraform -chdir=nick-fury init -input=false -reconfigure \
  -backend-config=bucket=launchlayer-sales-dev-197517025619-ap-south-1 \
  -backend-config=key=terraform/nick-fury/terraform.tfstate \
  -backend-config=region=ap-south-1 -backend-config=encrypt=true -backend-config=use_lockfile=true
terraform -chdir=nick-fury validate
work=$(mktemp -d)
terraform -chdir=nick-fury plan -input=false -out="$work/plan" >"$work/private-preview"
terraform -chdir=nick-fury show -json "$work/plan" | jq -r '.resource_changes[] | select(.mode=="managed" and .change.actions!=["no-op"]) | [.address,.change.actions[]]|@tsv'
sha256sum "$work/plan"
```

Review the private preview. Refuse replacements, deletes, unrelated changes, broad IAM,
flag changes or loss of existing settings. Expected changes are Hawkeye and manager,
restricted intake, dispatch, scoped policies and zero async retries. Prove the exact
zip imports on Python 3.12 arm64 before apply. Confirm both handlers use identical
reviewed bytes. Exclude generated caches. Retain versioned backups and the previous
reviewed configuration. The intake package is Terraform-managed. Roll it back with
the matching reviewed Terraform plan, never by replaying a registration.

Only after explicit authorization of this exact saved plan, in the same secured workspace:

```bash
echo "${APPROVED_PLAN_SHA256:?}  $work/plan" | sha256sum -c -
terraform -chdir=nick-fury apply -input=false "$work/plan"
for f in launchlayer-hawkeye launchlayer-hawkeye-intake; do
  aws lambda get-function-configuration --function-name "$f" --query '[Handler,Runtime,Architectures,State,LastUpdateStatus,CodeSha256]'
done
```

After independent IAM readback and a reviewed infrastructure baseline update,
use the approved current main SHA for the protected release workflow. First run
`gh workflow run avengers-cd.yml --ref main -f operation=verify -f expected_release_sha="$APPROVED_SHA"`.
Inspect the full candidate set. Only for a separately approved code deployment run
`gh workflow run avengers-cd.yml --ref main -f operation=deploy -f expected_release_sha="$APPROVED_SHA"`.
Never bypass the baseline guard. Check downstream budget recovery before dispatching
anything else. It can stage approved inventory.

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
6. Only after activation approval and fresh budget, use
   `gh workflow run hawkeye-operational-budget.yml --ref main` once if staging
   is still required. Confirm exactly two expected future channel fingerprints.
   Keep the old Friday rule disabled. Verify provider account ownership, OAuth
   scopes, config, scheduler, quotas and both publishing flags under separate
   change control. Only the existing scheduler may submit. No manual dispatch
   of publish actions, third-party routing, clearing locks or rescheduling.

Read-only status from the authorized observer:

```bash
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
