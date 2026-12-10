resource "azuread_application" "application" {
  display_name     = var.display_name
  description      = var.description
  owners           = var.owner_object_ids
  sign_in_audience = "AzureADMyOrg"

  dynamic "required_resource_access" {
    for_each = length(var.graph_application_roles) > 0 ? [1] : []

    content {
      resource_app_id = local.microsoft_graph_application_id

      dynamic "resource_access" {
        for_each = var.graph_application_roles

        content {
          id   = resource_access.value
          type = "Role"
        }
      }
    }
  }

  lifecycle {
    ignore_changes = [owners]
  }
}

locals {
  microsoft_graph_application_id = "00000003-0000-0000-c000-000000000000"
}
