variable "preferred_region" {
  type        = string
  description = "The region the AWS provider reads secrets and DNS records in."
}

variable "github_repo" {
  type        = string
  description = "The name of the GitHub repository, in `owner/repo` form."
}

variable "vercel_team_id" {
  type        = string
  description = "The ID of the Vercel team."
}

variable "app_domain" {
  type        = string
  description = "The domain name of the frontend application."
}

variable "function_default_timeout" {
  type        = number
  description = "The default timeout for functions in seconds."
}

variable "frontend_framework" {
  type        = string
  description = "The frontend framework to be supplied to Vercel."
  default     = "vite"
}

variable "sentry_dsn" {
  type        = string
  description = "Public DSN the web app reports errors to, built in as VITE_SENTRY_DSN. Empty builds the web app without Sentry."
  default     = ""
}

variable "sentry_auth_token_secret_name" {
  type        = string
  description = "Name of the Secrets Manager secret holding the Sentry auth token the web build uploads source maps with. Empty uploads none."
  default     = ""
}
