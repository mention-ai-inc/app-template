mock_provider "azurerm" {}

variables {
  resource_group_name          = "feature-0000"
  location                     = "eastus"
  container_app_environment_id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/feature-0000/providers/Microsoft.App/managedEnvironments/feature-0000"
  feature_environment          = "demo"
  service_name                 = "admin"
  job_name                     = "backfill"
  identity_id                  = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/feature-0000/providers/Microsoft.ManagedIdentity/userAssignedIdentities/demoadmin-backfill"
  registry_login_server        = "operations0000.azurecr.io"
}

run "the_job_runs_on_the_environments_consumption_profile" {
  command = plan

  assert {
    condition     = azurerm_container_app_job.job.workload_profile_name == "Consumption"
    error_message = "the job names the Consumption profile Azure places it on, so no apply removes it"
  }
}
