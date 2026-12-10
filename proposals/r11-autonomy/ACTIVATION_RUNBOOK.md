# LaunchLayer Avengers — Autonomy Activation Runbook (R11)

**Status:** Code deployed with **all autonomous flags OFF by default**.  
**Important:** Do **NOT** apply any `.tf` changes or flip production flags without explicit owner approval. `.github/workflows/avengers-cd.yml` deploys code only and stops if any `.tf` file differs from `INFRA_BASELINE` (`13cdc195475439ccd36dda6ffeb68a16e7ca58cc`) or if `launchlayer-daredevil` `NATIVE_SEND_ENABLED` is not `"false"` (`bootstrap/avengers_cd.py`).

---

## 1. Local Environment & `terraform plan` Verification Status

Checked on `2026-12-10` from `/Users/shreyo.ghosh/Documents/ll-autonomy`:
- `terraform -chdir=nick-fury fmt -check` -> PASS
- `terraform -chdir=friday-next fmt -check` -> PASS
- `terraform -chdir=proposals/r43-activation fmt -check` -> PASS
- `terraform -chdir=infra fmt -check` -> PASS
- `terraform -chdir=... validate`: Local workstation has Terraform `1.5.7`, while modules require `~> 1.13.0` (`1.13.3` runs in GitHub Actions CI).
- Live `terraform plan`: **Not run** because local AWS credentials returned `InvalidClientTokenId` on `aws sts get-caller-identity`. Run the exact `terraform plan` commands below from an authorized operator shell (`Account: 197517025619`, non-root) after staging the approved Terraform diff.

---

## 2. Credentials & SSM Parameters Required (Zero Secrets in argv)

**Connect accounts with the helper:** [`docs/runbooks/connect-accounts.md`](../../docs/runbooks/connect-accounts.md) lists the exact commands (`python3 scripts/connect_credentials.py check|youtube|instagram|gmail|calendly`), their prompts and renewals. The helper stores the shapes below, verifies the account identity, and never puts a secret on argv. Connecting accounts flips no flag.

Never paste tokens on the command line (`--value "$SECRET"` enters shell history and process lists).

| SSM Parameter (`ap-south-1`, `SecureString`) | Used By | Required Scopes / Format | Status Check Command |
|---|---|---|---|
| `/launchlayer/gmail/oauth` | Daredevil (`ReadMailbox`) | `gmail.readonly` for `admin@launchlayer.in` | `aws ssm get-parameter --name /launchlayer/gmail/oauth --query Parameter.Type` |
| `/launchlayer/gmail/send-oauth` | Daredevil (`GmailTransport`) | JSON `{"client_id","client_secret","refresh_token","token_uri","scopes":[gmail.send, gmail.metadata],"account"}`, exactly those two scopes, for `admin@launchlayer.in` (separate grant, `include_granted_scopes=false`) | `connect_credentials.py gmail` checks `users.getProfile` before storing |
| `/launchlayer/calendly/read-token` | Vision, analytics, legacy manager & Daredevil bookings | **Raw** personal access token string (Vision/analytics send it as-is; Daredevil also accepts legacy JSON `{"access_token": "..."}`) | `connect_credentials.py calendly` checks `users/me` |
| `/launchlayer/publora/secure-key` | Hawkeye (LinkedIn single writer) | Publora API key (`SecureString`) | Run `hawkeye_preflight` |
| `/launchlayer/gemini/api-key` | Spider-Man (free tier) | Google AI Studio key (`gemini-3.1-flash-lite`) | Run `spiderman_connection_probe` |
| `/launchlayer/youtube/oauth` | Captain America, Hawkeye **and** live analytics (one shared credential) | JSON `{"client_id","client_secret","refresh_token","token_uri","scopes":[…]}` with all four full-URL scopes `youtube.readonly`, `yt-analytics.readonly`, `youtube.upload` (Hawkeye checks the `scopes` list), `youtube.force-ssl` (comment reply) for channel `UCOafZATka7QRig0GFKX9n6w` | `connect_credentials.py youtube` checks granted scopes and the channel |
| `/launchlayer/instagram/access-token` | Captain America, Hawkeye & analytics | **Raw** long-lived Instagram Login token (`graph.instagram.com/v25.0`) for `17841476097716229` (`launchlayer.tech`) with `instagram_business_basic`, `instagram_business_manage_comments` (comment replies), `instagram_business_content_publish` (posting), `instagram_business_manage_insights` (analytics). Private-reply DMs additionally need `instagram_business_manage_messages`, which the current token lacks: keep DMs OFF | `connect_credentials.py instagram` checks `/me` and records expiry |
| `/launchlayer/instagram/token-meta` | `check`, analytics expiry note | **String** (not secret): `expires_at`, `renew_by`, host, username | Written by the same step; 60-day token, warning under 14 days |

