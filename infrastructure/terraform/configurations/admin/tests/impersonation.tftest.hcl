mock_provider "azurerm" {}
mock_provider "azuread" {}
mock_provider "azapi" {}

override_data {
  target = data.terraform_remote_state.operations
  values = {
    outputs = {
      feature_resource_group_name              = "feature-0000"
      production_resource_group_name           = "production-0000"
      operations_resource_group_id             = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/ops"
      operations_key_vault_uri                 = "https://ops.vault.azure.net/"
      production_resource_group_id             = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/prod"
      feature_resource_group_id                = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/feat"
      production_key_vault_id                  = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/prod/providers/Microsoft.KeyVault/vaults/p"
      feature_key_vault_id                     = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/feat/providers/Microsoft.KeyVault/vaults/f"
      production_key_vault_uri                 = "https://p.vault.azure.net/"
      feature_key_vault_uri                    = "https://f.vault.azure.net/"
      production_cosmos_account_name           = "acme-p"
      feature_cosmos_account_name              = "acme-f"
      production_cosmos_account_id             = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/prod/providers/Microsoft.DocumentDB/databaseAccounts/p"
      feature_cosmos_account_id                = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/feat/providers/Microsoft.DocumentDB/databaseAccounts/f"
      production_cosmos_endpoint               = "https://p.documents.azure.com:443/"
      feature_cosmos_endpoint                  = "https://f.documents.azure.com:443/"
      production_storage_account_name          = "storagep"
      feature_storage_account_name             = "storagef"
      production_servicebus_namespace_hostname = "p.servicebus.windows.net"
      feature_servicebus_namespace_hostname    = "f.servicebus.windows.net"
      production_container_app_environment_id  = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/prod/providers/Microsoft.App/managedEnvironments/p"
      feature_container_app_environment_id     = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/feat/providers/Microsoft.App/managedEnvironments/f"
      container_registry_login_server          = "operations0000.azurecr.io"
      production_log_analytics_workspace_id    = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/prod/providers/Microsoft.OperationalInsights/workspaces/p"
      feature_log_analytics_workspace_id       = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/feat/providers/Microsoft.OperationalInsights/workspaces/f"
      production_log_analytics_customer_id     = "00000000-0000-0000-0000-000000000003"
      feature_log_analytics_customer_id        = "00000000-0000-0000-0000-000000000004"
      dns_zone_name                            = "acme.example.com"
      dns_zone_resource_group_name             = "ops"
    }
  }
}

override_data {
  target = data.terraform_remote_state.services
  values = {
    outputs = {
      cosmos_database_name         = "acme"
      redis_hostname               = "acme-cache.redis.cache.windows.net"
      redis_ssl_port               = 6380
      redis_password_secret_id     = "https://p.vault.azure.net/secrets/REDIS-PASSWORD"
      confirmation_token_secret_id = "https://p.vault.azure.net/secrets/CONFIRMATION-TOKEN-SECRET"
      signing_key_ids = {
        billing  = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/prod/providers/Microsoft.KeyVault/vaults/p/keys/billing-s-signing"
        ledger   = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/prod/providers/Microsoft.KeyVault/vaults/p/keys/ledger-s-signing"
        channels = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/prod/providers/Microsoft.KeyVault/vaults/p/keys/channels-s-signing"
      }
    }
  }
}

run "admin_signs_only_as_the_services_it_impersonates" {
  command = plan
  variables {
    impersonated_services = ["ledger"]
  }
  assert {
    condition     = toset(keys(azurerm_role_assignment.admin-impersonation-signer)) == toset(["ledger"])
    error_message = "admin holds sign on the keys of the services it impersonates and on no other"
  }
  assert {
    condition     = azurerm_role_assignment.admin-impersonation-signer["ledger"].scope == "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/prod/providers/Microsoft.KeyVault/vaults/p/keys/ledger-s-signing" && azurerm_role_assignment.admin-impersonation-signer["ledger"].role_definition_name == "Key Vault Crypto User"
    error_message = "admin's sign role is scoped to the one key"
  }
  assert {
    condition     = alltrue([for assignment in local.admin_role_assignments : !contains(["Key Vault Crypto User", "Key Vault Reader"], assignment.role)])
    error_message = "admin holds no key role on the resource group"
  }
}
