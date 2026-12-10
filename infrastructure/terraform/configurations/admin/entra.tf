locals {
  staff_allowlist = module.permissions.engineers_members

  auth_client_secret_variable     = "MICROSOFT_PROVIDER_AUTHENTICATION_SECRET"
  auth_client_secret_setting_name = lower(replace(local.auth_client_secret_variable, "_", "-"))
}

locals {
  admin_environment_group = local.is_production ? "production" : "feature"
  admin_client_id         = local.operations.admin_client_ids[local.admin_environment_group]
}

removed {
  from = azuread_application.admin

  lifecycle {
    destroy = false
  }
}

removed {
  from = azuread_service_principal.admin

  lifecycle {
    destroy = false
  }
}

removed {
  from = azuread_application_password.admin

  lifecycle {
    destroy = false
  }
}

output "admin_client_id" {
  description = "Application ID callers request an access token for, used as the audience the admin API validates."
  value       = local.admin_client_id
}

resource "azapi_resource" "admin-built-in-auth" {
  type      = "Microsoft.App/containerApps/authConfigs@2024-03-01"
  name      = "current"
  parent_id = module.admin-server.container_app_id

  body = {
    properties = {
      platform = {
        enabled = true
      }

      globalValidation = {
        unauthenticatedClientAction = "RedirectToLoginPage"
        redirectToProvider          = "azureactivedirectory"
      }

      identityProviders = {
        azureActiveDirectory = {
          enabled = true

          registration = {
            openIdIssuer            = "https://login.microsoftonline.com/${var.tenant_id}/v2.0"
            clientId                = local.admin_client_id
            clientSecretSettingName = local.auth_client_secret_setting_name
          }

          validation = {
            allowedAudiences = [local.admin_client_id]
          }
        }
      }

      login = {
        tokenStore = {
          enabled = false
        }
      }
    }
  }
}
