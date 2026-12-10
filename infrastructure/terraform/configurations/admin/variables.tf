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

variable "domain_name" {
  type        = string
  description = "The domain name of the entire project."
}

variable "admin_subdomain" {
  type        = string
  description = "The subdomain at which the admin API is served."
}

variable "admin_ip_allowlist" {
  type = list(object({
    name             = string
    ip_address_range = string
  }))
  description = "Address ranges permitted to reach the admin ingress, narrowing who can even attempt a login. The gate that matters is the container app's built-in auth, which terminates Entra sign-in and hands the app an X-MS-CLIENT-PRINCIPAL header; leaving this empty admits every address to the login page and none past it."
  default     = []
}

variable "python_warnings" {
  type        = string
  description = "Value for the PYTHONWARNINGS environment variable."
}

variable "impersonated_services" {
  type        = list(string)
  description = "Services whose identity admin signs impersonation tokens as (`calling_service` in internal/admin/admin/seed/auth.py). Admin holds sign on exactly these services' keys and on no other key."
}

variable "backfill_operators" {
  type        = map(list(string))
  description = "Directory object ids of the people who run backfills with `m admin`, by environment: `production`, or a feature environment's name. Each may start that environment's backfill job and no other job, read its Log Analytics workspace, and write admin's Cosmos DB container, where `m admin` records the launch it audits. The backfill itself runs as `{env}admin-backfill`, never as the operator."
  default     = {}
}
