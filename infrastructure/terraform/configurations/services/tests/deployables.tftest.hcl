mock_provider "azurerm" {}
mock_provider "random" {}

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
      production_servicebus_namespace_id       = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/prod/providers/Microsoft.ServiceBus/namespaces/p"
      feature_servicebus_namespace_id          = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/feat/providers/Microsoft.ServiceBus/namespaces/f"
      production_servicebus_namespace_hostname = "p.servicebus.windows.net"
      feature_servicebus_namespace_hostname    = "f.servicebus.windows.net"
      production_servicebus_namespace_name     = "acme-p"
      feature_servicebus_namespace_name        = "acme-f"
      production_cosmos_account_name           = "acme-p"
      feature_cosmos_account_name              = "acme-f"
      production_cosmos_account_id             = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/prod/providers/Microsoft.DocumentDB/databaseAccounts/p"
      feature_cosmos_account_id                = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/feat/providers/Microsoft.DocumentDB/databaseAccounts/f"
      production_cosmos_endpoint               = "https://p.documents.azure.com:443/"
      feature_cosmos_endpoint                  = "https://f.documents.azure.com:443/"
      production_storage_account_id            = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/prod/providers/Microsoft.Storage/storageAccounts/p"
      feature_storage_account_id               = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/feat/providers/Microsoft.Storage/storageAccounts/f"
      production_storage_account_name          = "storagep"
      feature_storage_account_name             = "storagef"
      production_container_app_environment_id  = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/prod/providers/Microsoft.App/managedEnvironments/p"
      feature_container_app_environment_id     = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/feat/providers/Microsoft.App/managedEnvironments/f"
      container_registry_login_server          = "operations0000.azurecr.io"
      dns_zone_name                            = "acme.example.com"
      dns_zone_resource_group_name             = "ops"
      dns_zone_id                              = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/ops/providers/Microsoft.Network/dnsZones/acme.example.com"
      production_front_door_profile_id         = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/prod/providers/Microsoft.Cdn/profiles/p"
      feature_front_door_profile_id            = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/feat/providers/Microsoft.Cdn/profiles/f"
      production_front_door_resource_guid      = "00000000-0000-0000-0000-000000000001"
      feature_front_door_resource_guid         = "00000000-0000-0000-0000-000000000002"
      pull_request_service_principal_object_id = "00000000-0000-0000-0000-0000000000a4"
      static_assets_container_id               = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/ops/providers/Microsoft.Storage/storageAccounts/o/blobServices/default/containers/static-assets"
    }
  }
}

run "one_app" {
  command = plan
  variables {
    services = {
      ledger = {
        executor_pools = { standard = {} }
        executors      = { post_entry = { pool = "standard" } }
        servers        = { rest = {} }
      }
    }
    apps = {
      channels = {
        executor_pools = { standard = { timeout_seconds = 600 } }
        executors      = { deliver_push = { pool = "standard" } }
        servers        = { rest = {} }
      }
    }
  }
  assert {
    condition     = module.service-bus-queue["channels-deliver_push"].queue_name == "channels-deliver-push"
    error_message = "an app command gets the queue {env}<app>-<command>"
  }
  assert {
    condition     = jsondecode(local.queue_names_json)["channels:deliver_push"] == "channels-deliver-push" && jsondecode(local.queue_names_json)["ledger:post_entry"] == "ledger-post-entry"
    error_message = "every deployable routes to every queue"
  }
  assert {
    condition     = module.service-identity["channels"].name == "channels-s"
    error_message = "an app runs as {env}<app>-s"
  }
  assert {
    condition     = azurerm_key_vault_key.service-signing["channels"].name == "channels-s-signing" && azurerm_key_vault_key.service-signing["ledger"].name == "ledger-s-signing"
    error_message = "every deployable has a signing key named after its identity"
  }
  assert {
    condition     = local.deployable_images["channels"] == "operations0000.azurecr.io/apps/channels:main" && local.deployable_images["ledger"] == "operations0000.azurecr.io/services/ledger:main"
    error_message = "apps and services build into their own repositories"
  }
  assert {
    condition     = !contains(keys(azurerm_cosmosdb_sql_container.service), "channels") && !contains(keys(azurerm_cosmosdb_sql_role_assignment.service-data), "channels") && !contains(keys(module.cache-containers), "channels")
    error_message = "an app owns no container, data role or storage container"
  }
  assert {
    condition     = alltrue([for deployable, roles in local.deployable_roles : !contains(concat(roles.host, roles.operations), "Key Vault Crypto User") && !contains(concat(roles.host, roles.operations), "Key Vault Reader")])
    error_message = "no deployable holds a key role on the resource group, where it would reach every key of every environment"
  }
  assert {
    condition     = azurerm_role_assignment.signing-key-signer["ledger"].scope == "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/prod/providers/Microsoft.KeyVault/vaults/p/keys/ledger-s-signing" && azurerm_role_assignment.signing-key-signer["ledger"].role_definition_name == "Key Vault Crypto User"
    error_message = "a deployable signs with its own key and holds sign on that key alone"
  }
  assert {
    condition     = toset(keys(azurerm_role_assignment.signing-key-signer)) == toset(["channels", "ledger"])
    error_message = "every deployable, app or service, signs with its own key"
  }
  assert {
    condition     = toset(keys(azurerm_role_assignment.signing-key-verifier)) == toset(["channels|ledger", "ledger|channels"])
    error_message = "every deployable reads every other deployable's public key, and nothing reads its own twice"
  }
  assert {
    condition     = azurerm_role_assignment.signing-key-verifier["ledger|channels"].scope == "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/prod/providers/Microsoft.KeyVault/vaults/p/keys/ledger-s-signing" && azurerm_role_assignment.signing-key-verifier["ledger|channels"].role_definition_name == "Key Vault Reader"
    error_message = "a verifier reads the signer's key, and cannot sign with it"
  }
  assert {
    condition     = output.signing_key_ids["ledger"] == azurerm_role_assignment.signing-key-signer["ledger"].scope
    error_message = "admin is given the key ids the deployables sign with"
  }
  assert {
    condition     = !contains(local.deployable_roles["channels"].host, "Storage Blob Data Contributor")
    error_message = "an app stores nothing"
  }
  assert {
    condition     = contains(keys(local.secret_env), "CONFIRMATION_TOKEN_SECRET")
    error_message = "every deployable reads the confirmation token secret"
  }
  assert {
    condition     = azurerm_key_vault_secret.confirmation-token-secret.name == "CONFIRMATION-TOKEN-SECRET"
    error_message = "production names the secret without a prefix"
  }
  assert {
    condition     = output.local_environment["COSMOS_ENDPOINT"] == "https://p.documents.azure.com:443/" && output.local_environment["AZURE_RESOURCE_GROUP"] == "production-0000" && output.local_environment["FEATURE_ENVIRONMENT"] == ""
    error_message = "m environment-settings exports the environment's Cosmos DB endpoint, resource group and feature environment"
  }
  assert {
    condition     = !contains(keys(output.local_environment), "REDIS_HOST") && !contains(keys(output.local_environment), "CLERK_JWKS_URL")
    error_message = "m environment-settings exports only what a process outside Container Apps needs"
  }
}

