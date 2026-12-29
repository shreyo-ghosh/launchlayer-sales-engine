# P0 — Hawkeye Autonomous Scheduling Terraform Proposal

> **Status:** Reviewable, non-destructive proposal (**not applied**).
> Do **not** apply this standalone module blindly without first inspecting live AWS drift and reconciling with the owning `nick-fury` Terraform state.
> `nick-fury/*.tf` and `friday-next/*.tf` are intentionally untouched so the code-only `bootstrap/avengers_cd.py` `INFRA_BASELINE` release gate stays green until the owner separately reviews and applies infrastructure changes.

## Guardrails & Cost Model

| Constraint | Value in This Proposal |
|---|---|
| AWS Account / Region | `197517025619` / `ap-south-1` (Mumbai) |
| Terraform / AWS Provider | `~> 1.13.0` / `hashicorp/aws ~> 6.0` |
| Incremental Monthly Cost | **INR 0** (stays within INR 300/month / ~USD 2.50/month all-inclusive cap) |
| New Paid Services | **Zero** — reuses existing DynamoDB on-demand table (`launchlayer-friday-next`), existing private versioned S3 bucket (`launchlayer-sales-dev-197517025619-ap-south-1`), existing SSM Standard parameters, free EventBridge scheduled rule, and ARM64 Lambda free tier |
| Auth / Secrets | GitHub Actions OIDC only; no PATs, no hardcoded credentials, **no Publora** |
| Activation Gates | `autonomy_enabled = false`, `auto_publish_enabled = false` by default (`launchlayer-hawkeye-scheduler` starts `DISABLED`) |
| Sales / Outbound Guard | Untouched; `launchlayer-daredevil` remains `NATIVE_SEND_ENABLED = "false"` |

---

## Live Drift & Gaps Observed

The checked-in `nick-fury/hawkeye.tf` and `nick-fury/main.tf` diverge from what is required (and partially present live) for reliable autonomous YouTube and Instagram scheduling:

1. **Unmanaged live inline IAM policy (`native-campaign-delivery`):**
   - Role `launchlayer-hawkeye` has an unmanaged live inline policy `native-campaign-delivery` outside the owning Terraform state (previously documented in `proposals/r14-hawkeye-iam/`).
   - This proposal includes an `import` block (`launchlayer-hawkeye:native-campaign-delivery`) to bring it under explicit least-privilege management without destroying or replacing the role.
2. **Missing `s3:ListBucket` for S3 package discovery:**
   - Live policy only covered object reads (`s3:GetObjectVersion` under `hawkeye-campaign/*`).
   - Autonomous package ingestion (`hawkeye_ingest_s3_package`) requires `s3:ListBucket` on `arn:aws:s3:::launchlayer-sales-dev-197517025619-ap-south-1` strictly conditioned on `StringLike` `"s3:prefix" = ["hawkeye-campaign/packages/*"]`, plus `s3:GetObject` and `s3:GetObjectVersion` scoped strictly to `hawkeye-campaign/*`.
3. **Scoped autonomy ledger & native-only SSM reads (no Publora):**
   - `dynamodb:GetItem` and `dynamodb:PutItem` on `launchlayer-friday-next` strictly conditioned on `ForAllValues:StringLike` `dynamodb:LeadingKeys` = `["nickfury#autonomy#*", "nickfury#delivery#*"]` with `Null = { "dynamodb:LeadingKeys" = "false" }`.
   - `ssm:GetParameter` scoped exclusively to `/launchlayer/youtube/oauth` and `/launchlayer/instagram/access-token` (**no** `/launchlayer/publora/secure-key`).
   - `events:DescribeRule` scoped strictly to `arn:aws:events:ap-south-1:197517025619:rule/launchlayer-friday` (to verify the legacy writer stays `DISABLED`).
   - `logs:CreateLogStream` and `logs:PutLogEvents` scoped to `/aws/lambda/launchlayer-hawkeye:*`.
