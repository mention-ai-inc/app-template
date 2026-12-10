data "vercel_project_directory" "web-app" {
  path = "../../../.."
}

resource "vercel_project" "web-app" {
  name            = "${local.feature_environment}acme-web"
  team_id         = var.vercel_team_id
  framework       = var.frontend_framework
  ignore_command  = "exit 0" # disable Vercel's default CI/CD
  install_command = "pnpm install"
  build_command   = "pnpm build"
  root_directory  = "apps/web"

  resource_config = {
    function_default_timeout = var.function_default_timeout
  }

  environment = concat(
    [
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
    ],
    var.enable_sentry ? [
      {
        key       = "VITE_SENTRY_DSN"
        target    = ["production"]
        value     = var.sentry_dsn
        sensitive = false
      },
      {
        key       = "SENTRY_ORG"
        target    = ["production"]
        value     = var.sentry_org
        sensitive = false
      },
      {
        key       = "SENTRY_PROJECT"
        target    = ["production"]
        value     = var.sentry_project
        sensitive = false
      },
      {
        key       = "SENTRY_AUTH_TOKEN"
        target    = ["production"]
        value     = data.google_secret_manager_secret_version_access.sentry-auth-token[0].secret_data
        sensitive = true
      },
    ] : [],
  )

  lifecycle {
    precondition {
      condition     = !var.enable_sentry || (var.sentry_dsn != "" && var.sentry_org != "" && var.sentry_project != "")
      error_message = "enable_sentry needs sentry_dsn, sentry_org and sentry_project in the web terraform.tfvars."
    }
  }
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

data "google_secret_manager_secret_version_access" "sentry-auth-token" {
  count   = var.enable_sentry ? 1 : 0
  project = var.operations_project_id
  secret  = "SENTRY_AUTH_TOKEN"
}
