# Separate state and approval. Plan this directory with a dedicated identity.
data "aws_caller_identity" "current" {}

locals {
  name = "launchlayer-sales-dev"
}

resource "aws_iam_openid_connect_provider" "github" {
  url            = "https://token.actions.githubusercontent.com"
  client_id_list = ["sts.amazonaws.com"]

  lifecycle {
    precondition {
      condition     = data.aws_caller_identity.current.arn != "arn:aws:iam::${var.account_id}:root"
      error_message = "Use a dedicated non-root identity for AWS plans."
    }
  }
}

resource "aws_iam_role" "github_plan" {
  name                 = "${local.name}-github-plan"
  max_session_duration = 3600

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow"
      Action = "sts:AssumeRoleWithWebIdentity"
      Principal = {
        Federated = "arn:aws:iam::${var.account_id}:oidc-provider/${trimprefix(aws_iam_openid_connect_provider.github.url, "https://")}"
      }
      Condition = {
        StringEquals = {
          "token.actions.githubusercontent.com:aud" = "sts.amazonaws.com"
          "token.actions.githubusercontent.com:sub" = "repo:shreyo-ghosh@90380532/launchlayer-sales-engine@1486013292:environment:terraform-plan"
        }
      }
    }]
  })
}

resource "aws_iam_role_policy" "read_plan" {
  name = "terraform-plan-read"
  role = aws_iam_role.github_plan.name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = ["lambda:GetFunction", "lambda:GetFunctionCodeSigningConfig", "lambda:GetPolicy",
        "lambda:GetFunctionConcurrency", "lambda:ListVersionsByFunction", "lambda:ListTags"]
        Resource = [
          for role in ["orchestrator", "worker"] : "arn:aws:lambda:ap-south-1:${var.account_id}:function:${local.name}-${role}"
        ]
      },
      {
        Effect   = "Allow"
        Action   = ["sqs:GetQueueAttributes", "sqs:ListQueueTags"]
        Resource = ["arn:aws:sqs:ap-south-1:${var.account_id}:${local.name}-jobs", "arn:aws:sqs:ap-south-1:${var.account_id}:${local.name}-dlq"]
      },
      {
        Effect   = "Allow"
        Action   = ["dynamodb:DescribeTable", "dynamodb:DescribeTimeToLive", "dynamodb:DescribeContinuousBackups", "dynamodb:ListTagsOfResource"]
        Resource = "arn:aws:dynamodb:ap-south-1:${var.account_id}:table/${local.name}-ledger"
      },
      {
        Effect   = "Allow"
        Action   = ["events:DescribeRule", "events:ListTargetsByRule", "events:ListTagsForResource"]
        Resource = ["arn:aws:events:ap-south-1:${var.account_id}:rule/${local.name}-micro", "arn:aws:events:ap-south-1:${var.account_id}:rule/${local.name}-lite"]
      },
      {
        Effect   = "Allow"
        Action   = ["iam:GetRole", "iam:GetRolePolicy", "iam:ListRolePolicies", "iam:ListAttachedRolePolicies", "iam:ListRoleTags"]
        Resource = ["arn:aws:iam::${var.account_id}:role/${local.name}-orchestrator", "arn:aws:iam::${var.account_id}:role/${local.name}-worker"]
      },
      {
        Effect   = "Allow"
        Action   = ["logs:ListTagsForResource", "logs:ListTagsLogGroup"]
        Resource = "arn:aws:logs:ap-south-1:${var.account_id}:log-group:/aws/lambda/${local.name}-*"
      },
      {
        Effect   = "Allow"
        Action   = ["budgets:ViewBudget", "budgets:ListTagsForResource"]
        Resource = "arn:aws:budgets::${var.account_id}:budget/${local.name}-monthly"
      },
      {
        Effect   = "Allow"
        Action   = ["s3:ListBucket", "s3:GetBucketLocation", "s3:GetBucketTagging", "s3:GetBucketPublicAccessBlock", "s3:GetEncryptionConfiguration"]
        Resource = "arn:aws:s3:::${local.name}-${var.account_id}-ap-south-1"
      },
      {
        Effect   = "Allow"
        Action   = "lambda:GetEventSourceMapping"
        Resource = "arn:aws:lambda:ap-south-1:${var.account_id}:event-source-mapping:*"
        Condition = {
          ArnEquals = {
            "lambda:FunctionArn" = "arn:aws:lambda:ap-south-1:${var.account_id}:function:${local.name}-worker"
          }
        }
      },
      {
        # CloudWatch does not support a resource ARN for this listing action.
        Effect   = "Allow"
        Action   = "logs:DescribeLogGroups"
        Resource = "*"
        Condition = {
          StringEquals = { "aws:RequestedRegion" = "ap-south-1" }
        }
      }
    ]
  })
}

output "github_plan_role_arn" {
  value = aws_iam_role.github_plan.arn
}
