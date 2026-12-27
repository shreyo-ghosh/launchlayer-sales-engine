resource "aws_cloudwatch_log_group" "hawkeye" {
  name              = "/aws/lambda/launchlayer-hawkeye"
  retention_in_days = 7
}

resource "aws_iam_role" "hawkeye" {
  name = "launchlayer-hawkeye"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "lambda.amazonaws.com" } }]
  })
}

resource "aws_iam_role_policy" "hawkeye" {
  name = "company-page-delivery"
  role = aws_iam_role.hawkeye.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = "dynamodb:PutItem", Resource = local.workflow, Condition = { "ForAllValues:StringEquals" = { "dynamodb:LeadingKeys" = local.part2_claims }, Null = { "dynamodb:LeadingKeys" = "false" } } },
      { Effect = "Allow", Action = "dynamodb:GetItem", Resource = local.workflow, Condition = { "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = ["nickfury#delivery#native-reviewed-intake-v1", "nickfury#delivery#native-campaign-v1", "nickfury#delivery#budget-v1", "nickfury#delivery#approved-assets-v1", "nickfury#delivery#used-assets-v1", "nickfury#delivery#*#linkedin"] }, Null = { "dynamodb:LeadingKeys" = "false" } } },
      { Effect = "Allow", Action = "dynamodb:PutItem", Resource = local.workflow, Condition = { "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = ["nickfury#delivery#budget-v1", "nickfury#delivery#native-campaign-v1", "nickfury#delivery#used-assets-v1", "nickfury#delivery#*#r14-native-observation"] }, Null = { "dynamodb:LeadingKeys" = "false" } } },
      { Effect = "Allow", Action = "ssm:GetParameter", Resource = "arn:aws:ssm:ap-south-1:${var.account_id}:parameter/launchlayer/instagram/access-token" },
      { Effect = "Allow", Action = "ssm:GetParameter", Resource = "arn:aws:ssm:ap-south-1:${var.account_id}:parameter/launchlayer/youtube/oauth" },
      { Effect = "Allow", Action = "dynamodb:GetItem", Resource = local.workflow, Condition = { "ForAllValues:StringEquals" = { "dynamodb:LeadingKeys" = ["nickfury#autonomy#config-v1"] }, Null = { "dynamodb:LeadingKeys" = "false" } } },
      { Effect = "Allow", Action = ["dynamodb:GetItem", "dynamodb:PutItem"], Resource = local.workflow, Condition = {
        "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = ["nickfury#autonomy#published-fp-v1#*", "nickfury#autonomy#delivery-state-v1#Instagram", "nickfury#autonomy#delivery-state-v1#YouTube", "nickfury#autonomy#social-quota#*#Instagram", "nickfury#autonomy#social-quota#*#YouTube", "nickfury#autonomy#log-v1#*", "nickfury#autonomy#spend-v1#*"] }
        Null                      = { "dynamodb:LeadingKeys" = "false" }
      } },
      { Effect = "Allow", Action = "events:DescribeRule", Resource = "arn:aws:events:ap-south-1:${var.account_id}:rule/launchlayer-friday" },
      { Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"], Resource = "${aws_cloudwatch_log_group.hawkeye.arn}:*" }
    ]
  })
}

data "archive_file" "hawkeye" {
  type        = "zip"
  source_dir  = "${path.module}/dist/hawkeye-bundle"
  output_path = "${path.module}/hawkeye.zip"
}

resource "aws_lambda_function" "hawkeye" {
  function_name    = "launchlayer-hawkeye"
  role             = aws_iam_role.hawkeye.arn
  runtime          = "python3.12"
  architectures    = ["arm64"]
  handler          = "hawkeye.handler"
  memory_size      = 128
  timeout          = 75
  filename         = data.archive_file.hawkeye.output_path
  source_code_hash = data.archive_file.hawkeye.output_base64sha256
  environment {
    variables = {
      WORKFLOW_TABLE       = local.table
      HAWKEYE_MANAGED_ONLY = "true"
      HAWKEYE_MEDIA_SHA256 = local.part2_video
    }
  }
  depends_on = [aws_iam_role_policy.hawkeye]
}

resource "aws_lambda_function_event_invoke_config" "hawkeye" {
  function_name                = aws_lambda_function.hawkeye.function_name
  maximum_retry_attempts       = 0
  maximum_event_age_in_seconds = 60
}

resource "aws_iam_role_policy" "dispatch_delivery" {
  name = "dispatch-hawkeye-only"
  role = aws_iam_role.manager.id
  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "lambda:InvokeFunction", Resource = aws_lambda_function.hawkeye.arn }]
  })
}
