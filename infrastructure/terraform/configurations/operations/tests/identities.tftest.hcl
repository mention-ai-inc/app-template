mock_provider "azurerm" {
  mock_data "azurerm_resource_group" {
    defaults = {
      id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/operations-0000"
    }
  }
  mock_data "azurerm_role_definition" {
    defaults = {
      role_definition_id = "/subscriptions/00000000-0000-0000-0000-000000000000/providers/Microsoft.Authorization/roleDefinitions/7f951dda-4ed3-4680-a7ca-43fe172d538d"
    }
  }
}
mock_provider "azuread" {
  mock_resource "azuread_application" {
    defaults = {
      id        = "/applications/00000000-0000-0000-0000-0000000000a1"
      client_id = "00000000-0000-0000-0000-0000000000a2"
    }
  }
  mock_resource "azuread_service_principal" {
    defaults = {
      object_id = "00000000-0000-0000-0000-0000000000a3"
    }
  }
}

override_resource {
  target          = azurerm_role_definition.job-operator["production"]
  override_during = plan
  values = {
    role_definition_id = "5c1d5b8e-4b9a-4f4e-9c55-0b0b6c1e2f3a"
  }
}

override_resource {
  target          = azurerm_role_definition.job-operator["feature"]
  override_during = plan
  values = {
    role_definition_id = "6d2e6c9f-5cab-405f-8d66-1c1c7d2f3a4b"
  }
}

override_resource {
  target          = azurerm_dns_zone.zone
  override_during = plan
  values = {
    id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/operations-0000/providers/Microsoft.Network/dnsZones/acme.example.com"
  }
}

override_resource {
  target          = azurerm_container_registry.images
  override_during = plan
  values = {
    id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/operations-0000/providers/Microsoft.ContainerRegistry/registries/operations0000"
  }
}

override_resource {
  target          = azurerm_key_vault.vault["production"]
  override_during = plan
  values = {
    id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/production-0000/providers/Microsoft.KeyVault/vaults/production-0000-kv"
  }
}

override_resource {
  target          = azurerm_key_vault.vault["feature"]
  override_during = plan
  values = {
    id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/feature-0000/providers/Microsoft.KeyVault/vaults/feature-0000-kv"
  }
}

override_resource {
  target          = azurerm_key_vault.vault["operations"]
  override_during = plan
  values = {
    id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/operations-0000/providers/Microsoft.KeyVault/vaults/operations-0000-kv"
  }
}

override_resource {
  target          = azurerm_resource_group.production
  override_during = plan
  values = {
    id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/production-0000"
  }
}

override_resource {
  target          = azurerm_resource_group.feature
  override_during = plan
  values = {
    id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/feature-0000"
  }
}

override_resource {
  target          = azurerm_cosmosdb_account.feature
  override_during = plan
  values = {
    id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/feature-0000/providers/Microsoft.DocumentDB/databaseAccounts/feature-0000"
  }
}

override_resource {
  target          = azurerm_storage_container.static-assets
  override_during = plan
  values = {
    id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/operations-0000/providers/Microsoft.Storage/storageAccounts/operations0000/blobServices/default/containers/static-assets"
  }
}

