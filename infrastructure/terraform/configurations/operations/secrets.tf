locals {
  environment_secrets = [
    "ADMIN_IAP_OAUTH_CLIENT_ID",
    "ADMIN_IAP_OAUTH_CLIENT_SECRET",
    "CLERK_SECRET_KEY",
    "GEMINI_API_KEY",
    "LOGFIRE_WRITE_TOKEN",
  ]
  provider_issued_secrets = {
    operations = [
      "SENTRY_AUTH_TOKEN",
      "SENTRY_DSN",
      "VERCEL_TERRAFORM_API_KEY",
    ]
    feature    = local.environment_secrets
    production = local.environment_secrets
  }
  provider_issued_secret_projects = {
    operations = var.operations_project_id
    feature    = module.feature-project.project_id
    production = module.production-project.project_id
  }
  provider_issued = merge([
    for scope, names in local.provider_issued_secrets : {
      for name in names : "${scope}/${name}" => {
        project = local.provider_issued_secret_projects[scope]
        name    = name
      }
    }
  ]...)
}

resource "google_secret_manager_secret" "provider-issued" {
  for_each = local.provider_issued

  project   = each.value.project
  secret_id = each.value.name

  replication {
    auto {}
  }

  lifecycle {
    prevent_destroy = true
  }
}

import {
  for_each = toset(var.existing_provider_issued_secrets)

  to = google_secret_manager_secret.provider-issued[each.value]
  id = "projects/${local.provider_issued[each.value].project}/secrets/${local.provider_issued[each.value].name}"
}
