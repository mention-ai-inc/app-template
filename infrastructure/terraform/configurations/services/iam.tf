module "permissions" {
  source = "../../modules/permissions"

  services = keys(var.services)
}

locals {
  deployable_roles = merge(
    {
      for service in keys(var.services) : service => {
        host       = lookup(module.permissions.service_roles.host, service, [])
        operations = lookup(module.permissions.service_roles.operations, service, [])
      }
    },
    { for app in keys(var.apps) : app => module.permissions.app_roles },
  )
}

module "service-identity" {
  source   = "../../modules/managed-identity"
  for_each = toset(keys(local.deployables))

  name                = "${local.feature_environment}${each.value}-s"
  resource_group_name = local.resource_group_name
  location            = var.preferred_region

  role_assignments = concat(
    [for role in local.deployable_roles[each.value].host : {
      role  = role
      scope = local.resource_group_id
    }],
    [for role in local.deployable_roles[each.value].operations : {
      role  = role
      scope = local.operations.operations_resource_group_id
    }],
  )
}

resource "azurerm_cosmosdb_sql_role_assignment" "service-data" {
  for_each = toset(keys(var.services))

  resource_group_name = local.resource_group_name
  account_name        = local.cosmos_account_name
  role_definition_id  = "${local.cosmos_account_id}/sqlRoleDefinitions/${module.permissions.cosmos_data_roles.contributor}"
  principal_id        = module.service-identity[each.value].principal_id
  scope               = "${local.cosmos_account_id}/dbs/${azurerm_cosmosdb_sql_database.services.name}"
}

module "default-identity" {
  source = "../../modules/managed-identity"

  name                = "${local.feature_environment}default"
  resource_group_name = local.resource_group_name
  location            = var.preferred_region

  role_assignments = concat(
    [for role in module.permissions.default_identity_roles.host : {
      role  = role
      scope = local.resource_group_id
    }],
    [for role in module.permissions.default_identity_roles.operations : {
      role  = role
      scope = local.operations.operations_resource_group_id
    }],
  )
}

resource "azurerm_key_vault_key" "service-signing" {
  for_each = toset(keys(local.deployables))

  name         = "${module.service-identity[each.value].name}-signing"
  key_vault_id = local.key_vault_id
  key_type     = "RSA"
  key_size     = 2048
  key_opts     = ["sign", "verify"]
}

locals {
  signing_key_ids = {
    for deployable in keys(local.deployables) : deployable => "${local.key_vault_id}/keys/${azurerm_key_vault_key.service-signing[deployable].name}"
  }
  signing_key_verifiers = {
    for pair in setproduct(keys(local.deployables), keys(local.deployables)) : "${pair[0]}|${pair[1]}" => {
      signer   = pair[0]
      verifier = pair[1]
    } if pair[0] != pair[1]
  }
}

resource "azurerm_role_assignment" "signing-key-signer" {
  for_each = toset(keys(local.deployables))

  scope                = local.signing_key_ids[each.value]
  role_definition_name = module.permissions.signing_key_roles.sign
  principal_id         = module.service-identity[each.value].principal_id
  principal_type       = "ServicePrincipal"
}

resource "azurerm_role_assignment" "signing-key-verifier" {
  for_each = local.signing_key_verifiers

  scope                = local.signing_key_ids[each.value.signer]
  role_definition_name = module.permissions.signing_key_roles.verify
  principal_id         = module.service-identity[each.value.verifier].principal_id
  principal_type       = "ServicePrincipal"
}

resource "azurerm_role_assignment" "pull-request-checks-clerk-secret" {
  count = local.feature_environment == "demo" ? 1 : 0

  scope                = "${local.key_vault_id}/secrets/CLERK-SECRET-KEY"
  role_definition_name = module.permissions.pull_request_checks_roles.clerk_secret
  principal_id         = local.operations.pull_request_service_principal_object_id
  principal_type       = "ServicePrincipal"
}
