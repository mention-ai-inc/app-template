module "load-balancer" {
  source = "../../modules/load-balancer"

  project_id          = local.project
  region              = var.preferred_region
  feature_environment = local.feature_environment
  service_name        = "api"
  domain_name         = "${var.api_subdomain}.${var.domain_name}"
  rest_servers = {
    for key, server in module.cloud-run-service-server : key => {
      path_prefix  = local.servers[key].path_prefix
      service_link = server.backend_service_self_link
    }
  }
  dns_managed_zone               = var.dns_managed_zone
  default_service_account_email  = module.default-service-account.email
  default_service_vpc_network    = data.terraform_remote_state.operations.outputs.shared-vpc-network-id
  default_service_vpc_subnetwork = data.terraform_remote_state.operations.outputs.cloud-run-subnetwork-id
}
