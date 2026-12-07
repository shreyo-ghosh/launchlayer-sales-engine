variable "spiderman_gemini_confirmed" {
  type    = bool
  default = false
}

locals {
  spiderman_gemini_policy = jsonencode([
    { Effect = "Allow", Action = "ssm:GetParameter", Resource = "arn:aws:ssm:ap-south-1:${var.account_id}:parameter/launchlayer/gemini/api-key" }
  ])
  spiderman_nova_policy = jsonencode([
    { Effect = "Allow", Action = "bedrock:InvokeModel", Resource = "arn:aws:bedrock:ap-south-1:${var.account_id}:inference-profile/${local.model}" },
    { Effect = "Allow", Action = "bedrock:InvokeModel", Resource = sort(tolist(var.bedrock_destinations)), Condition = { ArnEquals = { "bedrock:InferenceProfileArn" = "arn:aws:bedrock:ap-south-1:${var.account_id}:inference-profile/${local.model}" } } }
  ])
}

resource "aws_cloudwatch_log_group" "spiderman" {
  name              = "/aws/lambda/${local.name}-spiderman"
  retention_in_days = 7
}

resource "aws_iam_role" "spiderman" {
  name = "${local.name}-spiderman"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "lambda.amazonaws.com" } }]
  })
}

resource "aws_iam_role_policy" "spiderman" {
  name = "editorial-drafts-only"
  role = aws_iam_role.spiderman.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat([
      { Effect = "Allow", Action = ["dynamodb:PutItem"], Resource = aws_dynamodb_table.chat.arn, Condition = { "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = ["spiderman#*"] }, Null = { "dynamodb:LeadingKeys" = "false" } } },
      { Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"], Resource = "${aws_cloudwatch_log_group.spiderman.arn}:*" }
    ], jsondecode(var.spiderman_gemini_confirmed ? local.spiderman_gemini_policy : local.spiderman_nova_policy))
  })
}

data "archive_file" "spiderman" {
  type        = "zip"
  source_file = "${path.module}/spiderman.py"
  output_path = "${path.module}/spiderman.zip"
}

resource "aws_lambda_function" "spiderman" {
  function_name    = "${local.name}-spiderman"
  role             = aws_iam_role.spiderman.arn
  runtime          = "python3.12"
  architectures    = ["arm64"]
  handler          = "spiderman.handler"
  memory_size      = 128
  timeout          = 60
  filename         = data.archive_file.spiderman.output_path
  source_code_hash = data.archive_file.spiderman.output_base64sha256
  environment {
    variables = {
      CHAT_TABLE                 = aws_dynamodb_table.chat.name
      MODEL_ID                   = local.model
      GEMINI_FREE_TIER_CONFIRMED = tostring(var.spiderman_gemini_confirmed)
    }
  }
  depends_on = [aws_iam_role_policy.spiderman]
}

resource "aws_lambda_function_event_invoke_config" "spiderman" {
  function_name                = aws_lambda_function.spiderman.function_name
  maximum_retry_attempts       = 0
  maximum_event_age_in_seconds = 60
}

resource "aws_cloudwatch_event_rule" "spiderman" {
  name                = "${local.name}-spiderman"
  schedule_expression = "cron(0 3 * * ? *)"
  description         = "Daily private draft generation at 08:30 IST"
}

resource "aws_lambda_permission" "spiderman" {
  statement_id  = "AllowDailyEditorial"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.spiderman.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.spiderman.arn
}

resource "aws_cloudwatch_event_target" "spiderman" {
  rule      = aws_cloudwatch_event_rule.spiderman.name
  arn       = aws_lambda_function.spiderman.arn
  target_id = "daily-editorial"
  input     = jsonencode({ action = "spiderman_daily" })
  retry_policy {
    maximum_event_age_in_seconds = 60
    maximum_retry_attempts       = 0
  }
  depends_on = [aws_lambda_permission.spiderman, aws_lambda_function_event_invoke_config.spiderman]
}
