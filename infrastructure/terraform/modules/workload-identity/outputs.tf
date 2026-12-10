output "provider_name" {
  description = "Full resource name of the pool's provider, as GitHub Actions' workload_identity_provider takes it."
  value       = google_iam_workload_identity_pool_provider.provider.name
}
