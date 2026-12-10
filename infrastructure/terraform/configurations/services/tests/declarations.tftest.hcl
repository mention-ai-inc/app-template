mock_provider "google" {
  override_during = plan

  mock_resource "google_service_account" {
    defaults = {
      email = "deployable@example-production.iam.gserviceaccount.com"
      name  = "projects/example-production/serviceAccounts/deployable@example-production.iam.gserviceaccount.com"
    }
  }

  mock_data "google_iam_policy" {
    defaults = {
      policy_data = "{}"
    }
  }
}

mock_provider "google" {
  alias = "impersonation"
}

mock_provider "google-beta" {}
mock_provider "git" {}
mock_provider "random" {}

override_data {
  target = data.terraform_remote_state.operations
  values = {
    outputs = {
      feature_project_id        = "example-feature"
      production_project_id     = "example-production"
      feature_project_number    = "111111111111"
      production_project_number = "222222222222"
      redis-password-secret-id  = "projects/example-operations/secrets/redis-password"
      shared-vpc-network-id     = "projects/example-operations/global/networks/shared"
      cloud-run-subnetwork-id   = "projects/example-operations/regions/us-central1/subnetworks/cloud-run"
      instances-subnetwork-id   = "projects/example-operations/regions/us-central1/subnetworks/instances"
    }
  }
}

run "the_committed_declarations_plan" {
  command = plan
}

run "an_executor_on_a_pool_its_service_does_not_declare_fails" {
  command = plan

  variables {
    services = {
      ledger = {
        executor_pools = { standard = {} }
        executors      = { post_entry = { pool = "missing" } }
      }
    }
  }

  expect_failures = [var.services]
}

run "a_service_entry_with_an_unknown_component_kind_fails" {
  command = plan

  variables {
    services = {
      ledger = {
        sevrers = { rest = {} }
      }
    }
  }

  expect_failures = [var.services]
}

run "an_executor_on_a_pool_its_app_does_not_declare_fails" {
  command = plan

  variables {
    apps = {
      courier = {
        executors = { deliver = { pool = "standard" } }
      }
    }
  }

  expect_failures = [var.apps]
}

run "an_app_entry_with_service_only_components_fails" {
  command = plan

  variables {
    apps = {
      courier = {
        triggers = { publish_event = { firestore_collection = "events", firestore_event_type = "written" } }
      }
    }
  }

  expect_failures = [var.apps]
}

run "a_name_declared_as_both_a_service_and_an_app_fails" {
  command = plan

  variables {
    services = {
      ledger = { servers = { rest = {} } }
    }
    apps = {
      ledger = { servers = { rest = {} } }
    }
  }

  expect_failures = [var.apps]
}
