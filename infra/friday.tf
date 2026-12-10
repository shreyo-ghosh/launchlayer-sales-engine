variable "friday_hash" {
  type    = string
  default = ""
  validation {
    condition     = var.friday_hash == "" || can(regex("^[a-f0-9]{64}$", var.friday_hash))
    error_message = "Use the SHA256 digest only."
  }
}
locals {
  friday       = var.friday_hash == "" ? {} : { manager = "launchlayer-friday" }
  friday_micro = "arn:aws:bedrock:ap-south-1:${var.account_id}:inference-profile/apac.amazon.nova-micro-v1:0"
}
data "archive_file" "friday" {
  for_each    = local.friday
  type        = "zip"
  output_path = "${path.module}/friday.zip"
  source {
    content  = file("${path.module}/../src/gemini_week.py")
    filename = "gemini_week.py"
  }
  source {
    content  = file("${path.module}/../src/friday_voice.py")
    filename = "friday_voice.py"
  }
  source {
    content  = file("${path.module}/../src/studio.py")
    filename = "studio.py"
  }
  source {
    content  = file("${path.module}/../src/instagram.py")
    filename = "instagram.py"
  }
  source {
    content  = file("${path.module}/../src/youtube.py")
    filename = "youtube.py"
  }
  source {
    content  = file("${path.module}/../src/friday_cloud.py")
    filename = "friday_cloud.py"
  }
  source {
    content  = file("${path.module}/../launchlayer-operations/team.md")
    filename = "team.md"
  }
}
resource "aws_iam_role" "friday" {
  for_each           = local.friday
  name               = each.value
  assume_role_policy = jsonencode({ Version = "2012-10-17", Statement = [{ Effect = "Allow", Principal = { Service = "lambda.amazonaws.com" }, Action = "sts:AssumeRole" }] })
}
resource "aws_cloudwatch_log_group" "friday" {
  for_each          = local.friday
  name              = "/aws/lambda/${each.value}"
  retention_in_days = 7
}
resource "aws_iam_role_policy" "friday" {
  for_each = local.friday
  role     = aws_iam_role.friday[each.key].id
  name     = "manager"
  policy = jsonencode({ Version = "2012-10-17", Statement = concat([
    { Effect    = "Allow", Action = "ssm:GetParameter", Resource = "arn:aws:ssm:ap-south-1:${var.account_id}:parameter/launchlayer/gemini/api-key",
      Condition = { DateLessThan = { "aws:CurrentTime" = "2026-12-13T18:30:00Z" } }
    },
    { Effect = "Allow", Action = "bedrock:InvokeModel", Resource = local.friday_micro },
    { Effect    = "Allow", Action = "bedrock:InvokeModel",
      Resource  = [for region in ["ap-south-1", "ap-southeast-1", "ap-southeast-2", "ap-northeast-1", "ap-northeast-2", "ap-northeast-3"] : "arn:aws:bedrock:${region}::foundation-model/amazon.nova-micro-v1:0"],
      Condition = { ArnEquals = { "bedrock:InferenceProfileArn" = local.friday_micro } }
    },
    { Effect = "Allow", Action = "budgets:ViewBudget", Resource = "arn:aws:budgets::${var.account_id}:budget/${aws_budgets_budget.account.name}" },
    { Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"], Resource = "arn:aws:logs:ap-south-1:${var.account_id}:log-group:${aws_cloudwatch_log_group.friday[each.key].name}:log-stream:*" },
    { Effect = "Allow", Action = ["dynamodb:GetItem", "dynamodb:PutItem"], Resource = local.ledger_arn, Condition = { "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = ["friday#*"] }, Null = { "dynamodb:LeadingKeys" = "false" } } },
    { Effect = "Allow", Action = "ssm:GetParameter", Resource = ["arn:aws:ssm:ap-south-1:${var.account_id}:parameter/launchlayer/publora/secure-key", "arn:aws:ssm:ap-south-1:${var.account_id}:parameter/launchlayer/calendly/read-token", "arn:aws:ssm:ap-south-1:${var.account_id}:parameter/launchlayer/hubspot/deals-read", "arn:aws:ssm:ap-south-1:${var.account_id}:parameter/launchlayer/youtube/oauth"] }
  ], var.enable_video_studio ? [{ Effect = "Allow", Action = ["s3:GetObject", "s3:PutObject"], Resource = "arn:aws:s3:::${aws_s3_bucket.artifacts[0].bucket}/friday/*" }] : []) })
}
resource "aws_lambda_function" "friday" {
  for_each         = local.friday
  function_name    = each.value
  runtime          = "python3.12"
  architectures    = ["arm64"]
  role             = aws_iam_role.friday[each.key].arn
  handler          = "friday_cloud.handler"
  filename         = data.archive_file.friday[each.key].output_path
  source_code_hash = data.archive_file.friday[each.key].output_base64sha256
  timeout          = var.enable_video_studio ? 150 : 90
  memory_size      = var.enable_video_studio ? 1024 : 128
  layers           = var.enable_video_studio ? [aws_lambda_layer_version.studio[0].arn] : []
  environment {
    variables = { TABLE = aws_dynamodb_table.ledger.name, ACCESS_HASH = var.friday_hash, MEDIA_BUCKET = var.enable_video_studio ? aws_s3_bucket.artifacts[0].bucket : "" }
  }
  depends_on = [aws_iam_role_policy.friday]
}
resource "aws_apigatewayv2_api" "friday" {
  for_each      = local.friday
  name          = each.value
  protocol_type = "HTTP"
  cors_configuration {
    allow_origins = ["https://shreyo-ghosh.github.io"]
    allow_methods = ["POST"]
    allow_headers = ["authorization", "content-type"]
    max_age       = 600
  }
}
resource "aws_apigatewayv2_integration" "friday" {
  for_each               = local.friday
  api_id                 = aws_apigatewayv2_api.friday[each.key].id
  integration_type       = "AWS_PROXY"
  integration_uri        = aws_lambda_function.friday[each.key].invoke_arn
  payload_format_version = "2.0"
}
resource "aws_apigatewayv2_route" "friday" {
  for_each  = local.friday
  api_id    = aws_apigatewayv2_api.friday[each.key].id
  route_key = "POST /friday"
  target    = "integrations/${aws_apigatewayv2_integration.friday[each.key].id}"
}
resource "aws_apigatewayv2_stage" "friday" {
  for_each    = local.friday
  api_id      = aws_apigatewayv2_api.friday[each.key].id
  name        = "$default"
  auto_deploy = true
  default_route_settings {
    throttling_rate_limit  = 1
    throttling_burst_limit = 4
  }
}
resource "aws_lambda_permission" "dashboard" {
  for_each      = local.friday
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.friday[each.key].function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.friday[each.key].execution_arn}/*/POST/friday"
}
resource "aws_cloudwatch_event_rule" "review" {
  for_each            = local.friday
  name                = each.value
  schedule_expression = "cron(0 3,8,14 * * ? *)"
  # The legacy review posts YouTube and Instagram replies without autonomy flags; the Avengers own that work now.
  state = "DISABLED"
}
resource "aws_lambda_permission" "review" {
  for_each      = local.friday
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.friday[each.key].function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.review[each.key].arn
}
resource "aws_cloudwatch_event_target" "review" {
  for_each   = local.friday
  rule       = aws_cloudwatch_event_rule.review[each.key].name
  arn        = aws_lambda_function.friday[each.key].arn
  input      = jsonencode({ action = "review" })
  depends_on = [aws_lambda_permission.review]
}
output "friday_url" {
  value = try("${aws_apigatewayv2_api.friday["manager"].api_endpoint}/friday", null)
}

variable "enable_video_studio" {
  type    = bool
  default = false
  validation {
    condition     = !var.enable_video_studio || (var.enable_artifact_bucket && var.friday_hash != "")
    error_message = "The video studio requires the private bucket and FRIDAY."
  }
}
resource "aws_lambda_layer_version" "studio" {
  count                    = var.enable_video_studio ? 1 : 0
  layer_name               = "launchlayer-video-studio"
  compatible_architectures = ["arm64"]
  compatible_runtimes      = ["python3.12"]
  filename                 = "${path.module}/media-layer.zip"
  source_code_hash         = var.enable_video_studio ? filebase64sha256("${path.module}/media-layer.zip") : null
}
