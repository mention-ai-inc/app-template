variable "resource_group_name" {
  type        = string
  description = "Name of the resource group that holds the Cosmos DB account."
}

variable "cosmos_account_name" {
  type        = string
  description = "Name of the Cosmos DB account that holds the watched container."
}

variable "cosmos_database_name" {
  type        = string
  description = "Name of the Cosmos DB SQL database that holds the watched container."
}

variable "watched_container_name" {
  type        = string
  description = "Name of the container whose change feed the trigger reads."
}

variable "service_name" {
  type        = string
  description = "Name of the service that owns the trigger."
}

variable "trigger_name" {
  type        = string
  description = "Name of the trigger, which names its lease container and selects its handler within the trigger pool."
}

variable "feature_environment" {
  type        = string
  description = "The feature environment prefix the document store puts before the service's name in every documentType; empty in production."
}

variable "collection" {
  type        = string
  description = "The service-owned collection whose documents the trigger acts on, such as events. Every collection of a service shares one Cosmos container, so the trigger matches the documentType the store writes for it: <feature_environment><service_name>_<collection>."
}

variable "max_throughput" {
  type        = number
  description = "Autoscale ceiling for the lease container, in request units per second. Ignored on serverless accounts."
  default     = 1000
}

variable "provisioned_throughput" {
  type        = bool
  description = "Whether the account provisions throughput. Serverless accounts reject throughput settings, so feature environments leave this false."
  default     = false
}
