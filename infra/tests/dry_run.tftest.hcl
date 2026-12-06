mock_provider "aws" {
  mock_data "aws_caller_identity" {
    defaults = {
      account_id = "123456789012"
      arn        = "arn:aws:iam::123456789012:role/dedicated-plan"
    }
  }
}

variables {
  account_id        = "123456789012"
  monthly_alert_usd = 2.5
}

run "dry_run_defaults" {
  command = plan

  assert {
    condition     = one(aws_budgets_budget.account.cost_types).include_tax
    error_message = "The account budget must include tax."
  }

  assert {
    condition     = alltrue([for rule in aws_cloudwatch_event_rule.dry_run : rule.state == "DISABLED"])
    error_message = "Scheduled execution must stay disabled."
  }

  assert {
    condition     = !aws_lambda_event_source_mapping.jobs.enabled && length(aws_s3_bucket.artifacts) == 0
    error_message = "Queue polling and artifact storage must be off by default."
  }

  assert {
    condition     = alltrue([for fn in aws_lambda_function.engine : fn.runtime == "python3.12" && contains(fn.architectures, "arm64")])
    error_message = "Both functions must use Python 3.12 ARM64."
  }
}

run "scoped_profile_review" {
  command = plan

  variables {
    # Synthetic ARNs for testing policy structure.
    bedrock_destinations = {
      micro = ["arn:aws:bedrock:ap-southeast-1::foundation-model/amazon.nova-micro-v1:0"]
      lite  = ["arn:aws:bedrock:ap-northeast-1::foundation-model/amazon.nova-lite-v1:0"]
    }
  }

  assert {
    condition = alltrue([
      for statement in jsondecode(output.bedrock_policy_for_review).Statement :
      statement.Action == "bedrock:InvokeModel"
    ]) && length(jsondecode(output.bedrock_policy_for_review).Statement) == 4
    error_message = "Expected one profile and one model statement for each Nova variant."
  }

  assert {
    condition = contains(
      jsondecode(output.bedrock_policy_for_review).Statement[1].Resource,
      "arn:aws:bedrock:ap-northeast-1::foundation-model/amazon.nova-lite-v1:0"
      ) && jsondecode(output.bedrock_policy_for_review).Statement[1].Condition.ArnEquals["bedrock:InferenceProfileArn"] == (
      "arn:aws:bedrock:ap-south-1:123456789012:inference-profile/apac.amazon.nova-lite-v1:0"
    )
    error_message = "Model invocation must use its exact approved profile and destination."
  }
}

run "optional_storage_and_stop" {
  command = plan

  variables {
    enable_artifact_bucket = true
    engine_stopped         = true
  }

  assert {
    condition = (
      length(aws_s3_bucket.artifacts) == 1 &&
      aws_s3_bucket_public_access_block.artifacts[0].block_public_policy &&
      aws_s3_bucket_public_access_block.artifacts[0].restrict_public_buckets
    )
    error_message = "Optional storage must block public access."
  }

  assert {
    condition     = alltrue([for fn in aws_lambda_function.engine : fn.environment[0].variables.ENGINE_STOPPED == "true"])
    error_message = "The stop flag must reach both handlers."
  }
}

run "root_identity_is_rejected" {
  command = plan

  override_data {
    target = data.aws_caller_identity.current
    values = { arn = "arn:aws:iam::123456789012:root" }
  }

  expect_failures = [aws_budgets_budget.account]
}
