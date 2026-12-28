module "permissions" {
  source = "../../modules/permissions"

  services = []
}

locals {
  graph_application_read_write_owned_by = "18a4783c-866b-4cc7-a460-3d5e5662c884"

  subscription_scope = "/subscriptions/${var.subscription_id}"

  environment_scopes = {
    production = azurerm_resource_group.production.id
    feature    = azurerm_resource_group.feature.id
  }

  engineer_environment_roles = {
    for pair in flatten([
      for environment, scope in local.environment_scopes : [
        for role in module.permissions.engineers_roles[environment] : [
          for object_id in module.permissions.engineers_object_ids : {
            key       = "${environment}-${role}-${object_id}"
            scope     = scope
            role      = role
            object_id = object_id
          }
        ]
      ]
    ]) : pair.key => pair
  }

  engineer_operations_roles = {
    for pair in flatten([
      for role in module.permissions.engineers_roles.operations : [
        for object_id in module.permissions.engineers_object_ids : {
          key       = "${role}-${object_id}"
          role      = role
          object_id = object_id
        }
      ]
    ]) : pair.key => pair
  }

  environment_key_vault_ids = {
    production = azurerm_key_vault.vault["production"].id
    feature    = azurerm_key_vault.vault["feature"].id
  }

  terraform_state_container_id = "${data.azurerm_resource_group.operations.id}/providers/Microsoft.Storage/storageAccounts/${var.operations_storage_account_name}tf/blobServices/default/containers/terraform-state"

  deploy_assigned_role_names = toset(flatten(values(module.permissions.deploy_assigned_roles)))

  deploy_assigned_role_guids = { for role, definition in data.azurerm_role_definition.deploy-assigned : role => basename(definition.role_definition_id) }

  deploy_assignable_role_ids = {
    production    = concat([for role in module.permissions.deploy_assigned_roles.environment : local.deploy_assigned_role_guids[role]], [azurerm_role_definition.job-operator["production"].role_definition_id])
    feature       = concat([for role in module.permissions.deploy_assigned_roles.environment : local.deploy_assigned_role_guids[role]], [azurerm_role_definition.job-operator["feature"].role_definition_id])
    operations    = [for role in module.permissions.deploy_assigned_roles.operations : local.deploy_assigned_role_guids[role]]
    static_assets = [for role in module.permissions.deploy_assigned_roles.static_assets : local.deploy_assigned_role_guids[role]]
  }

  deploy_assignment_conditions = {
    for scope, role_ids in local.deploy_assignable_role_ids : scope => join("\n", [
      "(",
      " (",
      "  !(ActionMatches{'Microsoft.Authorization/roleAssignments/write'})",
      " )",
      " OR",
      " (",
      "  @Request[Microsoft.Authorization/roleAssignments:RoleDefinitionId] ForAnyOfAnyValues:GuidEquals {${join(", ", sort(distinct(role_ids)))}}",
      " )",
      ")",
      "AND",
      "(",
      " (",
      "  !(ActionMatches{'Microsoft.Authorization/roleAssignments/delete'})",
      " )",
      " OR",
      " (",
      "  @Resource[Microsoft.Authorization/roleAssignments:RoleDefinitionId] ForAnyOfAnyValues:GuidEquals {${join(", ", sort(distinct(role_ids)))}}",
      " )",
      ")",
    ])
  }

  deploy_assignment_scopes = {
    production    = azurerm_resource_group.production.id
    feature       = azurerm_resource_group.feature.id
    operations    = data.azurerm_resource_group.operations.id
    static_assets = azurerm_storage_container.static-assets.id
  }

  github_actions_role_assignments = merge(
    { for pair in setproduct(keys(local.environment_scopes), module.permissions.github_actions_roles.host) : "${pair[0]}-${pair[1]}" => {
      role  = pair[1]
      scope = local.environment_scopes[pair[0]]
    } },
    { for pair in setproduct(keys(local.environment_key_vault_ids), module.permissions.github_actions_roles.vault) : "${pair[0]}-vault-${pair[1]}" => {
      role  = pair[1]
      scope = local.environment_key_vault_ids[pair[0]]
    } },
    { for role in module.permissions.github_actions_roles.operations : "operations-${role}" => {
      role  = role
      scope = data.azurerm_resource_group.operations.id
    } },
    { for role in module.permissions.github_actions_roles.dns_zone : "dns-zone-${role}" => {
      role  = role
      scope = azurerm_dns_zone.zone.id
    } },
    { for role in module.permissions.github_actions_roles.operations_vault : "operations-vault-${role}" => {
      role  = role
      scope = azurerm_key_vault.vault["operations"].id
    } },
    { for role in module.permissions.github_actions_roles.registry : "registry-${role}" => {
      role  = role
      scope = azurerm_container_registry.images.id
    } },
    { for role in module.permissions.github_actions_roles.terraform_state : "terraform-state-${role}" => {
      role  = role
      scope = local.terraform_state_container_id
    } },
    { for scope, id in local.deploy_assignment_scopes : "${scope}-Role Based Access Control Administrator" => {
      role      = "Role Based Access Control Administrator"
      scope     = id
      condition = local.deploy_assignment_conditions[scope]
    } },
  )

  terraform_role_assignments = merge(
    { for role in module.permissions.terraform_roles.subscription : "subscription-${role}" => {
      role  = role
      scope = local.subscription_scope
    } },
    { for pair in setproduct(keys(local.environment_key_vault_ids), module.permissions.terraform_roles.vault) : "${pair[0]}-vault-${pair[1]}" => {
      role  = pair[1]
      scope = local.environment_key_vault_ids[pair[0]]
    } },
    { for role in module.permissions.terraform_roles.terraform_state : "terraform-state-${role}" => {
      role  = role
      scope = local.terraform_state_container_id
    } },
  )
}

