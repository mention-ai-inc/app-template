resource "azurerm_container_app_custom_domain" "server" {
  count = local.has_custom_domain ? 1 : 0

  name             = var.custom_domain_fqdn
  container_app_id = azurerm_container_app.server.id

  depends_on = [
    azurerm_dns_cname_record.server,
    azurerm_dns_txt_record.server-domain-verification,
  ]

  lifecycle {
    ignore_changes = [certificate_binding_type, container_app_environment_certificate_id]
  }
}

resource "terraform_data" "custom-domain-binding" {
  count = local.has_custom_domain ? 1 : 0

  triggers_replace = [
    azurerm_container_app_custom_domain.server[0].id,
    azurerm_container_app_environment_managed_certificate.server[0].id,
  ]

  input = {
    subscription   = split("/", azurerm_container_app.server.id)[2]
    resource_group = var.resource_group_name
    app            = azurerm_container_app.server.name
    hostname       = var.custom_domain_fqdn
    certificate    = azurerm_container_app_environment_managed_certificate.server[0].id
  }

  provisioner "local-exec" {
    command = join(" ", [
      "az containerapp hostname bind",
      "--subscription ${self.input.subscription}",
      "--resource-group ${self.input.resource_group}",
      "--name ${self.input.app}",
      "--hostname ${self.input.hostname}",
      "--certificate ${self.input.certificate}",
      "--output none",
    ])
  }

  provisioner "local-exec" {
    when = destroy
    command = join(" ", [
      "az containerapp hostname delete",
      "--subscription ${self.input.subscription}",
      "--resource-group ${self.input.resource_group}",
      "--name ${self.input.app}",
      "--hostname ${self.input.hostname}",
      "--yes",
      "--output none",
    ])
  }
}
