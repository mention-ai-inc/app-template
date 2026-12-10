variable "names" {
  type        = list(string)
  description = "The keys of `services` and `apps`. Each is used verbatim in service account ids, Cloud Run names, queue names and run.app hostnames, so it is lowercase letters, digits and hyphens, starting with a letter and not ending with a hyphen."

  validation {
    condition     = alltrue([for name in var.names : can(regex("^[a-z]([a-z0-9-]*[a-z0-9])?$", name))])
    error_message = "A services or apps key must be lowercase letters, digits and hyphens, start with a letter and not end with a hyphen (no underscores): ${join(", ", [for name in var.names : name if !can(regex("^[a-z]([a-z0-9-]*[a-z0-9])?$", name))])}."
  }

  validation {
    condition     = length(distinct(var.names)) == length(var.names)
    error_message = "A name is both a service and an app."
  }
}