run "the_ci_identity_holds_nothing_at_subscription_scope" {
  command = plan
  assert {
    condition     = alltrue([for assignment in values(local.github_actions_role_assignments) : assignment.scope != local.subscription_scope])
    error_message = "the CI identity holds no role on the subscription"
  }
  assert {
    condition     = alltrue([for assignment in values(local.github_actions_role_assignments) : !contains(["Owner", "User Access Administrator"], assignment.role)])
    error_message = "the CI identity holds neither Owner nor User Access Administrator anywhere"
  }
  assert {
    condition     = alltrue([for assignment in values(local.github_actions_role_assignments) : assignment.role != "Role Based Access Control Administrator" || assignment.condition != null])
    error_message = "every Role Based Access Control Administrator the CI identity holds carries a condition"
  }
  assert {
    condition     = toset([for key, assignment in local.github_actions_role_assignments : key if assignment.role == "Role Based Access Control Administrator"]) == toset(["production-Role Based Access Control Administrator", "feature-Role Based Access Control Administrator", "operations-Role Based Access Control Administrator", "static_assets-Role Based Access Control Administrator"])
    error_message = "the CI identity administers role assignments in the environment groups, the operations group and the static-assets container only"
  }
  assert {
    condition     = local.github_actions_role_assignments["registry-AcrPush"].scope == "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/operations-0000/providers/Microsoft.ContainerRegistry/registries/operations0000"
    error_message = "the CI identity pushes images to the registry alone"
  }
  assert {
    condition     = local.github_actions_role_assignments["operations-Reader"].scope == "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/operations-0000" && !contains([for key, assignment in local.github_actions_role_assignments : assignment.role if assignment.scope == "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/operations-0000"], "Contributor")
    error_message = "the CI identity only reads the operations group"
  }
  assert {
    condition     = local.github_actions_role_assignments["terraform-state-Storage Blob Data Contributor"].scope == "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/operations-0000/providers/Microsoft.Storage/storageAccounts/operations0000tf/blobServices/default/containers/terraform-state"
    error_message = "the CI identity reaches the Terraform state container and nothing else in the state account"
  }
  assert {
    condition     = toset(module.github-actions-federation.subjects) == toset(["repo:mention-ai-inc/app-template:ref:refs/heads/main"])
    error_message = "the CI identity federates main only"
  }
}

run "the_checks_of_a_pull_request_only_read_the_feature_group" {
  command = plan

  assert {
    condition     = toset(module.pull-request-checks-federation.subjects) == toset(["repo:mention-ai-inc/app-template:pull_request"])
    error_message = "the pull request identity federates pull requests only"
  }

  assert {
    condition     = module.permissions.pull_request_checks_roles == { feature = ["Reader"], clerk_secret = "Key Vault Secrets User" }
    error_message = "the pull request identity holds Reader on the feature group and nothing that changes it"
  }

  assert {
    condition     = endswith(azurerm_cosmosdb_sql_role_assignment.pull-request-checks-feature-data-reader.role_definition_id, "/sqlRoleDefinitions/00000000-0000-0000-0000-000000000001") && azurerm_cosmosdb_sql_role_assignment.pull-request-checks-feature-data-reader.account_name == azurerm_cosmosdb_account.feature.name
    error_message = "the pull request identity reads the feature Cosmos DB account's data and writes none"
  }
}

run "the_terraform_identity_is_reachable_only_from_the_operations_environment" {
  command = plan
  assert {
    condition     = toset(module.terraform-federation.subjects) == toset(["repo:mention-ai-inc/app-template:environment:operations"])
    error_message = "the Terraform identity federates the operations GitHub environment alone"
  }
  assert {
    condition     = local.terraform_role_assignments["subscription-Owner"].scope == local.subscription_scope
    error_message = "the Terraform identity holds Owner on the subscription"
  }
  assert {
    condition     = local.terraform_role_assignments["production-vault-Key Vault Secrets Officer"].scope == "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/production-0000/providers/Microsoft.KeyVault/vaults/production-0000-kv" && local.terraform_role_assignments["terraform-state-Storage Blob Data Contributor"].scope == local.terraform_state_container_id
    error_message = "the Terraform identity holds the data roles operations Terraform needs that Owner does not imply"
  }
}

run "an_immutable_subject_prefix_is_what_both_identities_federate" {
  command = plan

  variables {
    github_subject_prefix = "repo:example-owner@281985414/example-repo@1490814102"
  }

  assert {
    condition     = toset(module.github-actions-federation.subjects) == toset(["repo:example-owner@281985414/example-repo@1490814102:ref:refs/heads/main"]) && toset(module.pull-request-checks-federation.subjects) == toset(["repo:example-owner@281985414/example-repo@1490814102:pull_request"])
    error_message = "the CI and pull request identities federate the subjects GitHub issues for the repository"
  }
  assert {
    condition     = toset(module.terraform-federation.subjects) == toset(["repo:example-owner@281985414/example-repo@1490814102:environment:operations"])
    error_message = "the Terraform identity federates the operations environment under the same prefix"
  }
}

run "a_prefix_that_is_not_one_repository_is_refused" {
  command = plan

  variables {
    github_subject_prefix = "repo:example-owner/*"
  }

  expect_failures = [var.github_subject_prefix]
}

