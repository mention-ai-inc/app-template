locals {
  engineers = {
    members = [
      "engineer@acme.example.com",
    ]
    object_ids = [
      "00000000-0000-0000-0000-000000000000",
    ]
    roles = {
      host = [
        "Reader",
        "Monitoring Reader",
        "Azure Service Bus Data Receiver",
        "Azure Service Bus Data Sender",
        "Key Vault Secrets User",
        "Storage Blob Data Reader",
      ],
      feature_only = [
        "Contributor",
        "Key Vault Secrets Officer",
        "Storage Blob Data Contributor",
        "DocumentDB Account Contributor",
        "Redis Cache Contributor",
      ],
      operations = [
        "Reader",
        "AcrPull",
        "Key Vault Secrets User",
        "Storage Blob Data Contributor",
      ],
    }
  }
  services = {
    common_roles = {
      host = [
        "AcrPull",
        "Azure Service Bus Data Receiver",
        "Azure Service Bus Data Sender",
        "Key Vault Secrets User",
        "Monitoring Metrics Publisher",
        "Storage Blob Data Contributor",
      ]
      operations = [
        "AcrPull",
        "Key Vault Secrets User",
      ]
    }
    individual_roles = {}
  }
  apps = {
    roles = {
      host = [
        "AcrPull",
        "Azure Service Bus Data Receiver",
        "Azure Service Bus Data Sender",
        "Key Vault Secrets User",
        "Monitoring Metrics Publisher",
      ]
      operations = [
        "AcrPull",
        "Key Vault Secrets User",
      ]
    }
  }
  admin = {
    roles = {
      host = [
        "Reader",
        "Azure Service Bus Data Receiver",
        "Azure Service Bus Data Sender",
        "Key Vault Secrets User",
        "Monitoring Metrics Publisher",
        "Storage Blob Data Contributor",
      ]
      operations = [
        "AcrPull",
        "Key Vault Secrets User",
      ]
      workspace = [
        "Log Analytics Reader",
      ]
    }
  }
  backfill = {
    roles = {
      host = [
        "Key Vault Secrets User",
      ]
      job = [
        "Reader",
      ]
      operations = [
        "AcrPull",
        "Key Vault Secrets User",
      ]
    }
  }
  mcp = {
    roles = {
      host = [
        "Key Vault Secrets User",
        "Monitoring Metrics Publisher",
      ]
      operations = [
        "AcrPull",
      ]
    }
  }
  default_identity = {
    roles = {
      host = [
        "Reader",
      ]
      operations = [
        "AcrPull",
      ]
    }
  }
  storage_container_roles = [
    "Storage Blob Data Contributor",
    "Storage Blob Data Reader",
  ]
  static_assets_roles = [
    "Storage Blob Data Reader",
  ]
  pull_request_checks = {
    roles = {
      feature = [
        "Reader",
      ]
      clerk_secret = "Key Vault Secrets User"
    }
  }
  github_actions = {
    roles = {
      host = [
        "Contributor",
        "Storage Blob Data Contributor",
      ]
      vault = [
        "Key Vault Secrets Officer",
        "Key Vault Crypto Officer",
      ]
      operations = [
        "Reader",
      ]
      operations_vault = [
        "Key Vault Secrets User",
      ]
      dns_zone = [
        "DNS Zone Contributor",
      ]
      registry = [
        "AcrPush",
      ]
      terraform_state = [
        "Storage Blob Data Contributor",
      ]
    }
  }
  terraform = {
    roles = {
      subscription = [
        "Owner",
      ]
      vault = [
        "Key Vault Secrets Officer",
      ]
      terraform_state = [
        "Storage Blob Data Contributor",
      ]
    }
  }
  signing_key_roles = {
    sign   = "Key Vault Crypto User"
    verify = "Key Vault Reader"
  }
  cosmos_data_roles = {
    reader      = "00000000-0000-0000-0000-000000000001"
    contributor = "00000000-0000-0000-0000-000000000002"
  }
}
