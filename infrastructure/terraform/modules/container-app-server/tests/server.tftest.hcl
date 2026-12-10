mock_provider "azurerm" {}

variables {
  resource_group_name          = "feature-0000"
  location                     = "eastus"
  container_app_environment_id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/feature-0000/providers/Microsoft.App/managedEnvironments/feature-0000"
  feature_environment          = "demo"
  service_name                 = "notes"
  server_name                  = "rest"
  identity_id                  = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/feature-0000/providers/Microsoft.ManagedIdentity/userAssignedIdentities/demonotes-s"
  registry_login_server        = "operations0000.azurecr.io"
}

run "the_server_runs_on_the_environments_consumption_profile" {
  command = plan

  assert {
    condition     = azurerm_container_app.server.workload_profile_name == "Consumption"
    error_message = "the app names the Consumption profile Azure places it on, so no apply removes it"
  }
}

run "a_custom_domain_is_on_the_app_before_its_managed_certificate_is_bound" {
  command = plan

  variables {
    custom_domain_fqdn           = "demoadmin.acme.example.com"
    dns_record_name              = "demoadmin"
    dns_zone_name                = "acme.example.com"
    dns_zone_resource_group_name = "operations-0000"
  }

  assert {
    condition     = azurerm_container_app_custom_domain.server[0].container_app_environment_certificate_id == null
    error_message = "the hostname is added to the app unbound, because Azure issues a managed certificate only for a hostname an app already carries"
  }
  assert {
    condition     = terraform_data.custom-domain-binding[0].input.hostname == "demoadmin.acme.example.com"
    error_message = "the managed certificate is bound to the hostname once it exists"
  }
}

run "a_server_without_a_custom_domain_binds_nothing" {
  command = plan

  assert {
    condition     = length(terraform_data.custom-domain-binding) == 0 && length(azurerm_container_app_environment_managed_certificate.server) == 0
    error_message = "a server served on the environment's default domain needs no certificate"
  }
}
