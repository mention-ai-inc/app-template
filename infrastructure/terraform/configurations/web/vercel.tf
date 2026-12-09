data "azurerm_key_vault_secret" "sentry-auth-token" {
  count = var.web_sentry_auth_token_secret_name == "" ? 0 : 1

  name         = var.web_sentry_auth_token_secret_name
  key_vault_id = local.operations.operations_key_vault_id
}

data "vercel_project_directory" "web-app" {
  path = "../../../.."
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

  environment = concat(
    [
      {
        key       = "VITE_CLERK_PUBLISHABLE_KEY"
        target    = ["production"]
        value     = module.environment.settings.tokens.clerk_publishable_key
        sensitive = false
      },
      {
        key       = "VITE_FEATURE_ENVIRONMENT"
        target    = ["production"]
        value     = local.feature_environment
        sensitive = false
      },
    ],
    var.web_sentry_dsn == "" ? [] : [
      {
        key       = "VITE_SENTRY_DSN"
        target    = ["production"]
        value     = var.web_sentry_dsn
        sensitive = false
      },
    ],
    [
      for token in data.azurerm_key_vault_secret.sentry-auth-token : {
        key       = "SENTRY_AUTH_TOKEN"
        target    = ["production"]
        value     = token.value
        sensitive = true
      }
    ],
  )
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
