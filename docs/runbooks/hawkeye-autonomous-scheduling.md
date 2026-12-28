# Hawkeye Autonomous Scheduling — Production Deployment, Verification & Rollback Runbook

**Scope:** Autonomous scheduled native publishing for **YouTube** (Data API v3) and **Instagram** (Meta Graph API / Unified Login) via `launchlayer-hawkeye` in `ap-south-1` (AWS Account `197517025619`).
**Default State at Merge:** All autonomy flags remain **OFF** (`AUTONOMY_ENABLED=false`, `AUTO_PUBLISH_ENABLED=false`, `launchlayer-hawkeye-scheduler` `DISABLED`). No publishing occurs until every gate below is explicitly verified and approved by the owner.

---

## 1. Pre-Deployment Checklist

Confirm **every** item below before deploying code or flipping any activation flag:

- [ ] **Budget ceiling (`<= INR 300/month` all-inclusive / ~USD 2.50/month cap):**
  - Confirm zero new paid AWS or third-party services are introduced (existing DynamoDB on-demand table `launchlayer-friday-next`, existing private versioned S3 bucket `launchlayer-sales-dev-197517025619-ap-south-1`, existing SSM Standard parameters, free EventBridge scheduled rule, ARM64 Lambda within free tier).
  - Verify fresh budget verification record `nickfury#delivery#budget-v1` in `launchlayer-friday-next`.
- [ ] **OIDC-only authentication & zero leaked credentials:**
  - All GitHub Actions deployments authenticate exclusively via OIDC role `arn:aws:iam::197517025619:role/launchlayer-avengers-github-cd`.
  - No PATs, no long-lived AWS access keys in GitHub Secrets, no tokens in shell argv, no unpublished media or review receipts in Git.
- [ ] **Publora disabled / unused:**
  - Native YouTube and Instagram publishing uses official APIs only. Do **not** grant `/launchlayer/publora/secure-key` in the reconciled `native-campaign-delivery` policy.
- [ ] **Legacy single-writer rule is `DISABLED`:**
  ```bash
  aws events describe-rule \
    --region ap-south-1 \
    --name launchlayer-friday \
    --query '{Name:Name,State:State}'
  ```
  Must return `"State": "DISABLED"`. Hawkeye refuses to publish if `launchlayer-friday` is enabled.
- [ ] **Sales/outbound automation stays disabled (`NATIVE_SEND_ENABLED=false`):**
  ```bash
  aws lambda get-function-configuration \
    --region ap-south-1 \
    --function-name launchlayer-daredevil \
    --query 'Environment.Variables.NATIVE_SEND_ENABLED'
  ```
  Must return `"false"`. (`bootstrap/avengers_cd.py` also enforces this automatically on every verify/deploy run.)
- [ ] **Instagram token health check (read-only):**
  ```bash
  python scripts/connect_credentials.py check
  python scripts/connect_credentials.py health --only instagram
  ```
  Confirm:
  - `[PASS]` for `@launchlayer.tech` (`ig_user_id: 17841476097716229`, Unified Login on `graph.facebook.com/v25.0`).
  - `instagram_content_publish` permission is present.
  - Expiry in `/launchlayer/instagram/token-meta` has `> 14` days remaining (or `never_expires: true`).
- [ ] **YouTube `youtube.upload` scope & OAuth health check (read-only):**
  ```bash
  python scripts/connect_credentials.py health --only youtube
  ```
  Confirm:
  - `[PASS]` for channel `LaunchLayer` (`UCOafZATka7QRig0GFKX9n6w`).
  - Stored `/launchlayer/youtube/oauth` `scopes` list includes `https://www.googleapis.com/auth/youtube.upload` and `https://www.googleapis.com/auth/youtube.readonly`.
  - Google Cloud OAuth consent screen for project `launchlayer-analytics` is **In production** (not *Testing*, which expires refresh tokens after 7 days).
