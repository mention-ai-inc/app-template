output "job_name" {
  description = "The name of the Container Apps job."
  value       = azurerm_container_app_job.job.name
}

output "job_id" {
  description = "Resource id of the Container Apps job, the scope a role that starts only this job is granted at."
  value       = azurerm_container_app_job.job.id
}
