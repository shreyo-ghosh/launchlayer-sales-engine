resource "aws_cloudwatch_log_group" "iron_man" {
  name              = "/aws/lambda/launchlayer-iron-man"
  retention_in_days = 7
}

resource "aws_iam_role" "iron_man" {
  name = "launchlayer-iron-man"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "lambda.amazonaws.com" } }]
  })
}

resource "aws_iam_role_policy" "iron_man" {
  name = "technical-review-only"
  role = aws_iam_role.iron_man.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = "dynamodb:GetItem", Resource = local.workflow, Condition = { "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = ["nickfury#plan#*"] }, Null = { "dynamodb:LeadingKeys" = "false" } } },
      { Effect = "Allow", Action = "dynamodb:PutItem", Resource = local.workflow, Condition = { "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = ["nickfury#result#*#quality"] }, Null = { "dynamodb:LeadingKeys" = "false" } } },
      { Effect = "Allow", Action = "bedrock:InvokeModel", Resource = "arn:aws:bedrock:ap-south-1:${var.account_id}:inference-profile/apac.amazon.nova-micro-v1:0" },
      { Effect = "Allow", Action = "bedrock:InvokeModel", Resource = sort(tolist(var.strategy_bedrock_destinations)), Condition = { ArnEquals = { "bedrock:InferenceProfileArn" = "arn:aws:bedrock:ap-south-1:${var.account_id}:inference-profile/apac.amazon.nova-micro-v1:0" } } },
      { Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"], Resource = "${aws_cloudwatch_log_group.iron_man.arn}:*" }
    ]
  })
}

data "archive_file" "iron_man" {
  type        = "zip"
  source_file = "${path.module}/iron_man.py"
  output_path = "${path.module}/iron_man.zip"
}

resource "aws_lambda_function" "iron_man" {
  function_name    = "launchlayer-iron-man"
  role             = aws_iam_role.iron_man.arn
  runtime          = "python3.12"
  architectures    = ["arm64"]
  handler          = "iron_man.handler"
  memory_size      = 128
  timeout          = 75
  filename         = data.archive_file.iron_man.output_path
  source_code_hash = data.archive_file.iron_man.output_base64sha256
  environment {
    variables = {
      WORKFLOW_TABLE = local.table
    }
  }
  depends_on = [aws_iam_role_policy.iron_man]
}

resource "aws_lambda_function_event_invoke_config" "iron_man" {
  function_name                = aws_lambda_function.iron_man.function_name
  maximum_retry_attempts       = 0
  maximum_event_age_in_seconds = 60
}

resource "aws_iam_role_policy" "dispatch_quality" {
  name = "dispatch-iron-man-only"
  role = aws_iam_role.manager.id
  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "lambda:InvokeFunction", Resource = aws_lambda_function.iron_man.arn }]
  })
}