- [ ] **Infrastructure prerequisites reviewed (`proposals/p0-hawkeye-scheduling/`):**
  - `launchlayer-hawkeye` inline policy `native-campaign-delivery` reconciled with scoped `dynamodb:GetItem`/`PutItem`, `s3:GetObject`/`GetObjectVersion`, `s3:ListBucket` (`hawkeye-campaign/packages/*`), `ssm:GetParameter` (YouTube + Instagram only), `events:DescribeRule`, and CloudWatch Logs.
  - `launchlayer-hawkeye` Lambda memory (`>= 256 MB`) and timeout (`>= 300s`) applied before scheduling large (`~48.8 MB`) video uploads.
  - `launchlayer-hawkeye` async invoke config retains `maximum_retry_attempts = 0` and `maximum_event_age_in_seconds = 60`.

---

## 2. Code Deployment via `Avengers CI/CD` & Rollback Commands

Code-only deployments run through [`.github/workflows/avengers-cd.yml`](../../.github/workflows/avengers-cd.yml) and [`bootstrap/avengers_cd.py`](../../bootstrap/avengers_cd.py).

> **Note on `INFRA_BASELINE`:** `bootstrap/avengers_cd.py` automatically halts if any `.tf` file under `nick-fury/` or `friday-next/` differs from `INFRA_BASELINE`. Keep Terraform changes in `proposals/p0-hawkeye-scheduling/` until the separate owner-approved infrastructure apply completes.

### 2A. Preflight Verification (`operation: verify`)

1. Merge the reviewed PR to `main` and record the exact commit SHA (`EXPECTED_RELEASE_SHA`).
2. In GitHub Actions -> **Avengers CI/CD** -> **Run workflow** (branch `main`):
   - `operation`: `verify`
   - `expected_release_sha`: `<EXACT_40_CHAR_MAIN_SHA>`
   - Leave rollback fields (`function_name`, `backup_sha256`, `backup_version`, `expected_live_sha256`) blank.
3. Confirm all three jobs pass:
   - `ci` (unit tests, media acceptance tests, Terraform format/validate)
   - `thor` (`thor/auditor.py --release <SHA>`)
   - `release` (`bootstrap/avengers_cd.py --operation verify` prints `PLAN:` showing only expected changed functions and `PASS: code release preflight only; no changes`).

### 2B. Production Code Release (`operation: deploy`)

1. Confirm repository variable `AVENGERS_CD_PAUSED` is not `'true'`.
2. In GitHub Actions -> **Avengers CI/CD** -> **Run workflow** (branch `main`):
   - `operation`: `deploy`
   - `expected_release_sha`: `<EXACT_40_CHAR_MAIN_SHA>`
3. Inspect the `Verify and release changed code only` log and record the printed `ROLLBACK_REFERENCE` JSON line for `launchlayer-hawkeye`:
   ```json
   {"function":"launchlayer-hawkeye","sha256":"<BACKUP_SHA256>","version_id":"<BACKUP_VERSION_ID>","expected_live_after":"<NEW_LIVE_SHA256>"}
   ```
4. Confirm `Thor verifies actual deployed packages` passes and retains artifact `thor-deployment-<SHA>`.

### 2C. Exact Code Rollback (`bootstrap/avengers_cd.py`)

Rollback restores the verified private versioned S3 backup (`s3://launchlayer-sales-dev-197517025619-ap-south-1/avengers-releases/launchlayer-hawkeye/<BACKUP_SHA256>.zip`) using `RevisionId` compare-and-swap.

**Option 1 — GitHub Actions (`Avengers CI/CD` -> `workflow_dispatch` on `main`):**
- `operation`: `rollback`
- `expected_release_sha`: `<CURRENT_MAIN_SHA>`
- `function_name`: `launchlayer-hawkeye`
- `backup_sha256`: `<BACKUP_SHA256>` (64-char hex from `ROLLBACK_REFERENCE`)
- `backup_version`: `<BACKUP_VERSION_ID>` (S3 `VersionId` from `ROLLBACK_REFERENCE`)
- `expected_live_sha256`: `<EXPECTED_LIVE_SHA256>` (`expected_live_after` from `ROLLBACK_REFERENCE`)

