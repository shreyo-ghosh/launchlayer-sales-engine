# Self-contained, reviewable, non-destructive Terraform proposal for P0 Hawkeye
# autonomous YouTube & Instagram scheduling.
#
# IMPORTANT:
# - Do NOT apply this standalone proposal without first inspecting live drift
#   and reconciling into the owning Terraform state (`nick-fury` module).
# - `nick-fury/*.tf` and `friday-next/*.tf` are intentionally untouched so the
#   code-only `bootstrap/avengers_cd.py` INFRA_BASELINE release gate stays green
#   until the owner separately reviews and applies infrastructure changes.
# - Incremental monthly cost: INR 0 (all-inclusive budget ceiling: INR 300/month,
#   ~USD 2.50/month; zero new paid services, no Publora, OIDC only).

terraform {
  required_version = "~> 1.13.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }
}

provider "aws" {
  region              = "ap-south-1"
  allowed_account_ids = ["197517025619"]
}

variable "account_id" {
  type        = string
  default     = "197517025619"
  description = "AWS account ID for LaunchLayer production (ap-south-1)."
  validation {
    condition     = var.account_id == "197517025619"
    error_message = "account_id must be the approved LaunchLayer AWS account 197517025619."
  }
}

variable "autonomy_enabled" {
  type        = bool
  default     = false
  description = "Master opt-in gate for Hawkeye autonomous scheduling. Must remain false until explicit owner approval."
}

variable "auto_publish_enabled" {
  type        = bool
  default     = false
  description = "Publishing opt-in gate for Hawkeye native YouTube & Instagram delivery. Must remain false until explicit owner approval."
}

variable "hawkeye_memory_mb" {
  type        = number
  default     = 256
  description = "Recommended launchlayer-hawkeye Lambda memory (MB) to safely stream/validate up to ~50 MB video packages (replaces 128 MB cap)."
  validation {
    condition     = var.hawkeye_memory_mb >= 256 && var.hawkeye_memory_mb <= 1024
    error_message = "hawkeye_memory_mb must be between 256 and 1024 MB to handle 48.8 MB+ video packages within the free tier budget."
  }
}

variable "hawkeye_timeout_seconds" {
  type        = number
  default     = 300
  description = "Recommended launchlayer-hawkeye Lambda timeout (seconds) for YouTube resumable uploads and Instagram container polling (replaces 75s cap)."
  validation {
    condition     = var.hawkeye_timeout_seconds >= 120 && var.hawkeye_timeout_seconds <= 900
    error_message = "hawkeye_timeout_seconds must be between 120 and 900 seconds."
  }
}

locals {
  region               = "ap-south-1"
  function_name        = "launchlayer-hawkeye"
  role_name            = "launchlayer-hawkeye"
  workflow_table_name  = "launchlayer-friday-next"
  media_bucket_name    = "launchlayer-sales-dev-${var.account_id}-${local.region}"
  workflow_table_arn   = "arn:aws:dynamodb:${local.region}:${var.account_id}:table/${local.workflow_table_name}"
  media_bucket_arn     = "arn:aws:s3:::${local.media_bucket_name}"
  hawkeye_lambda_arn   = "arn:aws:lambda:${local.region}:${var.account_id}:function:${local.function_name}"
  hawkeye_role_arn     = "arn:aws:iam::${var.account_id}:role/${local.role_name}"
  hawkeye_log_group    = "arn:aws:logs:${local.region}:${var.account_id}:log-group:/aws/lambda/${local.function_name}:*"
  legacy_friday_rule   = "arn:aws:events:${local.region}:${var.account_id}:rule/launchlayer-friday"
  scheduler_rule_name  = "launchlayer-hawkeye-scheduler"
  scheduler_expression = "cron(0,30 * * * ? *)"
  scheduler_active     = var.autonomy_enabled && var.auto_publish_enabled
}

# Reconcile the existing live unmanaged inline policy in-place rather than
# blindly recreating or overwriting unrelated statements. Verify exact live
# policy contents before planning/applying.
import {
  to = aws_iam_role_policy.native_campaign_delivery
  id = "${local.role_name}:native-campaign-delivery"
}

