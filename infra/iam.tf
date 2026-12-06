locals {
  # Known before deployment so reviewers can see every runtime statement in plan output.
  jobs_arn   = "arn:aws:sqs:ap-south-1:${var.account_id}:${aws_sqs_queue.jobs.name}"
  ledger_arn = "arn:aws:dynamodb:ap-south-1:${var.account_id}:table/${aws_dynamodb_table.ledger.name}"
}

resource "aws_iam_role" "lambda" {
  for_each = local.functions
  name     = "${local.name}-${each.key}"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { Service = "lambda.amazonaws.com" }
    }]
  })
}

resource "aws_iam_role_policy" "lambda" {
  for_each = local.functions
  name     = "dry-run-runtime"
  role     = aws_iam_role.lambda[each.key].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat([
      {
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = "arn:aws:logs:ap-south-1:${var.account_id}:log-group:${aws_cloudwatch_log_group.lambda[each.key].name}:log-stream:*"
      },
      {
        Effect   = "Deny"
        Action   = "bedrock:*"
        Resource = "*"
      }
      ], [for statement in [{
        Effect   = "Allow"
        Action   = "sqs:SendMessage"
        Resource = local.jobs_arn
      }] : statement if each.key == "orchestrator"
      ], [for statement in [
        {
          Effect   = "Allow"
          Action   = ["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes", "sqs:ChangeMessageVisibility"]
          Resource = local.jobs_arn
        },
        {
          Effect   = "Allow"
          Action   = "dynamodb:GetItem"
          Resource = local.ledger_arn
          Condition = {
            "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = ["job#*"] }
            Null                      = { "dynamodb:LeadingKeys" = "false" }
          }
        },
        {
          Effect   = "Allow"
          Action   = "dynamodb:PutItem"
          Resource = local.ledger_arn
          Condition = {
            "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = ["job#*"] }
            Null                      = { "dynamodb:LeadingKeys" = "false" }
            StringEquals              = { "dynamodb:EnclosingOperation" = "TransactWriteItems" }
          }
        },
        {
          Effect   = "Allow"
          Action   = "dynamodb:UpdateItem"
          Resource = local.ledger_arn
          Condition = {
            "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = ["budget#*"] }
            Null                      = { "dynamodb:LeadingKeys" = "false" }
            StringEquals              = { "dynamodb:EnclosingOperation" = "TransactWriteItems" }
          }
        }
    ] : statement if each.key == "worker"])
  })
}

variable "bedrock_destinations" {
  description = "Exact foundation-model ARNs returned by GetInferenceProfile in ap-south-1. Omit both for a configuration-only plan."
  type        = map(set(string))
  default     = {}

  validation {
    condition = length(var.bedrock_destinations) == 0 || (
      toset(keys(var.bedrock_destinations)) == toset(["micro", "lite"]) &&
      alltrue([
        for model, arns in var.bedrock_destinations : length(arns) > 0 && alltrue([
          for arn in arns : can(regex("^arn:aws:bedrock:ap-[a-z]+-[0-9]+::foundation-model/amazon[.]nova-${model}-v1:0$", arn))
        ])
      ])
    )
    error_message = "Supply both model sets with exact APAC Nova foundation-model ARNs and no wildcards."
  }
}

locals {
  review_profiles = {
    for model, destinations in var.bedrock_destinations : model => {
      arn = "arn:aws:bedrock:ap-south-1:${var.account_id}:inference-profile/apac.amazon.nova-${model}-v1:0"
      models = setunion(destinations, toset([
        "arn:aws:bedrock:ap-south-1::foundation-model/amazon.nova-${model}-v1:0"
      ]))
    }
  }
}

output "bedrock_policy_for_review" {
  description = "Unattached example for a later authorization review. Both dry-run roles explicitly deny Bedrock."
  value = length(local.review_profiles) == 0 ? null : jsonencode({
    Version = "2012-10-17"
    Statement = flatten([
      for profile in values(local.review_profiles) : [
        {
          Effect   = "Allow"
          Action   = "bedrock:InvokeModel"
          Resource = profile.arn
        },
        {
          Effect   = "Allow"
          Action   = "bedrock:InvokeModel"
          Resource = profile.models
          Condition = {
            ArnEquals = { "bedrock:InferenceProfileArn" = profile.arn }
          }
        }
      ]
    ])
  })
}
