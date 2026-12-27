# No provider, credential, budget-write or campaign-write permissions.
resource "aws_iam_role" "hawkeye_intake" {
  name               = "launchlayer-hawkeye-intake"
  assume_role_policy = aws_iam_role.hawkeye.assume_role_policy
}

resource "aws_iam_role_policy" "hawkeye_intake" {
  name = "reviewed-native-intake"
  role = aws_iam_role.hawkeye_intake.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = "dynamodb:GetItem", Resource = local.workflow, Condition = { "ForAllValues:StringEquals" = { "dynamodb:LeadingKeys" = local.part2_claims }, Null = { "dynamodb:LeadingKeys" = "false" } } },
      { Effect = "Allow", Action = "dynamodb:GetItem", Resource = local.workflow, Condition = {
        "ForAllValues:StringLike" = { "dynamodb:LeadingKeys" = ["nickfury#delivery#budget-v1", "nickfury#delivery#native-reviewed-intake-v1", "nickfury#delivery#approved-assets-v1", "nickfury#delivery#native-campaign-v1", "nickfury#autonomy#published-fp-v1#*"] }
        Null                      = { "dynamodb:LeadingKeys" = "false" }
      } },
      { Effect = "Allow", Action = "dynamodb:PutItem", Resource = local.workflow, Condition = {
        "ForAllValues:StringEquals" = { "dynamodb:LeadingKeys" = ["nickfury#delivery#native-reviewed-intake-v1"] }
        Null                        = { "dynamodb:LeadingKeys" = "false" }
      } },
    ]
  })
}

resource "aws_lambda_function" "hawkeye_intake" {
  function_name    = "launchlayer-hawkeye-intake"
  role             = aws_iam_role.hawkeye_intake.arn
  runtime          = "python3.12"
  architectures    = ["arm64"]
  handler          = "hawkeye.intake_handler"
  memory_size      = 128
  timeout          = 25
  filename         = data.archive_file.hawkeye.output_path
  source_code_hash = data.archive_file.hawkeye.output_base64sha256
  environment {
    variables = { WORKFLOW_TABLE = local.table, HAWKEYE_MANAGED_ONLY = "true", HAWKEYE_MEDIA_SHA256 = local.part2_video }
  }
}

resource "aws_lambda_function_event_invoke_config" "hawkeye_intake" {
  function_name                = aws_lambda_function.hawkeye_intake.function_name
  maximum_retry_attempts       = 0
  maximum_event_age_in_seconds = 60
}

# No manager or producer invocation grant. Only a separately protected collector
# may submit the sealed pair. No object access exists before exact enrollment.
variable "part2_media" {
  type = object({
    video_version = string
    cover_sha256  = string
    cover_version = string
  })
  default = null
  validation {
    condition = var.part2_media == null ? true : (
      can(regex("^[a-f0-9]{64}$", var.part2_media.cover_sha256)) &&
      alltrue([for v in [var.part2_media.video_version, var.part2_media.cover_version] :
      can(regex("^[a-zA-Z0-9._+/=-]{1,1024}$", v)) && lower(v) != "null"])
    )
    error_message = "Provide the exact JPEG hash and both private S3 VersionIds."
  }
}

locals {
  part2_video  = "fb51a9dc05d1e0d223be8d4a01d637747abe0145b464b649f7ea5bf585c22f0b"
  part2_claims = [for channel in ["Instagram", "YouTube"] : "nickfury#autonomy#native-media-v1#${channel}#${local.part2_video}"]
  part2_objects = var.part2_media == null ? {} : {
    "${local.part2_video}.mp4"            = var.part2_media.video_version
    "${var.part2_media.cover_sha256}.jpg" = var.part2_media.cover_version
  }
}

resource "aws_iam_role_policy" "part2_media" {
  for_each = var.part2_media == null ? {} : {
    intake    = aws_iam_role.hawkeye_intake.id
    publisher = aws_iam_role.hawkeye.id
  }
  name = "part2-versioned-media"
  role = each.value
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [for key, version in local.part2_objects : {
      Effect    = "Allow", Action = "s3:GetObjectVersion"
      Resource  = "arn:aws:s3:::launchlayer-sales-dev-${var.account_id}-ap-south-1/hawkeye-campaign/${key}"
      Condition = { StringEquals = { "s3:VersionId" = version } }
    }]
  })
}
