terraform {
  required_version = "~> 1.13.0"
  backend "s3" {}
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
    archive = {
      source  = "hashicorp/archive"
      version = "~> 2.7"
    }
  }
}

variable "account_id" {
  type = string
}

variable "google_client_id" {
  type = string
}

variable "google_client_secret" {
  type      = string
  sensitive = true
}

variable "domain_prefix" {
  type = string
}

variable "analytics_owner" {
  type    = string
  default = ""
  validation {
    condition     = var.analytics_owner == "" || can(regex("^user#[A-Za-z0-9_-]{1,128}$", var.analytics_owner))
    error_message = "analytics_owner must be empty or user#<subject>."
  }
}

variable "bedrock_destinations" {
  type = set(string)
  validation {
    condition     = length(var.bedrock_destinations) > 0 && alltrue([for arn in var.bedrock_destinations : can(regex("^arn:aws:bedrock:[a-z0-9-]+::foundation-model/amazon\\.nova-micro-v1:0$", arn))])
    error_message = "Supply exact verified Nova Micro foundation model destination ARNs."
  }
}

provider "aws" {
  region              = "ap-south-1"
  allowed_account_ids = [var.account_id]
}

locals {
  name   = "launchlayer-friday-next"
  origin = "https://shreyo-ghosh.github.io"
  url    = "${local.origin}/launchlayer-sales-engine/friday-next/"
  model  = "apac.amazon.nova-micro-v1:0"
  issuer = "https://cognito-idp.ap-south-1.amazonaws.com/${aws_cognito_user_pool.friday.id}"
}

resource "aws_cognito_user_pool" "friday" {
  name                = local.name
  user_pool_tier      = "LITE"
  deletion_protection = "ACTIVE"
  admin_create_user_config {
    allow_admin_create_user_only = true
  }
  lambda_config {
    pre_sign_up = aws_lambda_function.signup.arn
  }
  schema {
    name                = "email"
    attribute_data_type = "String"
    required            = true
    mutable             = true
    string_attribute_constraints {
      min_length = 1
      max_length = 256
    }
  }
}

resource "aws_cognito_user_pool_domain" "friday" {
  domain       = var.domain_prefix
  user_pool_id = aws_cognito_user_pool.friday.id
}

resource "aws_cognito_identity_provider" "google" {
  user_pool_id  = aws_cognito_user_pool.friday.id
  provider_name = "Google"
  provider_type = "Google"
  provider_details = {
    client_id        = var.google_client_id
    client_secret    = var.google_client_secret
    authorize_scopes = "openid email profile"
  }
  attribute_mapping = {
    email          = "email"
    email_verified = "email_verified"
    username       = "sub"
  }
}

resource "aws_cognito_user_pool_client" "friday" {
  name                                 = local.name
  user_pool_id                         = aws_cognito_user_pool.friday.id
  generate_secret                      = false
  allowed_oauth_flows_user_pool_client = true
  allowed_oauth_flows                  = ["code"]
  allowed_oauth_scopes                 = ["openid", "email", "profile"]
  callback_urls                        = [local.url]
  logout_urls                          = [local.url]
  supported_identity_providers         = [aws_cognito_identity_provider.google.provider_name]
  explicit_auth_flows                  = ["ALLOW_REFRESH_TOKEN_AUTH"]
  enable_token_revocation              = true
  prevent_user_existence_errors        = "ENABLED"
  access_token_validity                = 60
  id_token_validity                    = 60
  refresh_token_validity               = 1
  token_validity_units {
    access_token  = "minutes"
    id_token      = "minutes"
    refresh_token = "days"
  }
}

resource "aws_dynamodb_table" "chat" {
  name                        = local.name
  billing_mode                = "PAY_PER_REQUEST"
  hash_key                    = "pk"
  deletion_protection_enabled = true
  attribute {
    name = "pk"
    type = "S"
  }
  ttl {
    attribute_name = "expires"
    enabled        = true
  }
  server_side_encryption {
    enabled = true
  }
}

resource "aws_cloudwatch_log_group" "chat" {
  name              = "/aws/lambda/${local.name}"
  retention_in_days = 7
}

