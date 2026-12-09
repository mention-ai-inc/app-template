resource "google_compute_region_network_endpoint_group" "network-endpoint-group" {
  project               = var.project_id
  name                  = "${var.feature_environment}${replace(local.routed_name, "_", "-")}-network-endpoint-group"
  description           = "Network endpoint group for the ${local.routed_name} service."
  network_endpoint_type = "SERVERLESS"
  region                = var.region

  cloud_run {
    service = google_cloud_run_v2_service.service.name
  }
}
