subscription_id                = "00000000-0000-0000-0000-000000000000"
tenant_id                      = "00000000-0000-0000-0000-000000000000"
operations_resource_group_name = "operations-0000"
production_resource_group_name = "production-0000"
feature_resource_group_name    = "feature-0000"
preferred_region               = "eastus"
github_subject_prefix          = "repo:mention-ai-inc/app-template"
domain_name                    = "acme.example.com"
admin_subdomain                = "admin"
admin_feature_environments     = ["demo"]

container_registry_name = "operations0000"

operations_key_vault_name = "operations-0000-kv"
production_key_vault_name = "production-0000-kv"
feature_key_vault_name    = "feature-0000-kv"

operations_storage_account_name = "operations0000"
production_storage_account_name = "production0000"
feature_storage_account_name    = "feature0000"
blob_cors_origins               = ["https://app.acme.example.com"]

production_servicebus_namespace_name = "production-0000"
feature_servicebus_namespace_name    = "feature-0000"

production_cosmos_account_name           = "production-0000"
feature_cosmos_account_name              = "feature-0000"
production_cosmos_backup_retention_hours = 720

production_container_app_environment_name = "production-0000"
feature_container_app_environment_name    = "feature-0000"

production_log_retention_days = 90
feature_log_retention_days    = 30

production_front_door_profile_name  = "production-0000"
feature_front_door_profile_name     = "feature-0000"
front_door_sku_name                 = "Standard_AzureFrontDoor"
front_door_response_timeout_seconds = 120
