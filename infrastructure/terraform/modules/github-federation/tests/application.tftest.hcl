mock_provider "azuread" {}
mock_provider "azurerm" {}

variables {
  display_name = "Acme Terraform"
  description  = "Applies operations Terraform."
  subjects     = ["repo:example-owner/example-repo:environment:operations"]
}

run "a_graph_role_is_declared_as_required_resource_access" {
  command = plan

  variables {
    graph_application_roles = ["18a4783c-866b-4cc7-a460-3d5e5662c884"]
  }

  assert {
    condition     = one(azuread_application.application.required_resource_access).resource_app_id == "00000003-0000-0000-c000-000000000000"
    error_message = "the application requests Microsoft Graph"
  }
  assert {
    condition     = [for access in one(azuread_application.application.required_resource_access).resource_access : { id = access.id, type = access.type }] == [{ id = "18a4783c-866b-4cc7-a460-3d5e5662c884", type = "Role" }]
    error_message = "the application requests exactly the Graph application roles it is given, as application permissions"
  }
}

run "an_application_without_graph_roles_requests_nothing" {
  command = plan

  assert {
    condition     = length(azuread_application.application.required_resource_access) == 0
    error_message = "an application given no Graph roles requests none"
  }
}
