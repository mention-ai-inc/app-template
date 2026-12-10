locals {
  admin_redirect_hosts = {
    production = ["${var.admin_subdomain}.${var.domain_name}"]
    feature    = [for environment in var.admin_feature_environments : "${environment}${var.admin_subdomain}.${var.domain_name}"]
  }
}

resource "azuread_application" "admin" {
  for_each = local.admin_redirect_hosts

  display_name     = each.key == "production" ? "Acme Admin" : "Acme Admin (${each.key})"
  description      = "Entra ID application the admin API validates its callers against."
  sign_in_audience = "AzureADMyOrg"

  web {
    redirect_uris = [for host in each.value : "https://${host}/auth/callback"]

    implicit_grant {
      id_token_issuance_enabled = false
    }
  }

  api {
    requested_access_token_version = 2
  }

  lifecycle {
    ignore_changes = [owners]
  }
}

resource "azuread_service_principal" "admin" {
  for_each = azuread_application.admin

  client_id                    = each.value.client_id
  app_role_assignment_required = true
  description                  = "Entra ID service principal for the admin API."
}

resource "azuread_application_password" "admin" {
  for_each = azuread_application.admin

  application_id = each.value.id
  display_name   = "container-app-built-in-auth"
}

resource "azurerm_key_vault_secret" "admin-auth-client-secret" {
  for_each = azuread_application_password.admin

  name         = "ADMIN-ENTRA-CLIENT-SECRET"
  value        = each.value.value
  key_vault_id = local.environment_key_vault_ids[each.key]
}

output "admin_client_ids" {
  description = "Application id of each environment's admin Entra application, by `production` and `feature`: the audience the admin API's built-in auth validates. Every feature environment shares the feature application."
  value       = { for environment, application in azuread_application.admin : environment => application.client_id }
}

output "admin_auth_client_secret_ids" {
  description = "Versionless Key Vault ids of the client secret the admin API's built-in auth signs in with, by `production` and `feature`."
  value       = { for environment, secret in azurerm_key_vault_secret.admin-auth-client-secret : environment => secret.versionless_id }
}
