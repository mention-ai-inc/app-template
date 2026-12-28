variable "role_name" {
  type        = string
  description = "Name of the role GitHub Actions assumes."
}

variable "oidc_provider_arn" {
  type        = string
  description = "ARN of the account's GitHub OIDC provider."
}

variable "oidc_provider_host" {
  type        = string
  description = "Host of the OIDC issuer, which prefixes the subject and audience claims in the trust policy."
  default     = "token.actions.githubusercontent.com"
}

variable "subject_prefix" {
  type        = string
  description = "The prefix of the sub claim GitHub issues for the repository allowed to assume the role: repo:<owner>/<repo>, or repo:<owner>@<owner id>/<repo>@<repo id> when the repository uses immutable subject claims."

  validation {
    condition     = can(regex("^repo:[A-Za-z0-9_.-]+(@[0-9]+)?/[A-Za-z0-9_.-]+(@[0-9]+)?$", var.subject_prefix))
    error_message = "subject_prefix is repo:<owner>/<repo> or repo:<owner>@<owner id>/<repo>@<repo id>."
  }
}

variable "subject_patterns" {
  type        = list(string)
  description = "Subject claims allowed to assume the role, after the subject prefix."
}

variable "required_ref" {
  type        = string
  description = "The git ref a run must be for, such as refs/heads/main, or null for any. A merged pull request's run is for the branch it merged into although its subject claim still says pull_request, so a role that deploys on a merge is limited by ref and not by subject."
  default     = null
}

variable "actions" {
  type        = list(string)
  description = "Actions granted to the role by its inline policy."
  default     = []
}

variable "resources" {
  type        = list(string)
  description = "Resources the inline policy's actions apply to."
  default     = ["*"]
}

variable "policy_arns" {
  type        = list(string)
  description = "Managed policies attached to the role."
  default     = []
}

variable "maximum_session_duration_seconds" {
  type        = number
  description = "Longest a set of credentials issued for this role stays valid."
  default     = 3600
}

variable "additionally_assumable_by" {
  type        = list(string)
  description = "Principals that may assume this role directly, alongside GitHub Actions. An engineer applying Terraform locally needs this; CI does not."
  default     = []
}
