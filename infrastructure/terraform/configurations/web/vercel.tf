data "vercel_project_directory" "web-app" {
  path = "../../../.."
}

data "aws_secretsmanager_secret_version" "sentry-auth-token" {
  count     = var.enable_sentry ? 1 : 0
  secret_id = "SENTRY_AUTH_TOKEN"
}

locals {
  sentry_build_settings = var.enable_sentry ? {
    VITE_SENTRY_DSN = var.sentry_dsn
    SENTRY_ORG      = var.sentry_org
    SENTRY_PROJECT  = var.sentry_project
  } : {}
  sentry_environment = concat(
    [
      for key, value in local.sentry_build_settings : {
        key    = key
        target = ["production"]
        value  = value
      } if value != ""
    ],
    [
      for token in data.aws_secretsmanager_secret_version.sentry-auth-token : {
        key       = "SENTRY_AUTH_TOKEN"
        target    = ["production"]
        value     = token.secret_string
        sensitive = true
      }
    ],
  )
}

resource "vercel_project" "web-app" {
  name            = "${local.feature_environment}acme-web"
  team_id         = var.vercel_team_id
  framework       = var.frontend_framework
  ignore_command  = "exit 0"
  install_command = "pnpm install"
  build_command   = "pnpm build"
  root_directory  = "apps/web"

  resource_config = {
    function_default_timeout = var.function_default_timeout
  }

  environment = concat([
    {
      key    = "VITE_CLERK_PUBLISHABLE_KEY"
      target = ["production"]
      value  = module.environment.settings.tokens.clerk_publishable_key
    },
    {
      key    = "VITE_FEATURE_ENVIRONMENT"
      target = ["production"]
      value  = local.feature_environment
    }
  ], local.sentry_environment)
}

resource "vercel_project_domain" "web-app" {
  project_id = vercel_project.web-app.id
  team_id    = var.vercel_team_id
  domain     = "${local.feature_environment}${var.app_domain}"
}

resource "vercel_deployment" "web-app" {
  project_id  = vercel_project.web-app.id
  team_id     = var.vercel_team_id
  files       = data.vercel_project_directory.web-app.files
  path_prefix = data.vercel_project_directory.web-app.path
  production  = true

  project_settings = {
    output_directory = "dist"
  }
}
