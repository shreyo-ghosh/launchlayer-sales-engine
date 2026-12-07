variable "spiderman_gemini_confirmed" {
  type    = bool
  default = false
}

resource "aws_cloudwatch_log_group" "spiderman" {
  name              = "/aws/lambda/launchlayer-spiderman"
  retention_in_days = 7
}

resource "aws_iam_role" "spiderman" {
  name = "launchlayer-spiderman"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "lambda.amazonaws.com" } }]
  })
}

resource "aws_iam_role_policy" "spiderman" {
  name = "gemini-content-only"
  role = aws_iam_role.spiderman.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = "dynamodb:GetItem", Resource = local.workflow, Condition = { "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = ["nickfury#plan#*"] }, Null = { "dynamodb:LeadingKeys" = "false" } } },
      { Effect = "Allow", Action = "dynamodb:PutItem", Resource = local.workflow, Condition = { "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = ["nickfury#result#*#content"] }, Null = { "dynamodb:LeadingKeys" = "false" } } },
      { Effect = "Allow", Action = "ssm:GetParameter", Resource = "arn:aws:ssm:ap-south-1:${var.account_id}:parameter/launchlayer/gemini/api-key" },
      { Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"], Resource = "${aws_cloudwatch_log_group.spiderman.arn}:*" }
    ]
  })
}

data "archive_file" "spiderman" {
  type        = "zip"
  source_file = "${path.module}/spiderman.py"
  output_path = "${path.module}/spiderman.zip"
}

resource "aws_lambda_function" "spiderman" {
  function_name    = "launchlayer-spiderman"
  role             = aws_iam_role.spiderman.arn
  runtime          = "python3.12"
  architectures    = ["arm64"]
  handler          = "spiderman.handler"
  memory_size      = 128
  timeout          = 85
  filename         = data.archive_file.spiderman.output_path
  source_code_hash = data.archive_file.spiderman.output_base64sha256
  environment {
    variables = {
      WORKFLOW_TABLE             = local.table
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

resource "aws_iam_role_policy" "dispatch_content" {
  name = "dispatch-spiderman-only"
  role = aws_iam_role.manager.id
  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "lambda:InvokeFunction", Resource = aws_lambda_function.spiderman.arn }]
  })
}