For any other SecureString, write from a `0600` file and delete it afterwards:
```bash
umask 077
tmp="$(mktemp)"; ${EDITOR:-vi} "$tmp"     # paste the value in the editor, never with echo
aws ssm put-parameter --region ap-south-1 --name <NAME> --type SecureString --overwrite --value "file://$tmp"
rm -P "$tmp"
```

---

## 3. Exact Terraform Plan (Diffs to Apply Upon Owner Approval)

### 3A. `friday-next/main.tf` — Unified Autonomy Reads, Escalation Decide, & Spend Guard

```diff
--- a/friday-next/main.tf
+++ b/friday-next/main.tf
@@ -155,6 +155,7 @@ resource "aws_iam_role_policy" "chat" {
     Statement = [
       { Effect = "Allow", Action = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem"], Resource = aws_dynamodb_table.chat.arn, Condition = { "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = ["user#*", "quota#user#*"] }, Null = { "dynamodb:LeadingKeys" = "false" } } },
       { Effect = "Allow", Action = "dynamodb:GetItem", Resource = aws_dynamodb_table.chat.arn, Condition = { "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = ["nickfury#plan#*", "nickfury#delivery#*"] }, Null = { "dynamodb:LeadingKeys" = "false" } } },
+      { Effect = "Allow", Action = ["dynamodb:GetItem", "dynamodb:PutItem"], Resource = aws_dynamodb_table.chat.arn, Condition = { "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = ["nickfury#autonomy#*"] }, Null = { "dynamodb:LeadingKeys" = "false" } } },
       { Effect = "Allow", Action = ["dynamodb:GetItem"], Resource = "arn:aws:dynamodb:ap-south-1:${var.account_id}:table/launchlayer-sales-dev-ledger", Condition = { "ForAllValues:StringEquals" = { "dynamodb:LeadingKeys" = ["friday#manager", "friday#drafts#2026-12-07"] }, Null = { "dynamodb:LeadingKeys" = "false" } } },
       { Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"], Resource = "${aws_cloudwatch_log_group.chat.arn}:*" },
       { Effect = "Allow", Action = "bedrock:InvokeModel", Resource = "arn:aws:bedrock:ap-south-1:${var.account_id}:inference-profile/${local.model}" },
@@ -184,10 +185,11 @@ resource "aws_lambda_function" "chat" {
   environment {
     variables = {
-      CHAT_TABLE       = aws_dynamodb_table.chat.name
-      MODEL_ID         = local.model
-      CLIENT_ID        = aws_cognito_user_pool_client.friday.id
-      ISSUER           = local.issuer
-      OPERATIONS_TABLE = "launchlayer-sales-dev-ledger"
+      CHAT_TABLE                    = aws_dynamodb_table.chat.name
+      MODEL_ID                      = local.model
+      CLIENT_ID                     = aws_cognito_user_pool_client.friday.id
+      ISSUER                        = local.issuer
+      OPERATIONS_TABLE              = "launchlayer-sales-dev-ledger"
+      AUTONOMY_BUDGET_GUARD_ENABLED = "true"
     }
   }
```

### 3B. `proposals/r43-activation/main.tf` — Daredevil Autonomous Email, Bookings, Batch & Enrichment

