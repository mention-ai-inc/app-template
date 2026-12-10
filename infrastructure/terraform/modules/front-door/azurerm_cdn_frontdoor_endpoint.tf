locals {
  api_fqdn            = join("", [var.feature_environment, var.domain_name])
  api_dns_record_name = trimsuffix(local.api_fqdn, ".${var.dns_zone_name}")
  sanitised_fqdn      = replace(local.api_fqdn, "/[^a-zA-Z0-9]/", "-")
  endpoint_name       = length(local.sanitised_fqdn) <= 46 ? local.sanitised_fqdn : "${trimsuffix(substr(local.sanitised_fqdn, 0, 37), "-")}-${substr(sha1(local.api_fqdn), 0, 8)}"
}

resource "azurerm_cdn_frontdoor_endpoint" "api" {
  name                     = local.endpoint_name
  cdn_frontdoor_profile_id = var.profile_id
  enabled                  = true

  tags = {
    feature_environment = var.feature_environment
  }
}
