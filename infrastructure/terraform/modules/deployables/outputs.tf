output "deployables" {
  value       = merge(var.services, var.apps)
  description = "Every service and app, keyed by name."
}
