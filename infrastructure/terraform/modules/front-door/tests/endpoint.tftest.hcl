mock_provider "azurerm" {}

variables {
  profile_id                   = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/feature-0000/providers/Microsoft.Cdn/profiles/feature-0000"
  resource_group_name          = "feature-0000"
  location                     = "eastus"
  feature_environment          = "demo"
  service_name                 = "api"
  domain_name                  = "api.acme.example.com"
  dns_zone_name                = "acme.example.com"
  dns_zone_resource_group_name = "operations-0000"
  dns_zone_id                  = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/operations-0000/providers/Microsoft.Network/dnsZones/acme.example.com"
  rest_service_origins         = { notes = "demonotes-s-rest.example.eastus.azurecontainerapps.io" }
  default_identity_id          = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/feature-0000/providers/Microsoft.ManagedIdentity/userAssignedIdentities/demodefault"
  container_app_environment_id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/feature-0000/providers/Microsoft.App/managedEnvironments/feature-0000"
  registry_login_server        = "operations0000.azurecr.io"
}

run "the_endpoint_is_named_after_the_api_host" {
  command = plan

  assert {
    condition     = azurerm_cdn_frontdoor_endpoint.api.name == "demoapi-acme-example-com"
    error_message = "Front Door endpoint names are reserved across tenants, so the endpoint takes the API host's name, which only this product holds"
  }
}

run "a_long_host_is_shortened_to_the_endpoint_name_limit" {
  command = plan

  variables {
    feature_environment = "issue12345"
    domain_name         = "api.a-rather-long-product-name.example.com"
  }

  assert {
    condition     = length(azurerm_cdn_frontdoor_endpoint.api.name) <= 46 && startswith(azurerm_cdn_frontdoor_endpoint.api.name, "issue12345api-a-rather-long-product-n-") && can(regex("^[a-z0-9][a-z0-9-]*[a-z0-9]$", azurerm_cdn_frontdoor_endpoint.api.name))
    error_message = "an endpoint name stays within Front Door's 46 characters and keeps a digest of the host"
  }
}

run "the_endpoint_names_its_feature_environment" {
  command = plan

  assert {
    condition     = azurerm_cdn_frontdoor_endpoint.api.tags["feature_environment"] == "demo"
    error_message = "m list-feature-environments reads the environment from the endpoint's tag, because the endpoint's name is the API host's"
  }
}