**Option 2 — Authorized Operator CLI (same contract):**
```bash
python bootstrap/avengers_cd.py \
  --operation rollback \
  --function launchlayer-hawkeye \
  --backup-sha256 <BACKUP_SHA256> \
  --backup-version <BACKUP_VERSION_ID> \
  --expected-live-sha256 <EXPECTED_LIVE_SHA256>
```

---

## 3. Enabling Autonomous Scheduling Safely

Enable scheduling in strict order **only after** Section 1 (Pre-Deployment Checklist), Section 2 (Code Deployment), and the owner-approved Terraform reconciliation (`proposals/p0-hawkeye-scheduling/README.md`) have all succeeded.

### Step 1: Configure `nickfury#autonomy#config-v1` in DynamoDB

Set explicit per-channel controls with `kill_switch: false` and keep sales/outbound and Publora channels **disabled**:

```json
{
  "pk": { "S": "nickfury#autonomy#config-v1" },
  "global_enabled": { "BOOL": true },
  "kill_switch": { "BOOL": false },
  "social": {
    "M": {
      "auto_publish_enabled": { "BOOL": true },
      "channels": {
        "M": {
          "YouTube": { "M": { "enabled": { "BOOL": true } } },
          "Instagram": { "M": { "enabled": { "BOOL": true } } },
          "LinkedIn": { "M": { "enabled": { "BOOL": false } } }
        }
      }
    }
  },
  "email": {
    "M": {
      "warm_enabled": { "BOOL": false },
      "cold_batch_enabled": { "BOOL": false },
      "booking_confirmations_enabled": { "BOOL": false }
    }
  }
}
```

Use FRIDAY's audited `autonomy_config_preview` -> `autonomy_config_commit` flow (preferred), or verify the existing item first before writing via AWS CLI:

```bash
# Always inspect existing config first so unrelated fields are preserved
aws dynamodb get-item \
  --region ap-south-1 \
  --table-name launchlayer-friday-next \
  --consistent-read \
  --key '{"pk":{"S":"nickfury#autonomy#config-v1"}}'
```

### Step 2: Flip Lambda Opt-In Environment Flags (Owner Approval Required)

After independent owner sign-off, set `AUTONOMY_ENABLED=true` and `AUTO_PUBLISH_ENABLED=true` on `launchlayer-hawkeye` (through reconciled Terraform in `nick-fury/hawkeye.tf`, or audited AWS CLI):

```bash
aws lambda update-function-configuration \
  --region ap-south-1 \
  --function-name launchlayer-hawkeye \
  --memory-size 256 \
  --timeout 300 \
  --environment "Variables={WORKFLOW_TABLE=launchlayer-friday-next,AUTONOMY_ENABLED=true,AUTO_PUBLISH_ENABLED=true}"
```

### Step 3: Enable the Decoupled 24x7 EventBridge Scheduler

```bash
aws events enable-rule \
  --region ap-south-1 \
  --name launchlayer-hawkeye-scheduler
```

Verify rule state and confirm zero errors on the next half-hour tick (`:00` or `:30` UTC / IST) in CloudWatch Logs `/aws/lambda/launchlayer-hawkeye`.

---

## 4. Ingesting & Scheduling an Approved Content Package from S3

Content packages live strictly in the **private, versioned** bucket `launchlayer-sales-dev-197517025619-ap-south-1` under `hawkeye-campaign/packages/<package-id>/`. Never make the bucket or any object public.

### Step 1: Verify Package Objects & Version IDs in S3

```bash
aws s3api list-object-versions \
  --region ap-south-1 \
  --bucket launchlayer-sales-dev-197517025619-ap-south-1 \
  --prefix "hawkeye-campaign/packages/<PACKAGE_ID>/" \
  --query 'Versions[].{Key:Key,VersionId:VersionId,Size:Size}'
```

Ensure every media asset and manifest has an explicit non-null `VersionId`, SHA-256 digest, and verified review fingerprint (THOR final-media review, Iron Man technical review, Pepper review, and owner approval).

### Step 2: Ingest & Register the Approved Package (`hawkeye_ingest_s3_package`)

