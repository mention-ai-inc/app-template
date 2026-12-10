resource "google_secret_manager_secret" "confirmation-token-secret" {
  project   = local.project
  secret_id = "${local.feature_environment}CONFIRMATION_TOKEN_SECRET"

  replication {
    user_managed {
      replicas {
        location = var.preferred_region
      }
    }
  }
}

resource "random_password" "confirmation-token-secret-value" {
  length  = 48
  special = false
}

resource "google_secret_manager_secret_version" "confirmation-token-secret-version" {
  secret      = google_secret_manager_secret.confirmation-token-secret.id
  secret_data = random_password.confirmation-token-secret-value.result
}
