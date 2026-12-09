data "aws_secretsmanager_secret" "clerk-secret-key" {
  name = local.is_production ? "production/CLERK_SECRET_KEY" : "feature/CLERK_SECRET_KEY"
}


data "aws_secretsmanager_secret" "gemini-api-key" {
  name = "GEMINI_API_KEY"
}

data "aws_secretsmanager_secret" "logfire-write-token" {
  count = var.enable_logfire ? 1 : 0
  name  = "LOGFIRE_WRITE_TOKEN"
}

data "aws_secretsmanager_secret" "sentry-dsn" {
  count = var.enable_sentry ? 1 : 0
  name  = "SENTRY_DSN"
}

resource "aws_secretsmanager_secret" "confirmation-token-secret" {
  name                    = "${local.feature_environment}CONFIRMATION_TOKEN_SECRET"
  description             = "Signs the confirmation tokens an asks-first route issues. Generated once; Terraform never reads it back."
  recovery_window_in_days = local.is_production ? 30 : 0
}

ephemeral "aws_secretsmanager_random_password" "confirmation-token-secret" {
  password_length     = 48
  exclude_punctuation = true
}

resource "aws_secretsmanager_secret_version" "confirmation-token-secret" {
  secret_id                = aws_secretsmanager_secret.confirmation-token-secret.id
  secret_string_wo         = ephemeral.aws_secretsmanager_random_password.confirmation-token-secret.random_password
  secret_string_wo_version = 1
}

output "confirmation_token_secret_arn" {
  description = "The secret every deployable that serves API routes signs confirmation tokens with."
  value       = aws_secretsmanager_secret_version.confirmation-token-secret.secret_arn
}

data "aws_secretsmanager_secret_version" "redis-auth-token" {
  secret_id = data.terraform_remote_state.operations.outputs.redis_auth_token_secret_arn
}

locals {
  secret_variables = merge({
    "REDIS_PASSWORD"            = data.terraform_remote_state.operations.outputs.redis_auth_token_secret_arn
    "CLERK_SECRET_KEY"          = data.aws_secretsmanager_secret.clerk-secret-key.arn
    "GEMINI_API_KEY"            = data.aws_secretsmanager_secret.gemini-api-key.arn
    "CONFIRMATION_TOKEN_SECRET" = aws_secretsmanager_secret_version.confirmation-token-secret.secret_arn
    },
    var.enable_sentry ? { SENTRY_DSN = data.aws_secretsmanager_secret.sentry-dsn[0].arn } : {},
    var.enable_logfire ? { LOGFIRE_WRITE_TOKEN = data.aws_secretsmanager_secret.logfire-write-token[0].arn } : {},
  )
}
