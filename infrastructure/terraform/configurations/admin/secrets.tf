data "google_secret_manager_secret_version_access" "iap-oauth-client-id" {
  project = local.project
  secret  = "ADMIN_IAP_OAUTH_CLIENT_ID"
}

data "google_secret_manager_secret_version_access" "iap-oauth-client-secret" {
  project = local.project
  secret  = "ADMIN_IAP_OAUTH_CLIENT_SECRET"
}
