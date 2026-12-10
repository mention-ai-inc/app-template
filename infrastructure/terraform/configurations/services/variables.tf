# base
variable "operations_project_id" {
  type        = string
  description = "The ID of the project where project operations resources are held."
}

variable "preferred_region" {
  type        = string
  description = "The preferred region for the Project. This should be the same for all projects."
}

variable "preferred_zone" {
  type        = string
  description = "The preferred zone for production compute instances."
}

variable "feature_preferred_zone" {
  type        = string
  description = "The preferred zone for feature-environment compute instances. Kept separate from preferred_zone so capacity shortages can be avoided without moving production."
}

variable "github_repo" {
  type        = string
  description = "The URL of the GitHub repository."
}

# persistence
variable "feature_persistence_machine_type" {
  type        = string
  description = "Machine type for feature-environment Redis instances. Kept separate from production machine types so capacity shortages can be avoided without changing production."
}

variable "redis_machine_type" {
  type        = string
  description = "The machine type of the Redis instance."
}

variable "redis_disk_image" {
  type        = string
  description = "The disk image of the Redis instance."
  default     = "debian-cloud/debian-12"
}

variable "redis_max_memory" {
  type        = string
  description = "The maximum memory of the Redis instance."
}

variable "redis_disk_size_gb" {
  type        = number
  description = "The size of the persistent disk for Redis data."
  default     = 10
}

# api
variable "dns_managed_zone" {
  type        = string
  description = "The name of the DNS managed zone."
}

variable "domain_name" {
  type        = string
  description = "The domain name of the entire project."
}

variable "api_subdomain" {
  type        = string
  description = "The subdomain of the main domain at which the API is served."
}

variable "app_domain" {
  type        = string
  description = "The domain name of the frontend application."
}

# services
variable "services" {
  type        = any
  description = "A map of service names to the infrastructure settings for their components."

  validation {
    condition = alltrue([
      for name, entry in var.services :
      length(setsubtract(keys(entry), ["servers", "executor_pools", "executors", "listeners", "listener_pool", "jobs", "triggers", "trigger_pool", "firestore_indexes"])) == 0
    ])
    error_message = "A service entry may hold only servers, executor_pools, executors, listeners, listener_pool, jobs, triggers, trigger_pool and firestore_indexes."
  }

  validation {
    condition = alltrue(flatten([
      for name, entry in var.services : [
        for executor in values(lookup(entry, "executors", {})) :
        contains(keys(lookup(entry, "executor_pools", {})), lookup(executor, "pool", ""))
      ]
    ]))
    error_message = "Every executor of a service names, as its pool, one of that service's executor_pools."
  }
}

variable "apps" {
  type        = any
  description = "A map of backend app names (deployables under apps/ that own no aggregates and store nothing) to the infrastructure settings for their servers, pools, listeners, executors and jobs, shaped like a service's entry without triggers or firestore_indexes."
  default     = {}

  validation {
    condition = alltrue([
      for name, entry in var.apps :
      length(setsubtract(keys(entry), ["servers", "executor_pools", "executors", "listeners", "listener_pool", "jobs"])) == 0
    ])
    error_message = "An app entry may hold only servers, executor_pools, executors, listeners, listener_pool and jobs."
  }

  validation {
    condition = alltrue(flatten([
      for name, entry in var.apps : [
        for executor in values(lookup(entry, "executors", {})) :
        contains(keys(lookup(entry, "executor_pools", {})), lookup(executor, "pool", ""))
      ]
    ]))
    error_message = "Every executor of an app names, as its pool, one of that app's executor_pools."
  }

  validation {
    condition     = length(setintersection(keys(var.apps), keys(var.services))) == 0
    error_message = "A name is either a service or an app, never both."
  }
}

# events
variable "topics" {
  type        = map(map(string))
  description = "The list of Pub/Sub topics to be created. The map contains the topic ID and schema."
}

variable "audit_retention_days" {
  type        = number
  description = "Retention window for audit-log records in BigQuery (partition expiration) and the GCS archive (bucket retention, applied and locked in production only so feature environments stay destroyable)."
  default     = 2555
}

# config
variable "python_warnings" {
  type        = string
  description = "The Python warnings to be ignored."
}
