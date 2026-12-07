resource "aws_cloudwatch_log_group" "black_widow" {
  name              = "/aws/lambda/launchlayer-black-widow"
  retention_in_days = 7
}

resource "aws_iam_role" "black_widow" {
  name = "launchlayer-black-widow"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "lambda.amazonaws.com" } }]
  })
}

resource "aws_iam_role_policy" "black_widow" {
  name = "public-research-only"
  role = aws_iam_role.black_widow.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = "dynamodb:GetItem", Resource = local.workflow, Condition = { "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = ["nickfury#plan#*"] }, Null = { "dynamodb:LeadingKeys" = "false" } } },
      { Effect = "Allow", Action = "dynamodb:PutItem", Resource = local.workflow, Condition = { "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = ["nickfury#result#*#research", "nickfury#buyers#*"] }, Null = { "dynamodb:LeadingKeys" = "false" } } },
      { Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"], Resource = "${aws_cloudwatch_log_group.black_widow.arn}:*" }
    ]
  })
}

data "archive_file" "black_widow" {
  type        = "zip"
  source_file = "${path.module}/black_widow.py"
  output_path = "${path.module}/black_widow.zip"
}

resource "aws_lambda_function" "black_widow" {
  function_name    = "launchlayer-black-widow"
  role             = aws_iam_role.black_widow.arn
  runtime          = "python3.12"
  architectures    = ["arm64"]
  handler          = "black_widow.handler"
  memory_size      = 128
  timeout          = 50
  filename         = data.archive_file.black_widow.output_path
  source_code_hash = data.archive_file.black_widow.output_base64sha256
  environment {
    variables = {
      WORKFLOW_TABLE = local.table
    }
  }
  depends_on = [aws_iam_role_policy.black_widow]
}

resource "aws_lambda_function_event_invoke_config" "black_widow" {
  function_name                = aws_lambda_function.black_widow.function_name
  maximum_retry_attempts       = 0
  maximum_event_age_in_seconds = 60
}

resource "aws_iam_role_policy" "dispatch_research" {
  name = "dispatch-black-widow-only"
  role = aws_iam_role.manager.id
  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "lambda:InvokeFunction", Resource = aws_lambda_function.black_widow.arn }]
  })
}
