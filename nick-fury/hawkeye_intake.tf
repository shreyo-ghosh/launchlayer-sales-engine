# No provider, credential, budget-write or campaign-write permissions.
resource "aws_iam_role" "hawkeye_intake" {
  name               = "launchlayer-hawkeye-intake"
  assume_role_policy = aws_iam_role.hawkeye.assume_role_policy
}

resource "aws_iam_role_policy" "hawkeye_intake" {
  name = "reviewed-native-intake"
  role = aws_iam_role.hawkeye_intake.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = "dynamodb:GetItem", Resource = local.workflow, Condition = {
        "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = ["nickfury#delivery#budget-v1", "nickfury#delivery#used-assets-v1", "nickfury#delivery#*#linkedin", "nickfury#delivery#native-reviewed-intake-v1", "nickfury#delivery#approved-assets-v1", "nickfury#delivery#native-campaign-v1", "nickfury#autonomy#published-fp-v1#*"] }
        Null                      = { "dynamodb:LeadingKeys" = "false" }
      } },
      { Effect = "Allow", Action = "dynamodb:PutItem", Resource = local.workflow, Condition = {
        "ForAllValues:StringEquals" = { "dynamodb:LeadingKeys" = ["nickfury#delivery#native-reviewed-intake-v1", "nickfury#delivery#approved-assets-v1", "nickfury#delivery#used-assets-v1"] }
        Null                        = { "dynamodb:LeadingKeys" = "false" }
      } },
      { Effect = "Allow", Action = "s3:GetObjectVersion", Resource = "arn:aws:s3:::launchlayer-sales-dev-${var.account_id}-ap-south-1/hawkeye-campaign/*" }
    ]
  })
}

resource "aws_lambda_function" "hawkeye_intake" {
  function_name    = "launchlayer-hawkeye-intake"
  role             = aws_iam_role.hawkeye_intake.arn
  runtime          = "python3.12"
  architectures    = ["arm64"]
  handler          = "hawkeye.intake_handler"
  memory_size      = 128
  timeout          = 25
  filename         = data.archive_file.hawkeye.output_path
  source_code_hash = data.archive_file.hawkeye.output_base64sha256
  environment {
    variables = { WORKFLOW_TABLE = local.table }
  }
}

resource "aws_lambda_function_event_invoke_config" "hawkeye_intake" {
  function_name                = aws_lambda_function.hawkeye_intake.function_name
  maximum_retry_attempts       = 0
  maximum_event_age_in_seconds = 60
}

resource "aws_iam_role_policy" "dispatch_intake" {
  name = "dispatch-hawkeye-intake"
  role = aws_iam_role.manager.id
  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "lambda:InvokeFunction", Resource = aws_lambda_function.hawkeye_intake.arn }]
  })
}
