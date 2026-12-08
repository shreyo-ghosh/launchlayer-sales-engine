terraform {
  required_version = "~> 1.13.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }
}

variable "account_id" {
  type    = string
  default = "197517025619"
  validation {
    condition     = var.account_id == "197517025619"
    error_message = "Only the existing LaunchLayer account is allowed."
  }
}

variable "trusted_operator_role_arn" {
  description = "Existing independently reviewed non-root operator role. Required; never guess or use a wildcard."
  type        = string
  validation {
    condition     = can(regex("^arn:aws:iam::197517025619:role/[A-Za-z0-9+=,.@_/-]+$", var.trusted_operator_role_arn))
    error_message = "An exact existing IAM role ARN in the LaunchLayer account is required."
  }
}

provider "aws" {
  region              = "ap-south-1"
  allowed_account_ids = [var.account_id]
}

locals {
  prefix = "arn:aws:lambda:ap-south-1:${var.account_id}:function:"
  agents = ["friday-next", "nick-fury", "black-widow", "doctor-strange", "spiderman", "iron-man", "hawkeye", "captain-america", "vision"]
  inventory_roles = concat(
    [for agent in local.agents : "arn:aws:iam::${var.account_id}:role/launchlayer-${agent}"],
    [for name in ["launchlayer-avengers-github-cd", "launchlayer-sales-dev-github-plan"] : "arn:aws:iam::${var.account_id}:role/${name}"]
  )
  policies = {
    audit = [
      {
        Effect   = "Allow"
        Action   = ["lambda:GetFunction", "lambda:GetFunctionConfiguration"]
        Resource = [for agent in local.agents : "${local.prefix}launchlayer-${agent}"]
      },
      {
        Effect   = "Allow"
        Action   = ["iam:GetRole", "iam:GetRolePolicy", "iam:ListRolePolicies", "iam:ListAttachedRolePolicies"]
        Resource = local.inventory_roles
      }
    ]
    sales-read = [
      {
        Effect = "Allow"
        Action = ["ssm:GetParameter"]
        Resource = [
          "arn:aws:ssm:ap-south-1:${var.account_id}:parameter/launchlayer/gmail/oauth",
          "arn:aws:ssm:ap-south-1:${var.account_id}:parameter/launchlayer/hubspot/contacts-read"
        ]
      }
    ]
    billing-read = [
      {
        Effect   = "Allow"
        Action   = ["ce:GetCostAndUsage", "ce:ListCostAllocationTags"]
        Resource = "*"
      }
    ]
  }
  operator_trust = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { AWS = var.trusted_operator_role_arn }
    }]
  })
  audit_trust = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRoleWithWebIdentity"
      Principal = { Federated = "arn:aws:iam::${var.account_id}:oidc-provider/token.actions.githubusercontent.com" }
      Condition = {
        StringEquals = {
          "token.actions.githubusercontent.com:aud" = "sts.amazonaws.com"
          "token.actions.githubusercontent.com:sub" = "repo:shreyo-ghosh@90380532/launchlayer-sales-engine@1486013292:environment:thor-audit"
        }
      }
    }]
  })
}

resource "aws_iam_role" "read_only" {
  for_each             = local.policies
  name                 = "launchlayer-thor-r3-${each.key}"
  assume_role_policy   = each.key == "audit" ? local.audit_trust : local.operator_trust
  max_session_duration = 3600
  tags = {
    Project = "LaunchLayer"
    Purpose = "THOR-R3-read-only"
  }
}

resource "aws_iam_role_policy" "read_only" {
  for_each = local.policies
  name     = "thor-r3-${each.key}-read-only"
  role     = aws_iam_role.read_only[each.key].name
  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = each.value
  })
}

output "review_only_role_names" {
  value = sort([for role in aws_iam_role.read_only : role.name])
}
