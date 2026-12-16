# Import-only reconciliation candidate. Never apply until exact live policy
# and the owning Terraform state are independently verified.
terraform {
  required_version = "~> 1.13.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }
}

provider "aws" {
  region              = "ap-south-1"
  allowed_account_ids = ["197517025619"]
}

import {
  to = aws_iam_role_policy.native_campaign_delivery
  id = "launchlayer-hawkeye:native-campaign-delivery"
}

resource "aws_iam_role_policy" "native_campaign_delivery" {
  name = "native-campaign-delivery"
  role = "launchlayer-hawkeye"
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = "s3:GetObjectVersion"
      Resource = "arn:aws:s3:::launchlayer-sales-dev-197517025619-ap-south-1/hawkeye-campaign/*"
    }]
  })
}