data "azurerm_role_definition" "deploy-assigned" {
  for_each = local.deploy_assigned_role_names

  name  = each.value
  scope = local.subscription_scope
}

resource "azurerm_role_definition" "job-operator" {
  for_each = local.environment_scopes

  name        = "acme-${each.key}-job-operator"
  scope       = each.value
  description = "Start container app jobs and read their executions. Reader cannot start a job."

  permissions {
    actions = [
      "Microsoft.App/jobs/read",
      "Microsoft.App/jobs/start/action",
      "Microsoft.App/jobs/executions/read",
    ]
  }

  assignable_scopes = [each.value]
}

resource "azurerm_role_assignment" "engineers-environment" {
  for_each = local.engineer_environment_roles

  scope                = each.value.scope
  role_definition_name = each.value.role
  principal_id         = each.value.object_id
  principal_type       = "User"
}

resource "azurerm_role_assignment" "engineers-operations" {
  for_each = local.engineer_operations_roles

  scope                = data.azurerm_resource_group.operations.id
  role_definition_name = each.value.role
  principal_id         = each.value.object_id
  principal_type       = "User"
}

resource "azurerm_cosmosdb_sql_role_assignment" "engineers-feature-data" {
  for_each = toset(module.permissions.engineers_object_ids)

  resource_group_name = azurerm_resource_group.feature.name
  account_name        = azurerm_cosmosdb_account.feature.name
  role_definition_id  = "${azurerm_cosmosdb_account.feature.id}/sqlRoleDefinitions/${module.permissions.cosmos_data_roles.contributor}"
  principal_id        = each.value
  scope               = azurerm_cosmosdb_account.feature.id
}

module "github-actions-federation" {
  source = "../../modules/github-federation"

  display_name = "Acme GitHub Actions CI"
  description  = "Federated identity GitHub Actions deploys with: services, admin, MCP and web Terraform, images, and feature environments, inside the production and feature resource groups."
  subjects = [
    "${var.github_subject_prefix}:ref:refs/heads/main",
  ]
  role_assignments = local.github_actions_role_assignments
}

module "pull-request-checks-federation" {
  source = "../../modules/github-federation"

  display_name = "Acme Pull Request Checks"
  description  = "Federated identity the checks of an open pull request read demo's stored data with. It changes nothing and reaches nothing in production."
  subjects = [
    "${var.github_subject_prefix}:pull_request",
  ]
  role_assignments = { for role in module.permissions.pull_request_checks_roles.feature : "feature-${role}" => {
    role  = role
    scope = azurerm_resource_group.feature.id
  } }
}

module "terraform-federation" {
  source = "../../modules/github-federation"

  display_name            = "Acme Terraform"
  description             = "Federated identity that applies operations Terraform, usable only from the protected operations GitHub environment."
  graph_application_roles = [local.graph_application_read_write_owned_by]
  subjects = [
    "${var.github_subject_prefix}:environment:operations",
  ]
  role_assignments = local.terraform_role_assignments
}

resource "azurerm_cosmosdb_sql_role_assignment" "github-actions-feature-data" {
  resource_group_name = azurerm_resource_group.feature.name
  account_name        = azurerm_cosmosdb_account.feature.name
  role_definition_id  = "${azurerm_cosmosdb_account.feature.id}/sqlRoleDefinitions/${module.permissions.cosmos_data_roles.contributor}"
  principal_id        = module.github-actions-federation.service_principal_object_id
  scope               = azurerm_cosmosdb_account.feature.id
}

resource "azurerm_cosmosdb_sql_role_assignment" "pull-request-checks-feature-data-reader" {
  resource_group_name = azurerm_resource_group.feature.name
  account_name        = azurerm_cosmosdb_account.feature.name
  role_definition_id  = "${azurerm_cosmosdb_account.feature.id}/sqlRoleDefinitions/${module.permissions.cosmos_data_roles.reader}"
  principal_id        = module.pull-request-checks-federation.service_principal_object_id
  scope               = azurerm_cosmosdb_account.feature.id
}

output "github_actions_client_id" {
  value = module.github-actions-federation.client_id
}

output "github_actions_service_principal_object_id" {
  value = module.github-actions-federation.service_principal_object_id
}

output "pull_request_client_id" {
  value = module.pull-request-checks-federation.client_id
}

output "pull_request_service_principal_object_id" {
  value = module.pull-request-checks-federation.service_principal_object_id
}

output "terraform_client_id" {
  value = module.terraform-federation.client_id
}

output "terraform_service_principal_object_id" {
  value = module.terraform-federation.service_principal_object_id
}

output "job_operator_role_definition_ids" {
  description = "Resource ids of the custom roles that start container app jobs and read their executions, one per environment resource group and assignable only inside it."
  value       = { for environment, definition in azurerm_role_definition.job-operator : environment => definition.role_definition_resource_id }
}