run "zero_services_zero_apps" {
  command = plan
  variables {
    services = {}
    apps     = {}
  }
  assert {
    condition     = length(module.service-identity) == 0 && local.queue_names_json == "{}"
    error_message = "zero services and zero apps plan nothing per deployable"
  }
  assert {
    condition     = length(azurerm_role_assignment.pull-request-checks-clerk-secret) == 0
    error_message = "the pull request identity is granted nothing in production"
  }
}

run "name_clash" {
  command = plan
  variables {
    services = { ledger = {} }
    apps     = { ledger = {} }
  }
  expect_failures = [var.apps]
}

run "feature_environment_keys" {
  command = plan
  variables {
    services = { ledger = {} }
    apps     = { channels = {} }
  }
  override_module {
    target = module.environment
    outputs = {
      settings = {
        resource_group_name = "feature-0000"
        feature_environment = "issue12"
        tokens = {
          clerk_jwks_url        = "https://feature.clerk.example.com/.well-known/jwks.json"
          clerk_publishable_key = "pk_test_REPLACE_ME"
        }
      }
    }
  }
  assert {
    condition     = endswith(azurerm_role_assignment.signing-key-signer["ledger"].scope, "/keys/issue12ledger-s-signing") && endswith(azurerm_role_assignment.signing-key-verifier["channels|ledger"].scope, "/keys/issue12channels-s-signing")
    error_message = "in a vault feature environments share, a deployable's key roles name its own environment's keys and no other's"
  }
}

run "demo_lets_the_checks_of_a_pull_request_read_its_clerk_key" {
  command = plan

  variables {
    services = {}
    apps     = {}
  }

  override_module {
    target = module.environment
    outputs = {
      settings = {
        resource_group_name = "feature-0000"
        feature_environment = "demo"
        tokens = {
          clerk_jwks_url        = "https://feature.clerk.example.com/.well-known/jwks.json"
          clerk_publishable_key = "pk_test_REPLACE_ME"
        }
      }
    }
  }

  assert {
    condition     = one(azurerm_role_assignment.pull-request-checks-clerk-secret).role_definition_name == "Key Vault Secrets User" && endswith(one(azurerm_role_assignment.pull-request-checks-clerk-secret).scope, "/secrets/CLERK-SECRET-KEY")
    error_message = "the pull request identity reads the Clerk key and no other secret of the vault"
  }
}

run "task_entities_are_exact_names" {
  command = plan
  variables {
    services = {
      ledger = {
        executor_pools = { standard = {} }
        executors      = { post_entry = { pool = "standard" } }
      }
    }
    apps = {
      channels = {
        executor_pools = { standard = {} }
        executors      = { deliver_push = { pool = "standard" } }
      }
    }
  }
  assert {
    condition     = jsonencode(output.task_entities.queues) == jsonencode(["channels-deliver-push", "ledger-post-entry"])
    error_message = "the clear target purges exactly the queues this environment's Terraform created"
  }
}