resource "aws_iam_role" "chat" {
  name = local.name
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "lambda.amazonaws.com" } }]
  })
}

resource "aws_iam_role_policy" "chat" {
  name = "chat-only"
  role = aws_iam_role.chat.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem"], Resource = aws_dynamodb_table.chat.arn, Condition = { "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = ["user#*", "quota#user#*"] }, Null = { "dynamodb:LeadingKeys" = "false" } } },
      { Effect = "Allow", Action = "dynamodb:GetItem", Resource = aws_dynamodb_table.chat.arn, Condition = { "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = ["nickfury#plan#*", "nickfury#delivery#*"] }, Null = { "dynamodb:LeadingKeys" = "false" } } },
      { Effect = "Allow", Action = ["dynamodb:GetItem"], Resource = "arn:aws:dynamodb:ap-south-1:${var.account_id}:table/launchlayer-sales-dev-ledger", Condition = { "ForAllValues:StringEquals" = { "dynamodb:LeadingKeys" = ["friday#manager", "friday#drafts#2026-12-07"] }, Null = { "dynamodb:LeadingKeys" = "false" } } },
      { Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"], Resource = "${aws_cloudwatch_log_group.chat.arn}:*" },
      { Effect = "Allow", Action = "ssm:GetParameter", Resource = ["arn:aws:ssm:ap-south-1:${var.account_id}:parameter/launchlayer/instagram/access-token", "arn:aws:ssm:ap-south-1:${var.account_id}:parameter/launchlayer/instagram/token-meta", "arn:aws:ssm:ap-south-1:${var.account_id}:parameter/launchlayer/youtube/oauth", "arn:aws:ssm:ap-south-1:${var.account_id}:parameter/launchlayer/publora/secure-key", "arn:aws:ssm:ap-south-1:${var.account_id}:parameter/launchlayer/calendly/read-token"] },
      { Effect = "Allow", Action = "bedrock:InvokeModel", Resource = "arn:aws:bedrock:ap-south-1:${var.account_id}:inference-profile/${local.model}" },
      { Effect = "Allow", Action = "bedrock:InvokeModel", Resource = sort(tolist(var.bedrock_destinations)), Condition = { ArnEquals = { "bedrock:InferenceProfileArn" = "arn:aws:bedrock:ap-south-1:${var.account_id}:inference-profile/${local.model}" } } }
    ]
  })
}

data "archive_file" "chat" {
  type        = "zip"
  source_file = "${path.module}/chat.py"
  output_path = "${path.module}/chat.zip"
}

resource "aws_lambda_function" "chat" {
  function_name    = local.name
  role             = aws_iam_role.chat.arn
  runtime          = "python3.12"
  architectures    = ["arm64"]
  handler          = "chat.handler"
  memory_size      = 128
  timeout          = 25
  filename         = data.archive_file.chat.output_path
  source_code_hash = data.archive_file.chat.output_base64sha256
  environment {
    variables = {
      CHAT_TABLE       = aws_dynamodb_table.chat.name
      MODEL_ID         = local.model
      CLIENT_ID        = aws_cognito_user_pool_client.friday.id
      ISSUER           = local.issuer
      OPERATIONS_TABLE = "launchlayer-sales-dev-ledger"
      # Live analytics is on only when the owner is supplied at apply time; no schedule here.
      ANALYTICS_LIVE_ENABLED = var.analytics_owner != "" ? "true" : "false"
      ANALYTICS_OWNER        = var.analytics_owner
    }
  }
  depends_on = [aws_iam_role_policy.chat]
}

resource "aws_apigatewayv2_api" "chat" {
  name          = local.name
  protocol_type = "HTTP"
  cors_configuration {
    allow_origins = [local.origin]
    allow_methods = ["POST", "OPTIONS"]
    allow_headers = ["authorization", "content-type"]
    max_age       = 300
  }
}

