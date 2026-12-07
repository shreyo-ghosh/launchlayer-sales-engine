resource "aws_cloudwatch_log_group" "vision" {
  name              = "/aws/lambda/launchlayer-vision"
  retention_in_days = 7
}

resource "aws_iam_role" "vision" {
  name = "launchlayer-vision"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "lambda.amazonaws.com" } }]
  })
}

resource "aws_iam_role_policy" "vision" {
  name = "commercial-analytics-read-only"
  role = aws_iam_role.vision.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = "dynamodb:GetItem", Resource = local.workflow, Condition = { "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = ["nickfury#plan#*", "nickfury#delivery#*"] }, Null = { "dynamodb:LeadingKeys" = "false" } } },
      { Effect = "Allow", Action = "dynamodb:PutItem", Resource = local.workflow, Condition = { "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = ["nickfury#result#*#attribution"] }, Null = { "dynamodb:LeadingKeys" = "false" } } },
      { Effect = "Allow", Action = "dynamodb:GetItem", Resource = local.ledger, Condition = { "ForAllValues:StringEquals" = { "dynamodb:LeadingKeys" = ["friday#manager"] }, Null = { "dynamodb:LeadingKeys" = "false" } } },
      { Effect = "Allow", Action = "ssm:GetParameter", Resource = ["arn:aws:ssm:ap-south-1:${var.account_id}:parameter/launchlayer/calendly/read-token", "arn:aws:ssm:ap-south-1:${var.account_id}:parameter/launchlayer/hubspot/deals-read"] },
      { Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"], Resource = "${aws_cloudwatch_log_group.vision.arn}:*" }
    ]
  })
}

data "archive_file" "vision" {
  type        = "zip"
  source_file = "${path.module}/vision.py"
  output_path = "${path.module}/vision.zip"
}

resource "aws_lambda_function" "vision" {
  function_name    = "launchlayer-vision"
  role             = aws_iam_role.vision.arn
  runtime          = "python3.12"
  architectures    = ["arm64"]
  handler          = "vision.handler"
  memory_size      = 128
  timeout          = 55
  filename         = data.archive_file.vision.output_path
  source_code_hash = data.archive_file.vision.output_base64sha256
  environment {
    variables = {
      WORKFLOW_TABLE = local.table
      LEGACY_TABLE   = local.legacy
    }
  }
  depends_on = [aws_iam_role_policy.vision]
}

resource "aws_lambda_function_event_invoke_config" "vision" {
  function_name                = aws_lambda_function.vision.function_name
  maximum_retry_attempts       = 0
  maximum_event_age_in_seconds = 60
}

resource "aws_iam_role_policy" "dispatch_attribution" {
  name = "dispatch-vision-only"
  role = aws_iam_role.manager.id
  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "lambda:InvokeFunction", Resource = aws_lambda_function.vision.arn }]
  })
}
