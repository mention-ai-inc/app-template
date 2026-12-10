variable "subscription_id" {
  type        = string
  description = "The ID of the Azure subscription every environment is created in."
}

variable "tenant_id" {
  type        = string
  description = "The ID of the Entra ID tenant the subscription belongs to."
}

variable "operations_resource_group_name" {
  type        = string
  description = "The name of the resource group where shared operations resources are held."
}

variable "preferred_region" {
  type        = string
  description = "The preferred region for the estate. This should be the same for all environments."
}

variable "github_repo" {
  type        = string
  description = "The name of the GitHub repository, in the form `owner/repo`."
}

variable "cosmos_max_throughput" {
  type        = number
  description = "Autoscale ceiling for the production Cosmos DB database, in request units per second. Feature environments run on a serverless account and ignore this."
  default     = 4000
}

variable "cosmos_lease_max_throughput" {
  type        = number
  description = "Autoscale ceiling for a change feed lease container, in request units per second."
  default     = 1000
}

variable "redis_sku_name" {
  type        = string
  description = "Service tier of the production cache."
  default     = "Standard"
}

variable "redis_family" {
  type        = string
  description = "Size family of the production cache."
  default     = "C"
}

variable "redis_capacity" {
  type        = number
  description = "Size within the family of the production cache."
  default     = 1
}

variable "feature_redis_sku_name" {
  type        = string
  description = "Service tier of feature-environment caches. Kept separate from the production tier so capacity shortages can be avoided without changing production."
  default     = "Basic"
}

variable "feature_redis_family" {
  type        = string
  description = "Size family of feature-environment caches."
  default     = "C"
}

variable "feature_redis_capacity" {
  type        = number
  description = "Size within the family of feature-environment caches."
  default     = 0
}

variable "domain_name" {
  type        = string
  description = "The domain name of the entire project."
}

variable "api_subdomain" {
  type        = string
  description = "The subdomain of the main domain under which the API is served. Container Apps managed ingress binds one hostname per app, so each service is served at <service>.<api_subdomain>.<domain_name>."
}

variable "app_domain" {
  type        = string
  description = "The domain name of the frontend application."
}

variable "services" {
  type        = any
  description = "A map of service names to the infrastructure settings for their components."

  validation {
    condition     = alltrue([for name, components in var.services : can(regex("^[a-z][a-z0-9_]*$", name))])
    error_message = "A service name is its directory name: lowercase letters, digits and underscores, starting with a letter."
  }

  validation {
    condition     = alltrue([for components in values(var.services) : can(keys(components)) && alltrue([for key in keys(components) : contains(["executor_pools", "executors", "listener_pool", "listeners", "jobs", "servers", "trigger_pool", "triggers"], key)])])
    error_message = "Each service is a map of components, and a component is one of executor_pools, executors, listener_pool, listeners, jobs, servers, trigger_pool, triggers."
  }

  validation {
    condition     = alltrue(flatten([for components in values(var.services) : [for executor in values(lookup(components, "executors", {})) : can(executor.pool) && contains(keys(lookup(components, "executor_pools", {})), try(executor.pool, ""))]]))
    error_message = "Every executor names a pool in its own executor_pools."
  }

  validation {
    condition     = alltrue(flatten([for components in values(var.services) : [for listener in values(lookup(components, "listeners", {})) : can(listener.subscriptions) && alltrue([for subscription in try(listener.subscriptions, []) : can(subscription.event_name) && can(subscription.source_service_name) && can(subscription.topic_name)])]]))
    error_message = "Every listener has subscriptions, each naming its event_name, source_service_name and topic_name."
  }

  validation {
    condition     = alltrue(flatten([for components in values(var.services) : [for trigger in values(lookup(components, "triggers", {})) : can(trigger.collection)]]))
    error_message = "Every trigger names the collection whose documents it reads from the change feed."
  }
}

variable "apps" {
  type        = any
  description = "A map of backend app names (directories under apps/ that own no aggregates and store nothing) to the infrastructure settings for their servers, pools, executors, listeners, and jobs. An app is shaped like a service but has no Cosmos DB container, storage containers, or change feed triggers of its own."
  default     = {}

  validation {
    condition     = alltrue([for name, components in var.apps : can(regex("^[a-z][a-z0-9_]*$", name))])
    error_message = "A backend app name is its directory name: lowercase letters, digits and underscores, starting with a letter."
  }

  validation {
    condition     = alltrue([for components in values(var.apps) : can(keys(components)) && alltrue([for key in keys(components) : contains(["executor_pools", "executors", "listener_pool", "listeners", "jobs", "servers"], key)])])
    error_message = "Each backend app is a map of components, and a component is one of executor_pools, executors, listener_pool, listeners, jobs, servers."
  }

  validation {
    condition     = alltrue(flatten([for components in values(var.apps) : [for executor in values(lookup(components, "executors", {})) : can(executor.pool) && contains(keys(lookup(components, "executor_pools", {})), try(executor.pool, ""))]]))
    error_message = "Every executor names a pool in its own executor_pools."
  }

  validation {
    condition     = alltrue(flatten([for components in values(var.apps) : [for listener in values(lookup(components, "listeners", {})) : can(listener.subscriptions) && alltrue([for subscription in try(listener.subscriptions, []) : can(subscription.event_name) && can(subscription.source_service_name) && can(subscription.topic_name)])]]))
    error_message = "Every listener has subscriptions, each naming its event_name, source_service_name and topic_name."
  }

  validation {
    condition     = length(setintersection(keys(var.apps), keys(var.services))) == 0
    error_message = "An app cannot share its name with a service: both would run as the same identity and route."
  }
}

variable "topics" {
  type        = map(map(string))
  description = "The list of Service Bus topics to be created. The map contains the topic name and whether it is archived."
}

variable "audit_retention_days" {
  type        = number
  description = "Retention window for the audit archive container, applied as a blob immutability policy and locked in production only so feature environments stay destroyable."
  default     = 2555
}

variable "python_warnings" {
  type        = string
  description = "The Python warnings to be ignored."
}