```diff
--- a/proposals/r43-activation/main.tf
+++ b/proposals/r43-activation/main.tf
@@ -37,7 +37,16 @@ locals {
   review_keys = [
     "${local.owner}#crm-v1",
     "${local.owner}#sales-review-v1",
     "${local.owner}#sales-suppression-v1#*",
-    "${local.owner}#native-sales-slot#*"
+    "${local.owner}#native-sales-slot#*",
+    "${local.owner}#autonomy-*"
   ]
+  autonomy_shared_keys = [
+    "nickfury#autonomy#*"
+  ]
+  ledger_send_keys = [
+    "sales#consent#v2#*",
+    "sales#suppress#v2#*",
+    "sales#recipient#v2#*",
+    "sales#approval#v2#*",
+    "sales#quota#*"
+  ]
 }
 
 resource "aws_iam_role_policy" "review_only" {
   name = "r43-native-sales-review-only"
   role = aws_iam_role.worker.id
 
   policy = jsonencode({
     Version = "2012-10-17"
     Statement = [
-      { Effect = "Allow", Action = "dynamodb:GetItem", Resource = local.workflow, Condition = { "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = concat(local.review_keys, ["nickfury#buyers#*#v2"]) }, Null = { "dynamodb:LeadingKeys" = "false" } } },
-      { Effect = "Allow", Action = "dynamodb:PutItem", Resource = local.workflow, Condition = { "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = local.review_keys }, Null = { "dynamodb:LeadingKeys" = "false" } } },
-      { Effect = "Allow", Action = "dynamodb:GetItem", Resource = local.ledger, Condition = { "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = ["sales#consent#v2#*", "sales#suppress#v2#*", "sales#recipient#v2#*"] }, Null = { "dynamodb:LeadingKeys" = "false" } } },
-      { Effect = "Allow", Action = "ssm:GetParameter", Resource = "arn:aws:ssm:ap-south-1:${local.account}:parameter/launchlayer/gmail/oauth" },
+      { Effect = "Allow", Action = "dynamodb:GetItem", Resource = local.workflow, Condition = { "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = concat(local.review_keys, local.autonomy_shared_keys, ["nickfury#buyers#*#v2"]) }, Null = { "dynamodb:LeadingKeys" = "false" } } },
+      { Effect = "Allow", Action = "dynamodb:PutItem", Resource = local.workflow, Condition = { "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = concat(local.review_keys, local.autonomy_shared_keys) }, Null = { "dynamodb:LeadingKeys" = "false" } } },
+      { Effect = "Allow", Action = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem"], Resource = local.ledger, Condition = { "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = local.ledger_send_keys }, Null = { "dynamodb:LeadingKeys" = "false" } } },
+      { Effect = "Allow", Action = "ssm:GetParameter", Resource = [
+        "arn:aws:ssm:ap-south-1:${local.account}:parameter/launchlayer/gmail/oauth",
+        "arn:aws:ssm:ap-south-1:${local.account}:parameter/launchlayer/gmail/send-oauth",
+        "arn:aws:ssm:ap-south-1:${local.account}:parameter/launchlayer/calendly/read-token"
+      ] },
       { Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"], Resource = "${aws_cloudwatch_log_group.worker.arn}:*" }
     ]
   })
 }
@@ -81,8 +90,14 @@ resource "aws_lambda_function" "worker" {
   environment {
     variables = {
-      NATIVE_CRM_OWNER    = local.owner
-      NATIVE_SEND_ENABLED = "false"
+      NATIVE_CRM_OWNER               = local.owner
+      AUTONOMY_ENABLED               = "true"
+      NATIVE_SEND_ENABLED            = "true"
+      AUTO_EMAIL_WARM_ENABLED        = "true"
+      AUTO_EMAIL_COLD_BATCH_ENABLED  = "true"
+      AUTO_BOOKING_ENABLED           = "true"
+      AUTO_ENRICH_ENABLED            = "true"
     }
   }
```

### 3C. `nick-fury/` Modules — Spend Ledger, Auto-Publish, Auto-Comment, & Weekly Schedule

1. **`nick-fury/doctor_strange.tf`, `nick-fury/iron_man.tf`, `nick-fury/spiderman.tf`**:
   Add `nickfury#autonomy#*` to `dynamodb:GetItem` and `dynamodb:PutItem` so the 90% projected spend hard stop (`nickfury#autonomy#spend-v1#*`, `nickfury#autonomy#config-v1`) is enforced and metered across Bedrock & Gemini calls:
   ```hcl
   { Effect = "Allow", Action = ["dynamodb:GetItem", "dynamodb:PutItem"], Resource = local.workflow, Condition = { "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = ["nickfury#autonomy#*"] }, Null = { "dynamodb:LeadingKeys" = "false" } } }
   ```
   (And in `spiderman.tf`, set `GEMINI_FREE_TIER_CONFIRMED = true` via `-var="spiderman_gemini_confirmed=true"`.)

