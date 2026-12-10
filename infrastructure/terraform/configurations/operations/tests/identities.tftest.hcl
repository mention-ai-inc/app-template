mock_provider "azurerm" {
  mock_data "azurerm_resource_group" {
    defaults = {
      id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/operations-0000"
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
    condition     = toset(module.github-actions-federation.subjects) == toset(["repo:mention-ai-inc/app-template:ref:refs/heads/main", "repo:mention-ai-inc/app-template:pull_request"])
    error_message = "the CI identity federates main and pull requests only"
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
    condition     = toset(module.github-actions-federation.subjects) == toset(["repo:example-owner@281985414/example-repo@1490814102:ref:refs/heads/main", "repo:example-owner@281985414/example-repo@1490814102:pull_request"])
    error_message = "the CI identity federates the subjects GitHub issues for the repository"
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
    condition     = strcontains(local.deploy_assignment_conditions["operations"], "@Request[Microsoft.Authorization/roleAssignments:RoleDefinitionId]") && strcontains(local.deploy_assignment_conditions["operations"], "@Resource[Microsoft.Authorization/roleAssignments:RoleDefinitionId]") && strcontains(local.deploy_assignment_conditions["operations"], data.azurerm_role_definition.deploy-assigned["AcrPull"].role_definition_id) && !strcontains(local.deploy_assignment_conditions["operations"], data.azurerm_role_definition.deploy-assigned["Storage Blob Data Reader"].role_definition_id)
    error_message = "the condition constrains both creating and deleting role assignments"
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
