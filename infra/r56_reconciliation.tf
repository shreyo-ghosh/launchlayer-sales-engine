# R5.6 policies were installed out of band. Import the existing policies into
# the matching state before enabling this flag; do not apply a partial plan.
variable "manage_r56_policies" {
  type    = bool
  default = false
}

variable "enable_release_versioning" {
  type    = bool
  default = false
}

resource "aws_iam_role_policy" "r56_worker" {
  count = var.manage_r56_policies ? 1 : 0
  name  = "launchlayer-r56-worker"
  role  = aws_iam_role.lambda["worker"].name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["dynamodb:GetItem", "dynamodb:PutItem"]
      Resource = local.ledger_arn
      Condition = {
        "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = ["avengers#buyers#*"] }
        Null                      = { "dynamodb:LeadingKeys" = "false" }
      }
    }]
  })
}

resource "aws_iam_role_policy" "r56_friday" {
  for_each = var.manage_r56_policies ? local.friday : {}
  name     = "launchlayer-r56-friday"
  role     = aws_iam_role.friday[each.key].name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["dynamodb:GetItem"]
        Resource = local.ledger_arn
        Condition = {
          "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = ["avengers#growth#latest", "avengers#buyers#latest", "avengers#latest", "sales#approval#*"] }
          Null                      = { "dynamodb:LeadingKeys" = "false" }
        }
      },
      {
        Effect   = "Allow"
        Action   = ["dynamodb:PutItem"]
        Resource = local.ledger_arn
        Condition = {
          "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = ["sales#approval#*"] }
          Null                      = { "dynamodb:LeadingKeys" = "false" }
        }
      }
    ]
  })
}

resource "aws_s3_bucket_versioning" "releases" {
  count  = var.enable_release_versioning ? length(aws_s3_bucket.artifacts) : 0
  bucket = aws_s3_bucket.artifacts[count.index].id
  versioning_configuration {
    status = "Enabled"
  }
}
