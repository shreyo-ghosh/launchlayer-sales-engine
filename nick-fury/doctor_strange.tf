variable "strategy_bedrock_destinations" {
  type = set(string)
  validation {
    condition     = length(var.strategy_bedrock_destinations) > 0 && alltrue([for arn in var.strategy_bedrock_destinations : can(regex("^arn:aws:bedrock:[a-z0-9-]+::foundation-model/amazon\\.nova-micro-v1:0$", arn))])
    error_message = "Use only verified Nova Micro profile destinations."
  }
}

resource "aws_cloudwatch_log_group" "doctor_strange" {
  name              = "/aws/lambda/launchlayer-doctor-strange"
  retention_in_days = 7
}

resource "aws_iam_role" "doctor_strange" {
  name = "launchlayer-doctor-strange"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "lambda.amazonaws.com" } }]
  })
}

resource "aws_iam_role_policy" "doctor_strange" {
  name = "campaign-strategy-only"
  role = aws_iam_role.doctor_strange.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = "dynamodb:GetItem", Resource = local.workflow, Condition = { "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = ["nickfury#plan#*"] }, Null = { "dynamodb:LeadingKeys" = "false" } } },
      { Effect = "Allow", Action = "dynamodb:PutItem", Resource = local.workflow, Condition = { "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = ["nickfury#result#*#strategy"] }, Null = { "dynamodb:LeadingKeys" = "false" } } },
      { Effect = "Allow", Action = "bedrock:InvokeModel", Resource = "arn:aws:bedrock:ap-south-1:${var.account_id}:inference-profile/apac.amazon.nova-micro-v1:0" },
      { Effect = "Allow", Action = "bedrock:InvokeModel", Resource = sort(tolist(var.strategy_bedrock_destinations)), Condition = { ArnEquals = { "bedrock:InferenceProfileArn" = "arn:aws:bedrock:ap-south-1:${var.account_id}:inference-profile/apac.amazon.nova-micro-v1:0" } } },
      { Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"], Resource = "${aws_cloudwatch_log_group.doctor_strange.arn}:*" }
    ]
  })
}

data "archive_file" "doctor_strange" {
  type        = "zip"
  source_file = "${path.module}/doctor_strange.py"
  output_path = "${path.module}/doctor_strange.zip"
}

resource "aws_lambda_function" "doctor_strange" {
  function_name    = "launchlayer-doctor-strange"
  role             = aws_iam_role.doctor_strange.arn
  runtime          = "python3.12"
  architectures    = ["arm64"]
  handler          = "doctor_strange.handler"
  memory_size      = 128
  timeout          = 50
  filename         = data.archive_file.doctor_strange.output_path
  source_code_hash = data.archive_file.doctor_strange.output_base64sha256
  environment {
    variables = {
      WORKFLOW_TABLE = local.table
    }
  }
  depends_on = [aws_iam_role_policy.doctor_strange]
}

resource "aws_lambda_function_event_invoke_config" "doctor_strange" {
  function_name                = aws_lambda_function.doctor_strange.function_name
  maximum_retry_attempts       = 0
  maximum_event_age_in_seconds = 60
}

resource "aws_iam_role_policy" "dispatch_strategy" {
  name = "dispatch-doctor-strange-only"
  role = aws_iam_role.manager.id
  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "lambda:InvokeFunction", Resource = aws_lambda_function.doctor_strange.arn }]
  })
}
