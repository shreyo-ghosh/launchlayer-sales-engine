# Reuse the existing GitHub provider. Enable only after configuring the
# production environment to allow main and require deployment approval.
variable "enable_github_deploy" {
  type    = bool
  default = false
}

resource "aws_iam_role" "github_deploy" {
  count                = var.enable_github_deploy ? 1 : 0
  name                 = "launchlayer-sales-dev-github-deploy"
  max_session_duration = 3600

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRoleWithWebIdentity"
      Principal = { Federated = aws_iam_openid_connect_provider.github.arn }
      Condition = {
        StringEquals = {
          "token.actions.githubusercontent.com:aud" = "sts.amazonaws.com"
          "token.actions.githubusercontent.com:sub" = "repo:shreyo-ghosh@90380532/launchlayer-sales-engine@1486013292:environment:production"
        }
      }
    }]
  })
}

resource "aws_iam_role_policy" "github_deploy" {
  count = var.enable_github_deploy ? 1 : 0
  name  = "verified-lambda-code-only"
  role  = aws_iam_role.github_deploy[0].name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["lambda:GetFunctionConfiguration", "lambda:UpdateFunctionCode"]
        Resource = [for name in ["launchlayer-sales-dev-worker", "launchlayer-sales-dev-orchestrator", "launchlayer-friday"] : "arn:aws:lambda:ap-south-1:${var.account_id}:function:${name}"]
      },
      {
        Effect   = "Allow"
        Action   = ["s3:GetObjectVersion"]
        Resource = "arn:aws:s3:::launchlayer-sales-dev-${var.account_id}-ap-south-1/releases/*"
      }
    ]
  })
}

output "github_deploy_role_arn" {
  value = var.enable_github_deploy ? aws_iam_role.github_deploy[0].arn : null
}
