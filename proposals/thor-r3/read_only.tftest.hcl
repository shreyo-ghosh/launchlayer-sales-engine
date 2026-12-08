mock_provider "aws" {}

run "read_only_plan" {
  command = plan

  variables {
    trusted_operator_role_arn = "arn:aws:iam::197517025619:role/SYNTHETIC-TEST-ONLY"
  }

  assert {
    condition     = length(aws_iam_role.read_only) == 3 && length(aws_iam_role_policy.read_only) == 3
    error_message = "Only three new read-only roles and policies are expected."
  }

  assert {
    condition = alltrue([
      for policy in aws_iam_role_policy.read_only :
      alltrue(flatten([
        for statement in jsondecode(policy.policy).Statement :
        [for action in statement.Action : contains(["lambda:GetFunction", "lambda:GetFunctionConfiguration", "iam:GetRole", "iam:GetRolePolicy", "iam:ListRolePolicies", "iam:ListAttachedRolePolicies", "ssm:GetParameter", "ce:GetCostAndUsage", "ce:ListCostAllocationTags"], action)]
      ]))
    ])
    error_message = "Unexpected write or invocation action."
  }

  assert {
    condition     = length(jsondecode(aws_iam_role_policy.read_only["sales-read"].policy).Statement[0].Resource) == 2
    error_message = "Sales credentials must be exactly scoped."
  }

  assert {
    condition     = strcontains(aws_iam_role.read_only["audit"].assume_role_policy, "environment:thor-audit")
    error_message = "Audit trust must be bound to the separate environment."
  }
}