2. **`nick-fury/hawkeye.tf`**:
   Add `nickfury#autonomy#*` `GetItem`/`PutItem`, official YouTube/Instagram SSM `GetParameter` access, and env flags (`AUTONOMY_ENABLED = "true"`, `AUTO_PUBLISH_ENABLED = "true"`):
   ```hcl
   # Inside aws_iam_role_policy.hawkeye Statement:
   { Effect = "Allow", Action = ["dynamodb:GetItem", "dynamodb:PutItem"], Resource = local.workflow, Condition = { "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = ["nickfury#delivery#*", "nickfury#autonomy#*"] }, Null = { "dynamodb:LeadingKeys" = "false" } } },
   { Effect = "Allow", Action = "ssm:GetParameter", Resource = [
     "arn:aws:ssm:ap-south-1:${var.account_id}:parameter/launchlayer/publora/secure-key",
     "arn:aws:ssm:ap-south-1:${var.account_id}:parameter/launchlayer/youtube/oauth",
     "arn:aws:ssm:ap-south-1:${var.account_id}:parameter/launchlayer/instagram/access-token"
   ] },
   ```
   ```hcl
   # Inside aws_lambda_function.hawkeye environment.variables:
   WORKFLOW_TABLE       = local.table
   AUTONOMY_ENABLED     = "true"
   AUTO_PUBLISH_ENABLED = "true"
   ```

3. **`nick-fury/captain_america.tf`**:
   `captain_america.tf` already grants `ssm:GetParameter` for `/launchlayer/youtube/oauth` and `/launchlayer/instagram/access-token`. Add `nickfury#autonomy#*` `GetItem`/`PutItem`, optional Nova Micro invoke permission (for AI fallback Q&A when `ai_fallback_enabled` is turned on and projected spend is `< 90%`), and env flags (`AUTONOMY_ENABLED = "true"`, `AUTO_COMMENT_ENABLED = "true"`, `AUTO_COMMENT_DM_ENABLED = "true"`):
   ```hcl
   { Effect = "Allow", Action = ["dynamodb:GetItem", "dynamodb:PutItem"], Resource = local.workflow, Condition = { "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = ["nickfury#autonomy#*"] }, Null = { "dynamodb:LeadingKeys" = "false" } } },
   { Effect = "Allow", Action = "bedrock:InvokeModel", Resource = "arn:aws:bedrock:ap-south-1:${var.account_id}:inference-profile/apac.amazon.nova-micro-v1:0" },
   { Effect = "Allow", Action = "bedrock:InvokeModel", Resource = sort(tolist(var.strategy_bedrock_destinations)), Condition = { ArnEquals = { "bedrock:InferenceProfileArn" = "arn:aws:bedrock:ap-south-1:${var.account_id}:inference-profile/apac.amazon.nova-micro-v1:0" } } },
   ```
   ```hcl
   # Inside aws_lambda_function.captain_america environment.variables:
   WORKFLOW_TABLE          = local.table
   AUTONOMY_ENABLED        = "true"
   AUTO_COMMENT_ENABLED    = "true"
   AUTO_COMMENT_DM_ENABLED = "true"
   ```

4. **`nick-fury/main.tf`**:
   Add `nickfury#autonomy#*` `GetItem` to manager policy, plus env flags `AUTONOMY_ENABLED = "true"`, `AUTO_PUBLISH_ENABLED = "true"`, `AUTO_COMMENT_ENABLED = "true"` (and keep `DAREDEVIL_FUNCTION = "launchlayer-daredevil"`) so the existing `half-hour` EventBridge schedule (`cron(0,30 1-14 * * ? *)`, covering `06:30–19:30/20:00 IST`) dispatches `launchlayer-daredevil` at the 4 sales slots (`11:00`, `14:00`, `17:00`, `20:00` IST) plus `hawkeye_auto_publish` and `captain_america_auto_respond`.
   Verify existing `launchlayer-friday` legacy EventBridge rule remains `DISABLED` (single writer per channel invariant).

### 3D. `infra/main.tf` — Monthly Budget Target Raise (₹300 -> ₹500)

```diff
--- a/infra/main.tf
+++ b/infra/main.tf
@@ -20,7 +20,7 @@ variable "monthly_alert_usd" {
   type        = number
   description = "Account-wide AWS Budgets alert threshold in USD. Set after reviewing the INR target, taxes and exchange rate."
   validation {
-    condition     = var.monthly_alert_usd >= 0.01 && var.monthly_alert_usd <= 3
-    error_message = "Set a conservative USD alert threshold between 0.01 and 3."
+    condition     = var.monthly_alert_usd >= 0.01 && var.monthly_alert_usd <= 6
+    error_message = "Set a conservative USD alert threshold between 0.01 and 6."
   }
 }
@@ -102,7 +102,7 @@ resource "aws_lambda_function" "engine" {
       TABLE_NAME          = aws_dynamodb_table.ledger.name
-      MONTHLY_LIMIT_PAISE = "30000"
+      MONTHLY_LIMIT_PAISE = "50000"
     }))
   }
```

### 3E. `bootstrap/avengers_cd.py` Baseline Update (After Terraform Apply)

