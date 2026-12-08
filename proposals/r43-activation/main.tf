terraform {
  required_version = "~> 1.13.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }
}

variable "owner_principal" {
  type      = string
  sensitive = true
  validation {
    condition     = can(regex("^user#[A-Za-z0-9_-]{1,128}$", var.owner_principal))
    error_message = "Use the exact authenticated FRIDAY owner principal."
  }
}

variable "package_path" {
  type = string
}

provider "aws" {
  region              = "ap-south-1"
  allowed_account_ids = ["197517025619"]
}

locals {
  account  = "197517025619"
  name     = "launchlayer-daredevil"
  workflow = "arn:aws:dynamodb:ap-south-1:${local.account}:table/launchlayer-friday-next"
  ledger   = "arn:aws:dynamodb:ap-south-1:${local.account}:table/launchlayer-sales-dev-ledger"
  owner    = var.owner_principal

  review_keys = [
    "${local.owner}#crm-v1",
    "${local.owner}#sales-review-v1",
    "${local.owner}#sales-suppression-v1#*",
    "${local.owner}#native-sales-slot#*"
  ]
}

resource "aws_cloudwatch_log_group" "worker" {
  name              = "/aws/lambda/${local.name}"
  retention_in_days = 7
}

resource "aws_iam_role" "worker" {
  name = local.name

  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "lambda.amazonaws.com" } }]
  })
}

resource "aws_iam_role_policy" "review_only" {
  name = "r43-native-sales-review-only"
  role = aws_iam_role.worker.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = "dynamodb:GetItem", Resource = local.workflow, Condition = { "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = concat(local.review_keys, ["nickfury#buyers#*#v2"]) }, Null = { "dynamodb:LeadingKeys" = "false" } } },
      { Effect = "Allow", Action = "dynamodb:PutItem", Resource = local.workflow, Condition = { "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = local.review_keys }, Null = { "dynamodb:LeadingKeys" = "false" } } },
      { Effect = "Allow", Action = "dynamodb:GetItem", Resource = local.ledger, Condition = { "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = ["sales#consent#v2#*", "sales#suppress#v2#*", "sales#recipient#v2#*"] }, Null = { "dynamodb:LeadingKeys" = "false" } } },
      { Effect = "Allow", Action = "ssm:GetParameter", Resource = "arn:aws:ssm:ap-south-1:${local.account}:parameter/launchlayer/gmail/oauth" },
      { Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"], Resource = "${aws_cloudwatch_log_group.worker.arn}:*" }
    ]
  })
}

resource "aws_lambda_function" "worker" {
  function_name                  = local.name
  role                           = aws_iam_role.worker.arn
  runtime                        = "python3.12"
  architectures                  = ["arm64"]
  handler                        = "native_sales_tick.handler"
  memory_size                    = 128
  timeout                        = 300
  reserved_concurrent_executions = 1
  filename                       = var.package_path
  source_code_hash               = filebase64sha256(var.package_path)
  environment {
    variables = {
      NATIVE_CRM_OWNER    = local.owner
      NATIVE_SEND_ENABLED = "false"
    }
  }
  depends_on = [aws_iam_role_policy.review_only]
}

resource "aws_lambda_function_event_invoke_config" "worker" {
  function_name                = aws_lambda_function.worker.function_name
  maximum_retry_attempts       = 0
  maximum_event_age_in_seconds = 60
}

resource "aws_iam_role_policy" "manager_dispatch" {
  name = "r43-dispatch-daredevil-only"
  role = "launchlayer-nick-fury"

  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "lambda:InvokeFunction", Resource = aws_lambda_function.worker.arn }]
  })
}

resource "aws_iam_role_policy" "vision_native" {
  name = "r43-native-crm-read-only"
  role = "launchlayer-vision"

  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "dynamodb:GetItem", Resource = local.workflow, Condition = { "ForAllValues:StringEquals" = { "dynamodb:LeadingKeys" = ["${local.owner}#crm-v1"] }, Null = { "dynamodb:LeadingKeys" = "false" } } }]
  })
}
