mock_provider "azurerm" {}
mock_provider "azuread" {}
mock_provider "azapi" {}

variables {
  impersonated_services = ["ledger"]
}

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
      admin_client_ids = {
        production = "00000000-0000-0000-0000-00000000000a"
        feature    = "00000000-0000-0000-0000-00000000000b"
      }
      admin_auth_client_secret_ids = {
        production = "https://p.vault.azure.net/secrets/ADMIN-ENTRA-CLIENT-SECRET"
        feature    = "https://f.vault.azure.net/secrets/ADMIN-ENTRA-CLIENT-SECRET"
      }
      job_operator_role_definition_ids = {
        production = "/subscriptions/00000000-0000-0000-0000-000000000000/providers/Microsoft.Authorization/roleDefinitions/00000000-0000-0000-0000-0000000000c1"
        feature    = "/subscriptions/00000000-0000-0000-0000-000000000000/providers/Microsoft.Authorization/roleDefinitions/00000000-0000-0000-0000-0000000000c2"
      }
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

run "the_backfill_job_runs_as_its_own_identity" {
  command = plan
  assert {
    condition     = module.admin-backfill-identity.name == "admin-backfill"
    error_message = "the backfill job's identity is {env}admin-backfill"
  }
  assert {
    condition     = module.admin-backfill-job.job_name != "" && contains([for assignment in local.backfill_role_assignments : assignment.role], "AcrPull")
    error_message = "the backfill identity pulls its own image"
  }
  assert {
    condition     = azurerm_cosmosdb_sql_role_assignment.backfill-data.scope == "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/prod/providers/Microsoft.DocumentDB/databaseAccounts/p/dbs/acme"
    error_message = "the backfill identity holds the data role on the environment's database"
  }
  assert {
    condition     = !contains(keys(local.job_secret_env), "MICROSOFT_PROVIDER_AUTHENTICATION_SECRET") && contains(keys(local.secret_env), "MICROSOFT_PROVIDER_AUTHENTICATION_SECRET")
    error_message = "the backfill job does not reference admin's sign-in secret"
  }
}

run "the_admin_api_writes_only_its_own_containers" {
  command = plan
  assert {
    condition     = toset(keys(azurerm_cosmosdb_sql_role_assignment.admin-data)) == toset(["admin", "leases"])
    error_message = "admin-s holds the data role on admin's container and its trigger's leases"
  }
  assert {
    condition     = azurerm_cosmosdb_sql_role_assignment.admin-data["admin"].scope == "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/prod/providers/Microsoft.DocumentDB/databaseAccounts/p/dbs/acme/colls/admin"
    error_message = "admin-s's data role is scoped to admin's container"
  }
  assert {
    condition     = alltrue([for path in one(azurerm_cosmosdb_sql_container.admin.indexing_policy).excluded_path : path.path != "/\"_etag\"/?"])
    error_message = "admin's container leaves the _etag exclusion to Cosmos DB, which adds it and which the provider never reads back"
  }
  assert {
    condition     = azurerm_role_assignment.admin-jobs.role_definition_id == "/subscriptions/00000000-0000-0000-0000-000000000000/providers/Microsoft.Authorization/roleDefinitions/00000000-0000-0000-0000-0000000000c1"
    error_message = "admin starts jobs through the production job-operator role operations defines"
  }
  assert {
    condition     = local.admin_client_id == "00000000-0000-0000-0000-00000000000a"
    error_message = "production admin validates against the production admin application"
  }
}

run "a_backfill_operator_may_start_only_the_backfill_job" {
  command = plan
  variables {
    backfill_operators = {
      production = ["00000000-0000-0000-0000-0000000000d1"]
    }
  }
  assert {
    condition     = azurerm_role_assignment.backfill-operator-jobs["00000000-0000-0000-0000-0000000000d1"].role_definition_id == "/subscriptions/00000000-0000-0000-0000-000000000000/providers/Microsoft.Authorization/roleDefinitions/00000000-0000-0000-0000-0000000000c1"
    error_message = "a backfill operator holds the job-operator role"
  }
}

run "the_backfill_job_reads_its_own_execution_to_audit_it" {
  command = plan
  assert {
    condition     = azurerm_role_assignment.backfill-own-executions["Reader"].role_definition_name == "Reader" && azurerm_role_assignment.backfill-own-executions["Reader"].principal_type == "ServicePrincipal"
    error_message = "the backfill identity reads executions of its own job, to learn who started the one it runs"
  }
}

run "admin_assigns_only_roles_the_ci_identity_may_assign" {
  command = plan
  assert {
    condition = alltrue([
      for assignment in concat(local.admin_role_assignments, local.backfill_role_assignments) :
      contains(assignment.scope == local.resource_group_id ? module.permissions.deploy_assigned_roles.environment : module.permissions.deploy_assigned_roles.operations, assignment.role)
    ]) && alltrue([for role in module.permissions.admin_roles.workspace : contains(module.permissions.deploy_assigned_roles.environment, role)])
    error_message = "every role admin assigns is one the CI identity's Role Based Access Control Administrator condition admits"
  }
}

run "the_audit_trigger_matches_the_document_type_admin_writes" {
  command = plan
  assert {
    condition     = module.admin-audit-trigger.routing.document_type == "admin_audit"
    error_message = "admin's audit trigger acts on admin_audit, the documentType its audit records carry"
  }
}

run "admin_reaches_the_cache_over_tls" {
  command = plan
  assert {
    condition     = local.env_variables["REDIS_TLS"] == "true" && !contains(keys(local.env_variables), "REDIS_SSL")
    error_message = "the cache client reads REDIS_TLS, and Azure Cache for Redis serves only TLS on its SSL port"
  }
}

run "built_in_auth_keeps_no_token_store" {
  command = plan
  assert {
    condition     = azapi_resource.admin-built-in-auth.body.properties.login.tokenStore.enabled == false
    error_message = "the admin API reads X-MS-CLIENT-PRINCIPAL, which needs no token store, and Azure refuses a token store without a blob SAS setting"
  }
}
