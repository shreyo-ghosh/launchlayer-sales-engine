resource "aws_cloudwatch_log_group" "captain_america" {
  name              = "/aws/lambda/launchlayer-captain-america"
  retention_in_days = 7
}

resource "aws_iam_role" "captain_america" {
  name = "launchlayer-captain-america"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "lambda.amazonaws.com" } }]
  })
}

resource "aws_iam_role_policy" "captain_america" {
  name = "community-read-only"
  role = aws_iam_role.captain_america.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = "dynamodb:GetItem", Resource = local.workflow, Condition = { "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = ["nickfury#plan#*"] }, Null = { "dynamodb:LeadingKeys" = "false" } } },
      { Effect = "Allow", Action = "dynamodb:PutItem", Resource = local.workflow, Condition = { "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = ["nickfury#result#*#engagement"] }, Null = { "dynamodb:LeadingKeys" = "false" } } },
      { Effect = "Allow", Action = "ssm:GetParameter", Resource = ["arn:aws:ssm:ap-south-1:${var.account_id}:parameter/launchlayer/youtube/oauth", "arn:aws:ssm:ap-south-1:${var.account_id}:parameter/launchlayer/instagram/access-token"] },
      { Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"], Resource = "${aws_cloudwatch_log_group.captain_america.arn}:*" }
    ]
  })
}

data "archive_file" "captain_america" {
  type        = "zip"
  source_file = "${path.module}/captain_america.py"
  output_path = "${path.module}/captain_america.zip"
}

resource "aws_lambda_function" "captain_america" {
  function_name    = "launchlayer-captain-america"
  role             = aws_iam_role.captain_america.arn
  runtime          = "python3.12"
  architectures    = ["arm64"]
  handler          = "captain_america.handler"
  memory_size      = 128
  timeout          = 90
  filename         = data.archive_file.captain_america.output_path
  source_code_hash = data.archive_file.captain_america.output_base64sha256
  environment {
    variables = {
      WORKFLOW_TABLE = local.table
    }
  }
  depends_on = [aws_iam_role_policy.captain_america]
}

resource "aws_lambda_function_event_invoke_config" "captain_america" {
  function_name                = aws_lambda_function.captain_america.function_name
  maximum_retry_attempts       = 0
  maximum_event_age_in_seconds = 60
}

resource "aws_iam_role_policy" "dispatch_engagement" {
  name = "dispatch-captain-america-only"
  role = aws_iam_role.manager.id
  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "lambda:InvokeFunction", Resource = aws_lambda_function.captain_america.arn }]
  })
}