Invoke `launchlayer-hawkeye` with `hawkeye_ingest_s3_package` (passing today's IST `day`, `manifest_key`, and optionally `manifest_version_id`; ingestion validates S3 object versions, byte-for-byte SHA-256 hashes, future IST slot timestamps, and review bindings; it **never** publishes immediately):

```bash
aws lambda invoke \
  --region ap-south-1 \
  --function-name launchlayer-hawkeye \
  --cli-binary-format raw-in-base64-out \
  --payload '{"action":"hawkeye_ingest_s3_package","day":"<TODAY_IST_YYYY-MM-DD>","manifest_key":"hawkeye-campaign/packages/<PACKAGE_ID>/manifest.json","manifest_version_id":"<MANIFEST_VERSION_ID>"}' \
  /tmp/hawkeye-ingest-out.json
cat /tmp/hawkeye-ingest-out.json
```

### Step 3: Verify Schedule Queue & Readiness (`hawkeye_schedule_status`)

Check scheduled slots, channel readiness, fingerprints, and any held/uncertain blockers with read-only `hawkeye_schedule_status` (`day` must be today's IST date):

```bash
aws lambda invoke \
  --region ap-south-1 \
  --function-name launchlayer-hawkeye \
  --cli-binary-format raw-in-base64-out \
  --payload '{"action":"hawkeye_schedule_status","day":"<TODAY_IST_YYYY-MM-DD>"}' \
  /tmp/hawkeye-status-out.json
cat /tmp/hawkeye-status-out.json
```

Confirm:
- Every slot is in the future (IST) with an exact `fingerprint` and `version_id`.
- No duplicate channel/media SHA exists.
- Channel delivery states (`nickfury#autonomy#delivery-state-v1#YouTube`, `nickfury#autonomy#delivery-state-v1#Instagram`) are clean (not `UNCERTAIN`).

---

## 5. Reconciling Uncertain Outcomes (`hawkeye_reconcile_native`)

> [!CAUTION]
> **NEVER retry, reschedule, or manually re-publish a slot in `UNCERTAIN` state before performing authoritative platform readback.**
> A Lambda timeout, transient HTTP error, or incomplete Meta container poll can occur *after* YouTube or Instagram has already accepted and published the media. Retrying blindly causes duplicate public posts.

### When `UNCERTAIN` State Occurs

If a provider write returns an ambiguous result or times out, Hawkeye fails closed:
- Records `status: "UNCERTAIN"` in `nickfury#autonomy#published-fp-v1#<fingerprint>`.
- Marks `nickfury#autonomy#delivery-state-v1#<Channel>` as `UNCERTAIN`, automatically halting further scheduled publishes on that channel until reconciled.

### Reconciliation Procedure

1. **Inspect the exact uncertain slot and receipt:**
   ```bash
   aws lambda invoke \
     --region ap-south-1 \
     --function-name launchlayer-hawkeye \
     --cli-binary-format raw-in-base64-out \
     --payload '{"action":"hawkeye_schedule_status","day":"<TODAY_IST_YYYY-MM-DD>"}' \
     /tmp/hawkeye-status-out.json
   cat /tmp/hawkeye-status-out.json
   ```
2. **Run authoritative platform readback (`hawkeye_reconcile_native`):**
   ```bash
   aws lambda invoke \
     --region ap-south-1 \
     --function-name launchlayer-hawkeye \
     --cli-binary-format raw-in-base64-out \
     --payload '{"action":"hawkeye_reconcile_native","day":"<TODAY_IST_YYYY-MM-DD>"}' \
     /tmp/hawkeye-reconcile-out.json
   cat /tmp/hawkeye-reconcile-out.json
   ```
3. **Cross-check directly on the platform if readback is inconclusive:**
   - **YouTube:** Open YouTube Studio -> Content (`UCOafZATka7QRig0GFKX9n6w`) and verify whether the video/Short exists (including Draft/Private/Processing items).
   - **Instagram:** Check `@launchlayer.tech` profile/Reels and Meta container `status_code` (`FINISHED`, `IN_PROGRESS`, `ERROR`, `EXPIRED`).
4. **Resolve strictly based on observed evidence:**
   - **Confirmed live on platform:** Record the authoritative provider media ID and transition the receipt to `PUBLISHED`. Do **not** republish.
   - **Confirmed absent / failed on platform (e.g., Meta `ERROR`/`EXPIRED`, no YouTube video ID created):** Clear the `UNCERTAIN` channel lock only after confirming root cause (e.g., expired token, timeout, invalid media spec) and schedule a new future slot if still desired.
5. **Re-run `hawkeye_schedule_status`** to confirm the channel lock is cleared and receipts are consistent.

---

## 6. Emergency Kill Switch & Full Rollback Procedure

Execute these layers in order whenever unexpected publishing behavior, budget pressure, credential failure, or platform errors occur:

### Layer 1 — Instant Software Kill Switch (`< 1 second`, zero deploy)

Immediately halts all autonomous publishing ticks in DynamoDB (`nickfury#autonomy#config-v1`):

- **Via FRIDAY API (`POST /chat`):**
  ```json
  {
    "action": "autonomy_kill_switch",
    "scope": "GLOBAL",
    "engaged": true,
    "reason": "Emergency Hawkeye scheduling pause",
    "confirm": true
  }
  ```
- **Or directly via AWS CLI (DynamoDB atomic update):**
  ```bash
  aws dynamodb update-item \
    --region ap-south-1 \
    --table-name launchlayer-friday-next \
    --key '{"pk":{"S":"nickfury#autonomy#config-v1"}}' \
    --update-expression "SET kill_switch = :true" \
    --expression-attribute-values '{":true":{"BOOL":true}}'
  ```

### Layer 2 — Disable EventBridge Scheduler Rule (`< 5 seconds`)

Stops all scheduled ticks to `launchlayer-hawkeye`:

```bash
aws events disable-rule \
  --region ap-south-1 \
  --name launchlayer-hawkeye-scheduler

# Confirm both scheduler and legacy rule are DISABLED
aws events describe-rule --region ap-south-1 --name launchlayer-hawkeye-scheduler --query '{Name:Name,State:State}'
aws events describe-rule --region ap-south-1 --name launchlayer-friday --query '{Name:Name,State:State}'
```

### Layer 3 — Hard Lambda Environment Kill Switch (`< 15 seconds`, independent of DynamoDB)

```bash
aws lambda update-function-configuration \
  --region ap-south-1 \
  --function-name launchlayer-hawkeye \
  --environment "Variables={WORKFLOW_TABLE=launchlayer-friday-next,AUTONOMY_ENABLED=false,AUTO_PUBLISH_ENABLED=false}"
```

### Layer 4 — Code Rollback via Versioned S3 Backup

Restore the previous verified package using the `ROLLBACK_REFERENCE` recorded during deployment (via `Avengers CI/CD` `workflow_dispatch` with `operation: rollback` or CLI):

```bash
python bootstrap/avengers_cd.py \
  --operation rollback \
  --function launchlayer-hawkeye \
  --backup-sha256 <BACKUP_SHA256> \
  --backup-version <BACKUP_VERSION_ID> \
  --expected-live-sha256 <EXPECTED_LIVE_SHA256>
```

### Layer 5 — Post-Incident Audit & Safe Recovery

1. Inspect `/aws/lambda/launchlayer-hawkeye` CloudWatch logs for the incident window.
2. Run `hawkeye_schedule_status` and reconcile any `UNCERTAIN` slots using `hawkeye_reconcile_native` (Section 5) before re-enabling anything.
3. Confirm `launchlayer-daredevil` still has `NATIVE_SEND_ENABLED="false"` and monthly spend remains within the **INR 300/month** cap.
4. Keep `kill_switch = true`, `AUTONOMY_ENABLED=false`, `AUTO_PUBLISH_ENABLED=false`, and `launchlayer-hawkeye-scheduler` `DISABLED` until the root cause is fixed, verified by CI + THOR, and explicitly re-approved by the owner.