After applying the approved `.tf` diffs above:
1. Update `INFRA_BASELINE` in `bootstrap/avengers_cd.py` to the merged Terraform commit SHA.
2. Update `worker_review_only` in `bootstrap/avengers_cd.py` only when intentionally transitioning `launchlayer-daredevil` from `NATIVE_SEND_ENABLED="false"` to `"true"`.

---

## 4. Operator Plan & Staged Activation Checklist

```bash
# 0. Precheck AWS identity (must be account 197517025619, non-root)
aws sts get-caller-identity

# 1. Read-only plans first after applying approved .tf diffs locally on a dedicated infra branch
terraform -chdir=infra plan -var="account_id=197517025619" -var="monthly_alert_usd=5.00"
terraform -chdir=friday-next plan -var-file=...
terraform -chdir=nick-fury plan -var-file=... -var="spiderman_gemini_confirmed=true"
terraform -chdir=proposals/r43-activation plan -var="owner_principal=user#<SUB>" -var="package_path=..."
```

Recommended phased enablement via FRIDAY dashboard (`autonomy_config_preview` -> `autonomy_config_commit`):
1. **Stage 1 (Shadow & Budget Guard):** Enable `AUTONOMY_BUDGET_GUARD_ENABLED=true`, verify `autonomy_status` shows `budget_target_inr: 500`, `hard_stop_inr: 450`, `kill_switch: false`.
2. **Stage 2 (Warm Email + Bookings + Lead Enrichment):** Set `global_enabled: true`, `email.warm_enabled: true`, `email.booking_confirmations_enabled: true`, `email.warmup_enabled: true`, `email.warmup_start_day: "YYYY-MM-DD"` (starts at 5/day for 7 days -> 10/day -> 20/day), `extras.lead_enrichment_enabled: true`. Keep `cold_batch_enabled: false` until verified.
3. **Stage 3 (Cold Batch + LinkedIn Auto-Publish + Safe Comments):** Enable `email.cold_batch_enabled: true` (cold drafts still stay in `PENDING_APPROVAL` until one-tap `autonomy_batch_approve`), `social.auto_publish_enabled: true`, `social.channels.LinkedIn.enabled: true`, `comments.auto_reply_enabled: true`.
4. **Stage 4 (YouTube & Instagram Official APIs):** Once `/launchlayer/youtube/oauth` (`youtube.upload`) and `/launchlayer/instagram/access-token` (`instagram_business_content_publish`) are stored and verified, enable `social.channels.YouTube.enabled: true`. Enable `social.channels.Instagram.enabled: true` only after the Hawkeye Reel-status fix below ships. Enable `comments.dm_enabled: true` and `AUTO_COMMENT_DM_ENABLED` only after `instagram_business_manage_messages` is added to the Meta app, a new token is stored, and one private reply is tested by hand.

**Open issue (separate backend PR):** `nick-fury/hawkeye.py` `_publish_instagram_official` (lines 728-757) calls `media_publish` (line 751) immediately after creating the Reel container, without polling `GET /<CONTAINER_ID>?fields=status_code` until `FINISHED`, as Meta's content-publishing guide requires for video. The identity check on line 739 also sends the token in the URL query instead of the Bearer header. Details: `docs/runbooks/connect-accounts.md`.

---

## 5. Emergency Kill Switch & Instant Rollback

1. **Instant Software Kill Switch (< 1s, no deploy needed):**
   Call `POST /chat` with `{"action": "autonomy_kill_switch", "scope": "GLOBAL", "engaged": true, "reason": "Emergency pause", "confirm": true}` (or per-channel `scope`: `"email"`, `"comments"`, `"LinkedIn"`, `"Instagram"`, `"YouTube"`).
2. **Hard Lambda Env Override (< 15s, independent of DynamoDB):**
   ```bash
   aws lambda update-function-configuration --region ap-south-1 --function-name launchlayer-daredevil --environment "Variables={NATIVE_CRM_OWNER=user#<SUB>,NATIVE_SEND_ENABLED=false,AUTONOMY_ENABLED=false}"
   aws lambda update-function-configuration --region ap-south-1 --function-name launchlayer-hawkeye --environment "Variables={WORKFLOW_TABLE=launchlayer-friday-next,AUTONOMY_ENABLED=false,AUTO_PUBLISH_ENABLED=false}"
   aws lambda update-function-configuration --region ap-south-1 --function-name launchlayer-captain-america --environment "Variables={WORKFLOW_TABLE=launchlayer-friday-next,AUTONOMY_ENABLED=false,AUTO_COMMENT_ENABLED=false}"
   ```