run "the_committed_configuration" {
  command = plan
  assert {
    condition     = length(local.deployables) > 0
    error_message = "the committed terraform.tfvars declares the deployables m doctor reads"
  }
  assert {
    condition     = alltrue([for container in azurerm_cosmosdb_sql_container.service : alltrue([for path in one(container.indexing_policy).excluded_path : path.path != "/\"_etag\"/?"])])
    error_message = "the container leaves the _etag exclusion to Cosmos DB, which adds it and which the provider never reads back, so declaring it is a change on every apply"
  }
}

run "an_executor_on_a_pool_its_service_does_not_have" {
  command = plan
  variables {
    services = {
      ledger = {
        executor_pools = { standard = {} }
        executors      = { post_entry = { pool = "slow" } }
      }
    }
  }
  expect_failures = [var.services]
}

run "a_component_the_configuration_does_not_know" {
  command = plan
  variables {
    services = { ledger = { executer_pools = { standard = {} } } }
  }
  expect_failures = [var.services]
}

run "a_listener_without_its_subscriptions" {
  command = plan
  variables {
    services = { ledger = {} }
    apps     = { channels = { listeners = { on_entry = {} } } }
  }
  expect_failures = [var.apps]
}

run "an_app_with_a_trigger" {
  command = plan
  variables {
    services = { ledger = {} }
    apps     = { channels = { triggers = { publish_event = { collection = "events" } } } }
  }
  expect_failures = [var.apps]
}

run "a_name_that_is_not_a_directory_name" {
  command = plan
  variables {
    services = { Ledger = {} }
  }
  expect_failures = [var.services]
}

run "services_assign_only_roles_the_ci_identity_may_assign" {
  command = plan
  variables {
    services = {
      ledger = {
        servers = { rest = {} }
      }
    }
    apps = {
      channels = {
        servers = { rest = {} }
      }
    }
  }
  assert {
    condition = alltrue(flatten([
      for roles in values(local.deployable_roles) : concat(
        [for role in roles.host : contains(module.permissions.deploy_assigned_roles.environment, role)],
        [for role in roles.operations : contains(module.permissions.deploy_assigned_roles.operations, role)],
      )
    ])) && alltrue([for role in concat(module.permissions.default_identity_roles.host, values(module.permissions.signing_key_roles)) : contains(module.permissions.deploy_assigned_roles.environment, role)]) && contains(module.permissions.deploy_assigned_roles.static_assets, azurerm_role_assignment.service-static-assets-reader["ledger"].role_definition_name)
    error_message = "every role services Terraform assigns is one the CI identity's Role Based Access Control Administrator condition admits"
  }
}

run "triggers_match_the_document_types_the_store_writes" {
  command = plan
  assert {
    condition     = module.cosmos-change-feed-trigger["notes-publish_event"].routing.document_type == "notes_events" && module.cosmos-change-feed-trigger["notes-submit_command"].routing.document_type == "notes_commands" && module.cosmos-change-feed-trigger["notes-publish_audit_event"].routing.document_type == "notes_audit"
    error_message = "a production trigger acts on <service>_<collection>, the documentType the outbox writes"
  }
}

run "a_trigger_parks_a_change_after_the_attempts_executors_and_listeners_get" {
  command = plan
  assert {
    condition     = module.cosmos-change-feed-trigger["notes-publish_event"].routing.max_delivery_attempts == 5 && jsondecode(local.change_feed_triggers_json)["notes:publish_event"].max_delivery_attempts == 5
    error_message = "a trigger's pool parks a change after five consecutive failed deliveries unless the trigger says otherwise"
  }
}

run "a_trigger_may_set_its_own_attempts" {
  command = plan
  variables {
    services = { notes = { triggers = { publish_event = { collection = "events", max_delivery_attempts = 9 } } } }
  }
  assert {
    condition     = module.cosmos-change-feed-trigger["notes-publish_event"].routing.max_delivery_attempts == 9
    error_message = "a trigger's max_delivery_attempts reaches its pool's routing"
  }
}

run "feature_triggers_match_their_environments_document_types" {
  command = plan
  override_module {
    target = module.environment
    outputs = {
      settings = {
        resource_group_name = "feature-0000"
        feature_environment = "issue12"
        tokens = {
          clerk_jwks_url        = "https://feature.clerk.example.com/.well-known/jwks.json"
          clerk_publishable_key = "pk_test_REPLACE_ME"
        }
      }
    }
  }
  assert {
    condition     = module.cosmos-change-feed-trigger["notes-publish_event"].routing.document_type == "issue12notes_events"
    error_message = "a feature environment's trigger acts on <env><service>_<collection>"
  }
}

run "deployables_reach_the_cache_over_tls" {
  command = plan
  assert {
    condition     = local.env_variables["REDIS_TLS"] == "true" && !contains(keys(local.env_variables), "REDIS_SSL")
    error_message = "the cache client reads REDIS_TLS, and Azure Cache for Redis serves only TLS on its SSL port"
  }
}
