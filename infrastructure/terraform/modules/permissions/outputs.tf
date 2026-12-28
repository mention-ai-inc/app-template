output "engineers_members" {
  description = "Sign-in addresses of the engineers, used where an application needs a human-readable allowlist."
  value       = local.engineers.members
}

output "engineers_object_ids" {
  description = "Directory object IDs of the engineers. Azure role assignments address principals by object ID rather than by address, so these are what a role assignment grants to."
  value       = local.engineers.object_ids
}

output "engineers_roles" {
  value = {
    production = local.engineers.roles.host,
    feature    = concat(local.engineers.roles.host, local.engineers.roles.feature_only)
    operations = local.engineers.roles.operations
  }
}

output "service_roles" {
  value = {
    host = {
      for service in var.services : service => concat(local.services.common_roles.host, lookup(local.services.individual_roles, service, { host = [] }).host)
    },
    operations = {
      for service in var.services : service => concat(local.services.common_roles.operations, lookup(local.services.individual_roles, service, { operations = [] }).operations)
    }
  }
}

output "app_roles" {
  description = "Roles every backend app's identity holds. An app stores nothing, so it has no Cosmos DB data role and no storage role. Its signing roles are granted per key, as `signing_key_roles` describes."
  value = {
    host       = local.apps.roles.host
    operations = local.apps.roles.operations
  }
}

output "admin_roles" {
  description = "Roles the admin API's identity `{env}admin-s` holds: `host` on its environment's resource group, `operations` on the operations resource group, `workspace` on its environment's Log Analytics workspace. Its Cosmos DB data role and job-operator role are granted separately."
  value       = local.admin.roles
}

output "backfill_roles" {
  description = "Roles the backfill job's identity `{env}admin-backfill` holds besides its Cosmos DB data role: `host` and `operations` to pull its image and resolve the secrets the job references, `job` on its own job to read the execution it runs and who started it."
  value       = local.backfill.roles
}

output "mcp_roles" {
  description = "Roles the MCP server's identity holds."
  value       = local.mcp.roles
}

output "default_identity_roles" {
  description = "Roles the environment's `{env}default` identity holds."
  value       = local.default_identity.roles
}

output "pull_request_checks_roles" {
  description = "Roles the identity of an open pull request's checks holds: `feature` on the feature resource group, and `clerk_secret` on the feature vault's Clerk key alone, which demo's services configuration assigns because the key is added by hand after operations is applied. Its Cosmos DB data role is granted separately."
  value       = local.pull_request_checks.roles
}

output "github_actions_roles" {
  description = "Roles the GitHub Actions CI identity holds: `host` on the production and feature resource groups, `vault` on their key vaults, `operations` on the operations resource group, `operations_vault` on the operations key vault, `dns_zone` on the DNS zone, `registry` on the container registry and `terraform_state` on the Terraform state container. It also holds Role Based Access Control Administrator, conditioned to `deploy_assigned_roles`."
  value       = local.github_actions.roles
}

output "terraform_roles" {
  description = "Roles the Terraform identity, which applies operations Terraform through the `operations` GitHub environment, holds: `subscription` on the subscription, `vault` on the production and feature key vaults and `terraform_state` on the Terraform state container."
  value       = local.terraform.roles
}

output "deploy_assigned_roles" {
  description = "Every built-in role the deploy configurations (services, admin, mcp) assign, by the scope they assign it at: `environment` inside the production or feature resource group, `operations` on the operations resource group, `static_assets` on the static-assets container. The CI identity may assign these roles and no other."
  value = {
    environment = sort(distinct(concat(
      local.services.common_roles.host,
      flatten([for roles in values(local.services.individual_roles) : lookup(roles, "host", [])]),
      local.apps.roles.host,
      local.admin.roles.host,
      local.admin.roles.workspace,
      local.backfill.roles.host,
      local.mcp.roles.host,
      local.default_identity.roles.host,
      local.storage_container_roles,
      values(local.signing_key_roles),
    )))
    operations = sort(distinct(concat(
      local.services.common_roles.operations,
      flatten([for roles in values(local.services.individual_roles) : lookup(roles, "operations", [])]),
      local.apps.roles.operations,
      local.admin.roles.operations,
      local.backfill.roles.operations,
      local.mcp.roles.operations,
      local.default_identity.roles.operations,
    )))
    static_assets = local.static_assets_roles
  }
}

output "signing_key_roles" {
  description = "Roles granted on a single Key Vault key, never on the vault or the resource group: `sign` to the deployable the key belongs to (and to admin on the keys it impersonates with), `verify` to every other deployable of the same environment, which reads the public key and can sign with nothing."
  value       = local.signing_key_roles
}

output "cosmos_data_roles" {
  description = "Cosmos DB built-in data-plane role definition IDs. Data access is not granted by an Azure RBAC role assignment, so these are used with azurerm_cosmosdb_sql_role_assignment instead."
  value       = local.cosmos_data_roles
}