resource "aws_iam_role_policy" "native_campaign_delivery" {
  name = "native-campaign-delivery"
  role = local.role_name

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "ScopedAutonomyAndDeliveryLedger"
        Effect = "Allow"
        Action = [
          "dynamodb:GetItem",
          "dynamodb:PutItem",
        ]
        Resource = local.workflow_table_arn
        Condition = {
          "ForAllValues:StringLike" = {
            "dynamodb:LeadingKeys" = [
              "nickfury#autonomy#*",
              "nickfury#delivery#*",
            ]
          }
          Null = {
            "dynamodb:LeadingKeys" = "false"
          }
        }
      },
      {
        Sid    = "ScopedHawkeyeCampaignMediaRead"
        Effect = "Allow"
        Action = [
          "s3:GetObjectVersion",
          "s3:GetObject",
        ]
        Resource = "${local.media_bucket_arn}/hawkeye-campaign/*"
      },
      {
        Sid      = "ScopedHawkeyePackageDiscovery"
        Effect   = "Allow"
        Action   = "s3:ListBucket"
        Resource = local.media_bucket_arn
        Condition = {
          StringLike = {
            "s3:prefix" = ["hawkeye-campaign/packages/*"]
          }
        }
      },
      {
        Sid    = "NativeSocialCredentialsOnlyNoPublora"
        Effect = "Allow"
        Action = "ssm:GetParameter"
        Resource = [
          "arn:aws:ssm:${local.region}:${var.account_id}:parameter/launchlayer/youtube/oauth",
          "arn:aws:ssm:${local.region}:${var.account_id}:parameter/launchlayer/instagram/access-token",
        ]
      },
      {
        Sid      = "VerifyLegacyFridayRuleDisabled"
        Effect   = "Allow"
        Action   = "events:DescribeRule"
        Resource = local.legacy_friday_rule
      },
      {
        Sid    = "HawkeyeCloudWatchLogs"
        Effect = "Allow"
        Action = [
          "logs:CreateLogStream",
          "logs:PutLogEvents",
        ]
        Resource = local.hawkeye_log_group
      },
    ]
  })
}

# Independent 24x7 half-hour EventBridge scheduler decoupled from Nick Fury's
# 06:30-20:00 IST editorial window. Covers late-evening IST publishing slots and
# missed-schedule recovery/reconciliation at INR 0 incremental cost.
# Remains DISABLED by default until both autonomy_enabled and auto_publish_enabled
# are explicitly set to true by the owner.
resource "aws_cloudwatch_event_rule" "hawkeye_scheduler" {
  name                = local.scheduler_rule_name
  description         = "24x7 half-hour autonomous scheduling tick for launchlayer-hawkeye (decoupled from Nick Fury editorial blocks; INR 0 incremental cost)."
  schedule_expression = local.scheduler_expression
  state               = local.scheduler_active ? "ENABLED" : "DISABLED"
}

resource "aws_lambda_permission" "hawkeye_scheduler" {
  statement_id  = "AllowHawkeyeSchedulerTick"
  action        = "lambda:InvokeFunction"
  function_name = local.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.hawkeye_scheduler.arn
}

resource "aws_cloudwatch_event_target" "hawkeye_scheduler" {
  rule      = aws_cloudwatch_event_rule.hawkeye_scheduler.name
  arn       = local.hawkeye_lambda_arn
  target_id = "hawkeye-scheduler-tick"
  input     = jsonencode({ action = "hawkeye_run_scheduler" })

  retry_policy {
    maximum_retry_attempts       = 0
    maximum_event_age_in_seconds = 60
  }

  depends_on = [aws_lambda_permission.hawkeye_scheduler]
}

output "native_campaign_delivery_policy_id" {
  description = "Inline IAM role policy identifier (role:policy_name) for launchlayer-hawkeye."
  value       = aws_iam_role_policy.native_campaign_delivery.id
}

output "native_campaign_delivery_policy_arn" {
  description = "Parent IAM role ARN and inline policy reference for launchlayer-hawkeye (AWS inline policies do not have standalone ARNs)."
  value       = "${local.hawkeye_role_arn} (inline policy: ${aws_iam_role_policy.native_campaign_delivery.name})"
}

output "scheduler_rule_arn" {
  description = "ARN of the decoupled 24x7 half-hour EventBridge rule targeting launchlayer-hawkeye."
  value       = aws_cloudwatch_event_rule.hawkeye_scheduler.arn
}

output "scheduler_expression" {
  description = "EventBridge schedule expression covering 24x7 half-hour IST slots and recovery checks."
  value       = aws_cloudwatch_event_rule.hawkeye_scheduler.schedule_expression
}

output "estimated_monthly_cost" {
  description = "Estimated incremental monthly AWS cost for this proposal."
  value       = "INR 0 incremental (all-inclusive cap <= INR 300/month / ~USD 2.50/month; EventBridge scheduled rules are free, existing DynamoDB on-demand/S3/SSM Standard reused, ARM64 Lambda within free tier)"
}

output "activation_gate_status" {
  description = "Current opt-in activation gate status and safety invariants."
  value = {
    autonomy_enabled     = var.autonomy_enabled
    auto_publish_enabled = var.auto_publish_enabled
    scheduler_state      = aws_cloudwatch_event_rule.hawkeye_scheduler.state
    native_send_enabled  = false
    publora_enabled      = false
  }
}

output "recommended_lambda_runtime_reconciliation" {
  description = "Target launchlayer-hawkeye Lambda sizing and env vars to reconcile separately in nick-fury/hawkeye.tf after owner approval."
  value = {
    function_name   = local.function_name
    memory_size_mb  = var.hawkeye_memory_mb
    timeout_seconds = var.hawkeye_timeout_seconds
    architectures   = ["arm64"]
    environment = {
      WORKFLOW_TABLE       = local.workflow_table_name
      AUTONOMY_ENABLED     = tostring(var.autonomy_enabled)
      AUTO_PUBLISH_ENABLED = tostring(var.auto_publish_enabled)
      NATIVE_SEND_ENABLED  = "false"
    }
  }
}
