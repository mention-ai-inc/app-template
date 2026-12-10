output "api_url" {
  description = "Base URL of the API. One Front Door endpoint fronts every service, routing /rest/<service>/* to that service's Container App, so the URL shape main's web, mobile, and MCP clients build is unchanged."
  value       = module.front-door.api_url
}

output "api_fqdn" {
  description = "Hostname of the API."
  value       = module.front-door.api_fqdn
}

output "front_door_endpoint_host_name" {
  description = "Front Door's own endpoint hostname, which serves the same routes before the custom domain finishes validating."
  value       = module.front-door.endpoint_host_name
}

output "redis_hostname" {
  description = "Hostname of the cache."
  value       = module.redis.hostname
}

output "redis_ssl_port" {
  description = "TLS port of the cache."
  value       = module.redis.ssl_port
}

output "redis_password_secret_id" {
  description = "Versionless Key Vault URI of the cache's access key."
  value       = azurerm_key_vault_secret.redis-password.versionless_id
}

output "confirmation_token_secret_id" {
  description = "Versionless Key Vault URI of the secret every deployable that serves API routes signs and checks confirmation tokens with."
  value       = azurerm_key_vault_secret.confirmation-token-secret.versionless_id
}

output "cosmos_database_name" {
  description = "Name of the Cosmos DB SQL database that holds every service's container in this environment."
  value       = azurerm_cosmosdb_sql_database.services.name
}

output "local_environment" {
  description = "The nonsecret settings a process outside Container Apps needs to reach this environment's resource group, Cosmos DB database, Service Bus namespace, blob storage and Key Vault as a deployable would; `m environment-settings` exports them."
  value = {
    for name, value in local.env_variables : name => value
    if contains(["FEATURE_ENVIRONMENT", "AZURE_SUBSCRIPTION_ID", "AZURE_RESOURCE_GROUP", "AZURE_REGION", "AZURE_KEY_VAULT_URI", "COSMOS_ENDPOINT", "COSMOS_DATABASE", "SERVICE_BUS_NAMESPACE", "BLOB_ACCOUNT_URL"], name)
  }
}

output "service_identity_ids" {
  description = "Resource IDs of the per-deployable user-assigned managed identities, keyed by service or app name."
  value       = { for service, identity in module.service-identity : service => identity.id }
}

output "signing_key_ids" {
  description = "Resource IDs of the per-deployable signing keys, keyed by service or app name. A role assignment scoped to one of these grants on that key alone, which is how admin is given sign on the keys it impersonates with."
  value       = local.signing_key_ids
}

output "service_identity_principal_ids" {
  description = "Object IDs of the per-deployable user-assigned managed identities, keyed by service or app name."
  value       = { for service, identity in module.service-identity : service => identity.principal_id }
}

output "task_entities" {
  description = "Exact names of this environment's Service Bus task queues and of the topic subscriptions its listeners and archives drain. `m clear-feature-environment` purges these and nothing else: feature environments share one namespace, and a name prefix such as issue1 also matches issue12's entities."
  value = {
    queues = sort(values(local.queue_names))
    subscriptions = concat(
      flatten([for key in sort(keys(module.service-bus-listener-subscription)) : module.service-bus-listener-subscription[key].subscriptions]),
      [for key in sort(keys(module.service-bus-topics)) : {
        topic_name        = module.service-bus-topics[key].topic_name
        subscription_name = module.service-bus-topics[key].archive_subscription_name
      } if module.service-bus-topics[key].archive_subscription_name != ""],
    )
  }
}

output "deployable_components" {
  description = "Everything `m deploy-<service>` and `m deploy-<app>` ship, keyed by \"<service or app>-<component type>-<component name>\" with hyphens throughout. Each entry names the Container Apps resource, whether it is a service or a job, and the console script that is its entrypoint. The field is called cloud_run_name because the CLI on main reads it by that name on every cloud."
  value = merge(
    { for key, config in local.servers : "${config.service_name}-server-${replace(config.server_name, "_", "-")}" => {
      cloud_run_name = module.container-app-server[key].container_app_name
      command        = "run-server-${replace(config.server_name, "_", "-")}"
      kind           = "service"
    } },
    { for key, config in local.pools : "${config.service_name}-pool-${replace(config.pool_name, "_", "-")}" => {
      cloud_run_name = module.container-app-pool[key].container_app_name
      command        = "run-pool-${config.component_type}s"
      kind           = "service"
    } },
    { for key, config in local.jobs : "${config.service_name}-job-${replace(config.job_name, "_", "-")}" => {
      cloud_run_name = module.container-app-job[key].job_name
      command        = "run-job-${replace(config.job_name, "_", "-")}"
      kind           = "job"
    } },
  )
}