run "the_ci_identity_may_assign_only_what_the_deploy_configurations_assign" {
  command = plan
  assert {
    condition     = !contains(module.permissions.deploy_assigned_roles.environment, "Owner") && !contains(module.permissions.deploy_assigned_roles.environment, "User Access Administrator") && !contains(module.permissions.deploy_assigned_roles.environment, "Role Based Access Control Administrator") && !contains(module.permissions.deploy_assigned_roles.environment, "Contributor")
    error_message = "the CI identity cannot grant a role that administers access or changes resources"
  }
  assert {
    condition     = toset(module.permissions.deploy_assigned_roles.operations) == toset(["AcrPull", "Key Vault Secrets User"]) && toset(module.permissions.deploy_assigned_roles.static_assets) == toset(["Storage Blob Data Reader"])
    error_message = "on the operations group the CI identity may grant AcrPull and Key Vault Secrets User only, and Storage Blob Data Reader on the static-assets container"
  }
  assert {
    condition     = strcontains(local.deploy_assignment_conditions["operations"], "@Request[Microsoft.Authorization/roleAssignments:RoleDefinitionId]") && strcontains(local.deploy_assignment_conditions["operations"], "@Resource[Microsoft.Authorization/roleAssignments:RoleDefinitionId]")
    error_message = "the condition constrains both creating and deleting role assignments"
  }
  assert {
    condition = alltrue(flatten([
      for condition in values(local.deploy_assignment_conditions) : [
        for match in regexall("GuidEquals \\{([^}]*)\\}", condition) : [
          for role_id in split(", ", match[0]) : can(regex("^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", role_id))
        ]
      ]
    ]))
    error_message = "GuidEquals compares bare role definition GUIDs, never the ARM ids a role definition looked up by name returns"
  }
  assert {
    condition     = strcontains(local.deploy_assignment_conditions["production"], "7f951dda-4ed3-4680-a7ca-43fe172d538d") && strcontains(local.deploy_assignment_conditions["production"], "5c1d5b8e-4b9a-4f4e-9c55-0b0b6c1e2f3a")
    error_message = "the environment groups' conditions name the deploy-assigned roles and the job-operator role"
  }
}

run "every_entra_application_is_named_for_the_product" {
  command = plan
  assert {
    condition     = module.github-actions-federation.display_name == "Acme GitHub Actions CI" && module.terraform-federation.display_name == "Acme Terraform"
    error_message = "the CI and Terraform applications carry the product's name, so two products in one tenant are told apart"
  }
  assert {
    condition     = azuread_application.admin["production"].display_name == "Acme Admin" && azuread_application.admin["feature"].display_name == "Acme Admin (feature)"
    error_message = "the admin applications carry the product's name"
  }
}

run "admin_entra_applications_live_in_operations" {
  command = plan
  assert {
    condition     = toset(keys(azuread_application.admin)) == toset(["production", "feature"])
    error_message = "operations owns one admin application for production and one every feature environment shares"
  }
  assert {
    condition     = azuread_application.admin["production"].web[0].redirect_uris == toset(["https://admin.acme.example.com/auth/callback"]) && azuread_application.admin["feature"].web[0].redirect_uris == toset(["https://demoadmin.acme.example.com/auth/callback"])
    error_message = "each admin application redirects to the admin hosts of its environments"
  }
  assert {
    condition     = azurerm_key_vault_secret.admin-auth-client-secret["feature"].name == "ADMIN-ENTRA-CLIENT-SECRET"
    error_message = "the admin sign-in secret is written into each environment group's vault"
  }
}

run "container_app_environments_declare_the_profile_azure_adds" {
  command = plan
  assert {
    condition     = [for profile in azurerm_container_app_environment.production.workload_profile : { name = profile.name, type = profile.workload_profile_type }] == [{ name = "Consumption", type = "Consumption" }] && [for profile in azurerm_container_app_environment.feature.workload_profile : { name = profile.name, type = profile.workload_profile_type }] == [{ name = "Consumption", type = "Consumption" }]
    error_message = "both environments declare the Consumption profile Azure adds to them, so no apply removes it"
  }
}
