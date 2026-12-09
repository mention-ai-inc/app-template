resource "aws_kms_key" "signing" {
  for_each = toset(keys(local.deployables))

  description              = "Signs the JWTs ${local.feature_environment}${each.value}-s issues."
  key_usage                = "SIGN_VERIFY"
  customer_master_key_spec = "RSA_2048"
  deletion_window_in_days  = local.is_production ? 30 : 7
}

resource "aws_kms_alias" "signing" {
  for_each = aws_kms_key.signing

  name          = "alias/${local.feature_environment}${each.key}-s"
  target_key_id = each.value.key_id
}

data "aws_iam_policy_document" "signing" {
  for_each = aws_kms_key.signing

  statement {
    sid       = "SignAsItself"
    effect    = "Allow"
    actions   = ["kms:DescribeKey", "kms:Sign"]
    resources = [each.value.arn]
  }

  statement {
    sid       = "VerifyEveryDeployable"
    effect    = "Allow"
    actions   = ["kms:GetPublicKey"]
    resources = [for key in aws_kms_key.signing : key.arn]
  }
}

resource "aws_iam_role_policy" "signing" {
  for_each = aws_kms_key.signing

  name   = "${local.feature_environment}${each.key}-signing"
  role   = module.service-task-role[each.key].name
  policy = data.aws_iam_policy_document.signing[each.key].json
}

output "service_signing_key_arns" {
  description = "ARNs of the services' signing keys, keyed by service name. Admin signs impersonation tokens with them."
  value       = { for name, key in aws_kms_key.signing : name => key.arn if contains(keys(var.services), name) }
}
