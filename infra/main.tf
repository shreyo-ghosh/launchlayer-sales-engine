data "aws_caller_identity" "current" {}

locals {
  name      = "launchlayer-sales-dev"
  functions = toset(["orchestrator", "worker"])
  schedules = {
    micro = "cron(0 4 ? * MON-FRI *)"
    lite  = "cron(0 5 ? * MON *)"
  }
}

variable "account_id" {
  type = string
  validation {
    condition     = can(regex("^[0-9]{12}$", var.account_id))
    error_message = "Provide the 12-digit AWS account ID."
  }
}

variable "monthly_alert_usd" {
  type        = number
  description = "Account-wide AWS Budgets alert threshold in USD. Set after reviewing the INR target, taxes and exchange rate."
  validation {
    condition     = var.monthly_alert_usd >= 0.01 && var.monthly_alert_usd <= 3
    error_message = "Set a conservative USD alert threshold between 0.01 and 3."
  }
}

variable "enable_artifact_bucket" {
  type    = bool
  default = false
}

variable "engine_stopped" {
  description = "Stop both handlers before they make service calls."
  type        = bool
  default     = false
}

resource "aws_sqs_queue" "dead_letter" {
  name                      = "${local.name}-dlq"
  message_retention_seconds = 1209600
  sqs_managed_sse_enabled   = true
}

resource "aws_sqs_queue" "jobs" {
  name                       = "${local.name}-jobs"
  visibility_timeout_seconds = 180
  message_retention_seconds  = 345600
  sqs_managed_sse_enabled    = true
  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.dead_letter.arn
    maxReceiveCount     = 5
  })
}

resource "aws_sqs_queue_redrive_allow_policy" "dead_letter" {
  queue_url = aws_sqs_queue.dead_letter.id
  redrive_allow_policy = jsonencode({
    redrivePermission = "byQueue"
    sourceQueueArns   = [aws_sqs_queue.jobs.arn]
  })
}

resource "aws_dynamodb_table" "ledger" {
  name         = "${local.name}-ledger"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "pk"

  attribute {
    name = "pk"
    type = "S"
  }
}

data "archive_file" "lambda" {
  type        = "zip"
  source_file = "${path.module}/../src/engine.py"
  output_path = "${path.module}/lambda.zip"
}

resource "aws_cloudwatch_log_group" "lambda" {
  for_each          = local.functions
  name              = "/aws/lambda/${local.name}-${each.key}"
  retention_in_days = 7
}

resource "aws_lambda_function" "engine" {
  for_each         = local.functions
  function_name    = "${local.name}-${each.key}"
  handler          = "engine.${each.key}"
  role             = aws_iam_role.lambda[each.key].arn
  runtime          = "python3.12"
  architectures    = ["arm64"]
  memory_size      = 128
  timeout          = 25
  filename         = data.archive_file.lambda.output_path
  source_code_hash = data.archive_file.lambda.output_base64sha256

  environment {
    variables = merge({ ENGINE_STOPPED = tostring(var.engine_stopped) }, each.key == "orchestrator" ? tomap({
      QUEUE_URL = aws_sqs_queue.jobs.url
      }) : tomap({
      TABLE_NAME          = aws_dynamodb_table.ledger.name
      MONTHLY_LIMIT_PAISE = "30000"
    }))
  }

  depends_on = [aws_iam_role_policy.lambda, aws_cloudwatch_log_group.lambda]
}

resource "aws_lambda_event_source_mapping" "jobs" {
  event_source_arn        = aws_sqs_queue.jobs.arn
  function_name           = aws_lambda_function.engine["worker"].arn
  enabled                 = false
  batch_size              = 1
  function_response_types = ["ReportBatchItemFailures"]

  scaling_config {
    maximum_concurrency = 2
  }
}

resource "aws_cloudwatch_event_rule" "dry_run" {
  for_each            = local.schedules
  name                = "${local.name}-${each.key}"
  schedule_expression = each.value
  state               = "DISABLED"
}

resource "aws_cloudwatch_event_target" "orchestrator" {
  for_each = local.schedules
  rule     = aws_cloudwatch_event_rule.dry_run[each.key].name
  arn      = aws_lambda_function.engine["orchestrator"].arn

  input_transformer {
    input_paths = {
      id   = "$.id"
      time = "$.time"
    }
    input_template = "{\"id\": <id>, \"time\": <time>, \"model\": \"${each.key}\", \"dry_run\": true}"
  }

  retry_policy {
    maximum_event_age_in_seconds = 300
    maximum_retry_attempts       = 1
  }

  depends_on = [aws_lambda_permission.eventbridge]
}

resource "aws_lambda_permission" "eventbridge" {
  for_each       = local.schedules
  statement_id   = "AllowEventBridge-${each.key}"
  action         = "lambda:InvokeFunction"
  function_name  = aws_lambda_function.engine["orchestrator"].function_name
  principal      = "events.amazonaws.com"
  source_arn     = aws_cloudwatch_event_rule.dry_run[each.key].arn
  source_account = var.account_id
}

resource "aws_budgets_budget" "account" {
  name         = "${local.name}-monthly"
  budget_type  = "COST"
  limit_amount = tostring(var.monthly_alert_usd)
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  cost_types {
    include_tax = true
  }

  dynamic "notification" {
    for_each = { "50" = "ACTUAL", "80" = "ACTUAL", "100" = "FORECASTED", "100-actual" = "ACTUAL" }
    content {
      comparison_operator        = "GREATER_THAN"
      threshold                  = tonumber(split("-", notification.key)[0])
      threshold_type             = "PERCENTAGE"
      notification_type          = notification.value
      subscriber_email_addresses = ["launchlayer.techh@gmail.com"]
    }
  }

  lifecycle {
    precondition {
      condition     = data.aws_caller_identity.current.arn != "arn:aws:iam::${var.account_id}:root"
      error_message = "Use a dedicated non-root identity for AWS plans."
    }
  }
}

resource "aws_s3_bucket" "artifacts" {
  count  = var.enable_artifact_bucket ? 1 : 0
  bucket = "${local.name}-${var.account_id}-ap-south-1"
}

resource "aws_s3_bucket_public_access_block" "artifacts" {
  count                   = length(aws_s3_bucket.artifacts)
  bucket                  = aws_s3_bucket.artifacts[count.index].id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "artifacts" {
  count  = length(aws_s3_bucket.artifacts)
  bucket = aws_s3_bucket.artifacts[count.index].id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}
