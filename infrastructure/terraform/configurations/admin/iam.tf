module "permissions" {
  source = "../../modules/permissions"

  services = []
}

locals {
  admin_role_assignments = concat(
    [for role in module.permissions.admin_roles.host : {
      role  = role
      scope = local.resource_group_id
    }],
    [for role in module.permissions.admin_roles.operations : {
      role  = role
      scope = local.operations.operations_resource_group_id
    }],
  )

  backfill_role_assignments = concat(
    [for role in module.permissions.backfill_roles.host : {
      role  = role
      scope = local.resource_group_id
    }],
    [for role in module.permissions.backfill_roles.operations : {
      role  = role
      scope = local.operations.operations_resource_group_id
    }],
  )

  cosmos_database_scope = "${local.cosmos_account_id}/dbs/${local.services.cosmos_database_name}"

  admin_data_containers = {
    admin  = azurerm_cosmosdb_sql_container.admin.name
    leases = module.admin-audit-trigger.lease_container_name
  }

  job_operator_role_definition_id = local.operations.job_operator_role_definition_ids[local.is_production ? "production" : "feature"]

  backfill_operators = toset(lookup(var.backfill_operators, local.is_production ? "production" : local.feature_environment, []))
}

module "admin-identity" {
  source = "../../modules/managed-identity"

  name                = "${local.feature_environment}admin-s"
  resource_group_name = local.resource_group_name
  location            = var.preferred_region

  role_assignments = local.admin_role_assignments
}

module "admin-backfill-identity" {
  source = "../../modules/managed-identity"

  name                = "${local.feature_environment}admin-backfill"
  resource_group_name = local.resource_group_name
  location            = var.preferred_region

  role_assignments = local.backfill_role_assignments
}

resource "azurerm_role_assignment" "admin-impersonation-signer" {
  for_each = toset(var.impersonated_services)

  scope                = local.services.signing_key_ids[each.value]
  role_definition_name = module.permissions.signing_key_roles.sign
  principal_id         = module.admin-identity.principal_id
  principal_type       = "ServicePrincipal"
}

resource "azurerm_cosmosdb_sql_role_assignment" "admin-data" {
  for_each = local.admin_data_containers

  resource_group_name = local.resource_group_name
  account_name        = local.cosmos_account_name
  role_definition_id  = "${local.cosmos_account_id}/sqlRoleDefinitions/${module.permissions.cosmos_data_roles.contributor}"
  principal_id        = module.admin-identity.principal_id
  scope               = "${local.cosmos_database_scope}/colls/${each.value}"
}

resource "azurerm_cosmosdb_sql_role_assignment" "backfill-data" {
  resource_group_name = local.resource_group_name
  account_name        = local.cosmos_account_name
  role_definition_id  = "${local.cosmos_account_id}/sqlRoleDefinitions/${module.permissions.cosmos_data_roles.contributor}"
  principal_id        = module.admin-backfill-identity.principal_id
  scope               = local.cosmos_database_scope
}

removed {
  from = azurerm_role_definition.job-operator

  lifecycle {
    destroy = false
  }
}

removed {
  from = azurerm_role_assignment.admin-job-operator

  lifecycle {
    destroy = false
  }
}

resource "azurerm_role_assignment" "admin-jobs" {
  scope              = local.resource_group_id
  role_definition_id = local.job_operator_role_definition_id
  principal_id       = module.admin-identity.principal_id
  principal_type     = "ServicePrincipal"
}

resource "azurerm_role_assignment" "admin-log-reader" {
  for_each = toset(module.permissions.admin_roles.workspace)

  scope                = local.log_analytics_workspace_id
  role_definition_name = each.value
  principal_id         = module.admin-identity.principal_id
  principal_type       = "ServicePrincipal"
}

resource "azurerm_role_assignment" "backfill-operator-jobs" {
  for_each = local.backfill_operators

  scope              = module.admin-backfill-job.job_id
  role_definition_id = local.job_operator_role_definition_id
  principal_id       = each.value
}

resource "azurerm_role_assignment" "backfill-operator-logs" {
  for_each = local.backfill_operators

  scope                = local.log_analytics_workspace_id
  role_definition_name = "Log Analytics Reader"
  principal_id         = each.value
}

resource "azurerm_cosmosdb_sql_role_assignment" "backfill-operator-audit" {
  for_each = local.backfill_operators

  resource_group_name = local.resource_group_name
  account_name        = local.cosmos_account_name
  role_definition_id  = "${local.cosmos_account_id}/sqlRoleDefinitions/${module.permissions.cosmos_data_roles.contributor}"
  principal_id        = each.value
  scope               = "${local.cosmos_database_scope}/colls/${azurerm_cosmosdb_sql_container.admin.name}"
}

moved {
  from = azurerm_role_assignment.admin-log-reader
  to   = azurerm_role_assignment.admin-log-reader["Log Analytics Reader"]
}
