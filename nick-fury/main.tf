terraform {
  required_version = "~> 1.13.0"
  backend "s3" {}
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
    archive = {
      source  = "hashicorp/archive"
      version = "~> 2.7"
    }
  }
}

variable "account_id" {
  type = string
}
variable "api_id" {
  type = string
}
variable "authorizer_id" {
  type = string
}
variable "issuer" {
  type = string
}
variable "client_id" {
  type = string
}

provider "aws" {
  region              = "ap-south-1"
  allowed_account_ids = [var.account_id]
}

locals {
  name     = "launchlayer-nick-fury"
  table    = "launchlayer-friday-next"
  legacy   = "launchlayer-sales-dev-ledger"
  workflow = "arn:aws:dynamodb:ap-south-1:${var.account_id}:table/${local.table}"
  ledger   = "arn:aws:dynamodb:ap-south-1:${var.account_id}:table/${local.legacy}"
  schedules = {
    half-hour = "cron(0,30 1-14 * * ? *)"
    research  = "cron(45 1 * * ? *)"
  }
}

resource "aws_cloudwatch_log_group" "manager" {
  name              = "/aws/lambda/${local.name}"
  retention_in_days = 7
}
resource "aws_iam_role" "manager" {
  name = local.name
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "lambda.amazonaws.com" } }]
  })
}
resource "aws_iam_role_policy" "manager" {
  name = "assignment-ledger"
  role = aws_iam_role.manager.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = "dynamodb:GetItem", Resource = local.workflow, Condition = { "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = ["nickfury#plan#*", "nickfury#result#*", "nickfury#delivery#*", "nickfury#buyers#*"] }, Null = { "dynamodb:LeadingKeys" = "false" } } },
      { Effect = "Allow", Action = "dynamodb:PutItem", Resource = local.workflow, Condition = { "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = ["nickfury#plan#*"] }, Null = { "dynamodb:LeadingKeys" = "false" } } },
      { Effect = "Allow", Action = "dynamodb:GetItem", Resource = local.ledger, Condition = { "ForAllValues:StringEquals" = { "dynamodb:LeadingKeys" = ["friday#manager"] }, Null = { "dynamodb:LeadingKeys" = "false" } } },
      { Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"], Resource = "${aws_cloudwatch_log_group.manager.arn}:*" }
    ]
  })
}
data "archive_file" "manager" {
  type        = "zip"
  source_file = "${path.module}/manager.py"
  output_path = "${path.module}/manager.zip"
}
resource "aws_lambda_function" "manager" {
  function_name    = local.name
  role             = aws_iam_role.manager.arn
  runtime          = "python3.12"
  architectures    = ["arm64"]
  handler          = "manager.handler"
  memory_size      = 128
  timeout          = 15
  filename         = data.archive_file.manager.output_path
  source_code_hash = data.archive_file.manager.output_base64sha256
  environment {
    variables = {
      WORKFLOW_TABLE           = local.table
      LEGACY_TABLE             = local.legacy
      CLIENT_ID                = var.client_id
      ISSUER                   = var.issuer
      BLACK_WIDOW_FUNCTION     = aws_lambda_function.black_widow.function_name
      DOCTOR_STRANGE_FUNCTION  = aws_lambda_function.doctor_strange.function_name
      SPIDERMAN_FUNCTION       = aws_lambda_function.spiderman.function_name
      IRON_MAN_FUNCTION        = aws_lambda_function.iron_man.function_name
      HAWKEYE_FUNCTION         = aws_lambda_function.hawkeye.function_name
      HAWKEYE_INTAKE_FUNCTION  = aws_lambda_function.hawkeye_intake.function_name
      CAPTAIN_AMERICA_FUNCTION = aws_lambda_function.captain_america.function_name
      VISION_FUNCTION          = aws_lambda_function.vision.function_name
    }
  }
  depends_on = [aws_iam_role_policy.manager, aws_iam_role_policy.dispatch_research, aws_lambda_function_event_invoke_config.black_widow, aws_iam_role_policy.dispatch_strategy, aws_lambda_function_event_invoke_config.doctor_strange, aws_iam_role_policy.dispatch_content, aws_lambda_function_event_invoke_config.spiderman, aws_iam_role_policy.dispatch_quality, aws_lambda_function_event_invoke_config.iron_man, aws_iam_role_policy.dispatch_delivery, aws_lambda_function_event_invoke_config.hawkeye, aws_iam_role_policy.dispatch_engagement, aws_lambda_function_event_invoke_config.captain_america, aws_iam_role_policy.dispatch_attribution, aws_lambda_function_event_invoke_config.vision]
}
resource "aws_lambda_function_event_invoke_config" "manager" {
  function_name                = aws_lambda_function.manager.function_name
  maximum_retry_attempts       = 0
  maximum_event_age_in_seconds = 60
}
resource "aws_cloudwatch_event_rule" "manager" {
  for_each            = local.schedules
  name                = "${local.name}-${each.key}"
  schedule_expression = each.value
}
resource "aws_lambda_permission" "schedule" {
  for_each      = local.schedules
  statement_id  = "AllowSchedule-${each.key}"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.manager.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.manager[each.key].arn
}
resource "aws_cloudwatch_event_target" "manager" {
  for_each  = local.schedules
  rule      = aws_cloudwatch_event_rule.manager[each.key].name
  arn       = aws_lambda_function.manager.arn
  target_id = "nick-fury-tick"
  input     = jsonencode({ action = "nick_fury_tick" })
  retry_policy {
    maximum_event_age_in_seconds = 60
    maximum_retry_attempts       = 0
  }
  depends_on = [aws_lambda_permission.schedule, aws_lambda_function_event_invoke_config.manager]
}
resource "aws_apigatewayv2_integration" "status" {
  api_id                 = var.api_id
  integration_type       = "AWS_PROXY"
  integration_uri        = aws_lambda_function.manager.invoke_arn
  payload_format_version = "2.0"
  timeout_milliseconds   = 15000
}
resource "aws_apigatewayv2_route" "status" {
  api_id             = var.api_id
  route_key          = "POST /nick-fury"
  target             = "integrations/${aws_apigatewayv2_integration.status.id}"
  authorization_type = "JWT"
  authorizer_id      = var.authorizer_id
}
resource "aws_lambda_permission" "status" {
  statement_id  = "AllowAuthenticatedStatus"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.manager.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "arn:aws:execute-api:ap-south-1:${var.account_id}:${var.api_id}/*/POST/nick-fury"
}