4. **Lambda sizing cap (`128 MB` / `75s`) vs. real video uploads (`48.8 MB`):**
   - `nick-fury/hawkeye.tf` currently configures `memory_size = 128` and `timeout = 75`.
   - Uploading a `48.8 MB` long-form YouTube video (resumable upload + SHA-256 verification) or publishing an Instagram Reel (presigned S3 transfer + Meta container `FINISHED` polling) risks OOM at `128 MB` and hard timeout at `75s` (which can leave a slot `UNCERTAIN`).
   - Target sizing in this proposal's variables/outputs: `hawkeye_memory_mb = 256` and `hawkeye_timeout_seconds = 300` (reconcile in `nick-fury/hawkeye.tf` during the separate owner-approved infrastructure apply).
5. **Schedule window gap (`06:30–20:00 IST` only):**
   - `nick-fury/main.tf` runs `launchlayer-nick-fury-half-hour` on `cron(0,30 1-14 * * ? *)`, which only covers `06:30–20:00 IST`. Late-evening IST publishing slots (`20:30–23:30 IST`) and overnight missed-schedule recovery/reconciliation are completely missed.
   - This proposal adds a decoupled 24x7 half-hour EventBridge rule `launchlayer-hawkeye-scheduler` (`cron(0,30 * * * ? *)`) targeting `launchlayer-hawkeye` directly with `{"action":"hawkeye_run_scheduler"}` and `retry_policy { maximum_retry_attempts = 0, maximum_event_age_in_seconds = 60 }`, decoupled from Nick Fury editorial blocks at **INR 0** incremental cost.
6. **Missing opt-in environment variables (`AUTONOMY_ENABLED`, `AUTO_PUBLISH_ENABLED`):**
   - `nick-fury/hawkeye.tf` only sets `WORKFLOW_TABLE = "launchlayer-friday-next"`.
   - Both `AUTONOMY_ENABLED` and `AUTO_PUBLISH_ENABLED` default to `false` here and must remain `"false"` until independent owner approval.

---

## Validation & Non-Destructive Plan Steps

### 1. Offline Formatting & Syntax Validation (Safe Anywhere)

```bash
terraform -chdir=proposals/p0-hawkeye-scheduling fmt -check
terraform -chdir=proposals/p0-hawkeye-scheduling init -backend=false -input=false
terraform -chdir=proposals/p0-hawkeye-scheduling validate
```

### 2. Read-Only Live Drift Inspection (Authorized Non-Root Operator, `ap-south-1`)

```bash
# Confirm exact AWS account (must be 197517025619, non-root)
aws sts get-caller-identity

# Inspect current unmanaged inline policy on launchlayer-hawkeye
aws iam list-role-policies --role-name launchlayer-hawkeye
aws iam get-role-policy \
  --role-name launchlayer-hawkeye \
  --policy-name native-campaign-delivery

# Inspect current Lambda sizing & environment variables
aws lambda get-function-configuration \
  --region ap-south-1 \
  --function-name launchlayer-hawkeye \
  --query '{MemorySize:MemorySize,Timeout:Timeout,Architectures:Architectures,EnvKeys:keys(Environment.Variables)}'

# Confirm legacy writer rule is DISABLED and check existing scheduler rules
aws events describe-rule --region ap-south-1 --name launchlayer-friday --query '{Name:Name,State:State}'
aws events list-rules --region ap-south-1 --name-prefix launchlayer- --query 'Rules[].{Name:Name,State:State,Schedule:ScheduleExpression}'
```

### 3. Non-Destructive Plan Preview (Private Working Copy Outside Git)

> **Never commit** `.tfstate`, `.tfvars`, or `.tfplan` files into this public repository.

Copy `proposals/p0-hawkeye-scheduling/main.tf` into a private directory outside the repository, then run:

```bash
terraform init -input=false
terraform validate
terraform plan -input=false -out=p0-hawkeye.tfplan
```