resource "aws_apigatewayv2_authorizer" "chat" {
  api_id           = aws_apigatewayv2_api.chat.id
  authorizer_type  = "JWT"
  identity_sources = ["$request.header.Authorization"]
  name             = "cognito"
  jwt_configuration {
    audience = [aws_cognito_user_pool_client.friday.id]
    issuer   = local.issuer
  }
}

resource "aws_apigatewayv2_integration" "chat" {
  api_id                 = aws_apigatewayv2_api.chat.id
  integration_type       = "AWS_PROXY"
  integration_uri        = aws_lambda_function.chat.invoke_arn
  payload_format_version = "2.0"
  timeout_milliseconds   = 28000
}

resource "aws_apigatewayv2_route" "chat" {
  api_id             = aws_apigatewayv2_api.chat.id
  route_key          = "POST /chat"
  target             = "integrations/${aws_apigatewayv2_integration.chat.id}"
  authorization_type = "JWT"
  authorizer_id      = aws_apigatewayv2_authorizer.chat.id
}

resource "aws_apigatewayv2_stage" "chat" {
  api_id      = aws_apigatewayv2_api.chat.id
  name        = "$default"
  auto_deploy = true
  default_route_settings {
    throttling_burst_limit = 2
    throttling_rate_limit  = 1
  }
}

resource "aws_lambda_permission" "chat" {
  statement_id  = "AllowChatApi"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.chat.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.chat.execution_arn}/*/POST/chat"
}

output "public_browser_config" {
  value = {
    domain          = "https://${var.domain_prefix}.auth.ap-south-1.amazoncognito.com"
    client_id       = aws_cognito_user_pool_client.friday.id
    endpoint        = "${aws_apigatewayv2_api.chat.api_endpoint}/chat"
    redirect        = local.url
    google_redirect = "https://${var.domain_prefix}.auth.ap-south-1.amazoncognito.com/oauth2/idpresponse"
  }
}

resource "aws_cloudwatch_log_group" "signup" {
  name              = "/aws/lambda/${local.name}-signup"
  retention_in_days = 7
}

resource "aws_iam_role" "signup" {
  name = "${local.name}-signup"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "lambda.amazonaws.com" } }]
  })
}

resource "aws_iam_role_policy" "signup" {
  name = "logging-only"
  role = aws_iam_role.signup.id
  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"], Resource = "${aws_cloudwatch_log_group.signup.arn}:*" }]
  })
}

resource "aws_lambda_function" "signup" {
  function_name    = "${local.name}-signup"
  role             = aws_iam_role.signup.arn
  runtime          = "python3.12"
  architectures    = ["arm64"]
  handler          = "chat.signup"
  memory_size      = 128
  timeout          = 5
  filename         = data.archive_file.chat.output_path
  source_code_hash = data.archive_file.chat.output_base64sha256
  depends_on       = [aws_iam_role_policy.signup]
}

resource "aws_lambda_permission" "signup" {
  statement_id   = "AllowCognitoSignup"
  action         = "lambda:InvokeFunction"
  function_name  = aws_lambda_function.signup.function_name
  principal      = "cognito-idp.amazonaws.com"
  source_arn     = aws_cognito_user_pool.friday.arn
  source_account = var.account_id
}

# Daily unattended check: GitHub Actions (main branch only) may invoke only the chat collector.
data "aws_iam_openid_connect_provider" "github" {
  url = "https://token.actions.githubusercontent.com"
}

resource "aws_iam_role" "analytics_verify" {
  name = "launchlayer-friday-analytics-verify"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Federated = data.aws_iam_openid_connect_provider.github.arn }
      Action    = "sts:AssumeRoleWithWebIdentity"
      Condition = { StringEquals = {
        "token.actions.githubusercontent.com:aud" = "sts.amazonaws.com"
        "token.actions.githubusercontent.com:sub" = "repo:shreyo-ghosh@90380532/launchlayer-sales-engine@1486013292:ref:refs/heads/main"
      } }
    }]
  })
}

resource "aws_iam_role_policy" "analytics_verify" {
  name = "invoke-analytics-collector"
  role = aws_iam_role.analytics_verify.id
  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "lambda:InvokeFunction", Resource = aws_lambda_function.chat.arn }]
  })
}
