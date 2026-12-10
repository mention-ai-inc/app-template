# base
variable "organization_id" {
  type        = string
  description = "The ID of the GCP organization in which the Project will be created."
}

variable "folder_id" {
  type        = string
  description = "The ID of the GCP folder in which the Project will be created."
}

variable "billing_account_id" {
  type        = string
  description = "The ID of the GCP billing account associated with the Project. This should be the same for all projects."
}

variable "operations_project_id" {
  type        = string
  description = "The ID of the Project in which the project operations resources will be created."
}

variable "operations_project_number" {
  type        = string
  description = "The number of the Project in which the project operations resources will be created."
}

variable "github_repo" {
  type        = string
  description = "The name of the GitHub repository to connect service accounts to. Provided in the form `owner/repo`."
}

variable "project_deletion_policy" {
  type        = string
  default     = "PREVENT"
  description = "Whether terraform destroy may delete the production and feature projects: DELETE or PREVENT. Only m destroy-operations sets DELETE."
}

variable "gcp_services" {
  type        = list(string)
  description = "The list of GCP services enabled in the Project. This should be the same for all projects."
}

variable "preferred_region" {
  type        = string
  description = "Region in which to deploy resources in the operations project."
}

# networking
variable "compute_instances_ip_cidr_range" {
  type        = string
  description = "The IP CIDR range to use for Compute instances."
}


variable "existing_provider_issued_secrets" {
  type        = list(string)
  description = "Provider-issued secrets that were created by hand before secrets.tf declared them, as \"<operations|feature|production>/<NAME>\". The next apply imports each one instead of failing to create it; empty the list once that apply has run."
  default     = []
}