Expected plan with default variables (`autonomy_enabled = false`, `auto_publish_enabled = false`):
- **1 import & in-place update:** `aws_iam_role_policy.native_campaign_delivery` (`launchlayer-hawkeye:native-campaign-delivery`) — inspect the exact JSON diff against the live inline policy and reject any unintended removal of required permissions.
- **3 creates:**
  - `aws_cloudwatch_event_rule.hawkeye_scheduler` (`launchlayer-hawkeye-scheduler`, `cron(0,30 * * * ? *)`, `state = "DISABLED"`)
  - `aws_lambda_permission.hawkeye_scheduler` (`AllowHawkeyeSchedulerTick`)
  - `aws_cloudwatch_event_target.hawkeye_scheduler` (`{"action":"hawkeye_run_scheduler"}`, `maximum_retry_attempts = 0`, `maximum_event_age_in_seconds = 60`)
- **0 destroys** and **0 modifications** to existing roles, DynamoDB tables, S3 buckets, SSM parameters, or `launchlayer-daredevil`.

### 4. Reconciling Into the Owning `nick-fury` Module (Owner-Approved Infra PR)

To avoid split Terraform state between this proposal and `nick-fury/`:

1. Merge the reviewed policy statements and `launchlayer-hawkeye-scheduler` resources into `nick-fury/hawkeye.tf` in a dedicated owner-approved infrastructure PR.
2. In the same infrastructure PR, update `aws_lambda_function.hawkeye` in `nick-fury/hawkeye.tf`:
   - `memory_size = 256`
   - `timeout = 300`
   - `environment.variables`: add `AUTONOMY_ENABLED = "false"` and `AUTO_PUBLISH_ENABLED = "false"` (explicitly off until activation step).
3. Run `terraform -chdir=nick-fury plan` against the owning S3 backend, import `launchlayer-hawkeye:native-campaign-delivery` if not already in state:
   ```bash
   terraform -chdir=nick-fury import aws_iam_role_policy.native_campaign_delivery launchlayer-hawkeye:native-campaign-delivery
   ```
4. Review the exact plan output and apply without `-auto-approve`.
5. After verified apply, update `INFRA_BASELINE` in `bootstrap/avengers_cd.py` to the merged infrastructure commit SHA so `Avengers CI/CD` code-only deployments continue cleanly.

### 5. Activating Only After Independent Owner Approval

Once code is deployed, credentials pass health checks, and `nickfury#autonomy#config-v1` is configured (see [`docs/runbooks/hawkeye-autonomous-scheduling.md`](../../docs/runbooks/hawkeye-autonomous-scheduling.md)):

```bash
terraform plan \
  -var="autonomy_enabled=true" \
  -var="auto_publish_enabled=true" \
  -out=p0-hawkeye-enable.tfplan
```

Verify the plan changes only the scheduler rule `state` (`DISABLED` -> `ENABLED`) and (when reconciled in `nick-fury/hawkeye.tf`) `AUTONOMY_ENABLED` / `AUTO_PUBLISH_ENABLED` from `"false"` to `"true"`.

---

## Rollback Commands

If any issue is observed after applying infrastructure changes:

```bash
# 1. Immediately disable the decoupled EventBridge scheduler rule (< 5s)
aws events disable-rule \
  --region ap-south-1 \
  --name launchlayer-hawkeye-scheduler

# 2. Immediately force Lambda env kill switch to false (preserves WORKFLOW_TABLE)
aws lambda update-function-configuration \
  --region ap-south-1 \
  --function-name launchlayer-hawkeye \
  --environment "Variables={WORKFLOW_TABLE=launchlayer-friday-next,AUTONOMY_ENABLED=false,AUTO_PUBLISH_ENABLED=false}"

# 3. Revert Terraform plan with opt-in gates set back to false
terraform plan \
  -var="autonomy_enabled=false" \
  -var="auto_publish_enabled=false" \
  -out=p0-hawkeye-rollback.tfplan
terraform apply p0-hawkeye-rollback.tfplan
```

> **Never** run `terraform destroy` against shared state or delete `launchlayer-hawkeye`, `launchlayer-friday-next`, or `launchlayer-sales-dev-197517025619-ap-south-1`. For full emergency kill switch and code rollback procedures, see [`docs/runbooks/hawkeye-autonomous-scheduling.md`](../../docs/runbooks/hawkeye-autonomous-scheduling.md).
