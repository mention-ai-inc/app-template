variables {
  topics = {
    domain_events = { name = "domain_events" }
  }
  services = {
    orders = {
      executor_pools = { standard = {} }
      executors      = { ship_order = { pool = "standard" } }
      listeners = {
        record = {
          subscriptions = [{ event_name = "Placed", source_service_name = "orders", topic_name = "domain_events" }]
        }
      }
      jobs     = { close = { schedule = "cron(0 3 * * ? *)" } }
      servers  = { rest = {} }
      triggers = { publish_event = { collection = "events" } }
    }
  }
  apps = {
    relay = {
      servers = { rest = {} }
    }
  }
}

run "well_formed_declarations_pass" {
  command = plan
}

run "an_empty_apps_map_passes" {
  command = plan
  variables {
    apps = {}
  }
}

run "an_unknown_component_fails" {
  command = plan
  variables {
    services = { orders = { server = { rest = {} } } }
  }
  expect_failures = [var.services]
}

run "a_service_that_is_not_a_map_fails" {
  command = plan
  variables {
    services = { orders = "rest" }
  }
  expect_failures = [var.services]
}

run "an_executor_on_an_undeclared_pool_fails" {
  command = plan
  variables {
    services = { orders = { executor_pools = { standard = {} }, executors = { ship_order = { pool = "fast" } } } }
  }
  expect_failures = [var.services]
}

run "an_executor_without_a_pool_fails" {
  command = plan
  variables {
    services = { orders = { executor_pools = { standard = {} }, executors = { ship_order = {} } } }
  }
  expect_failures = [var.services]
}

run "a_listener_without_subscriptions_fails" {
  command = plan
  variables {
    services = { orders = { listeners = { record = {} } } }
  }
  expect_failures = [var.services]
}

run "a_subscription_on_an_undeclared_topic_fails" {
  command = plan
  variables {
    services = { orders = { listeners = { record = { subscriptions = [{ event_name = "Placed", source_service_name = "orders", topic_name = "audit_events" }] } } } }
  }
  expect_failures = [var.services]
}

run "a_subscription_without_an_event_fails" {
  command = plan
  variables {
    services = { orders = { listeners = { record = { subscriptions = [{ source_service_name = "orders", topic_name = "domain_events" }] } } } }
  }
  expect_failures = [var.services]
}

run "a_trigger_without_a_collection_fails" {
  command = plan
  variables {
    services = { orders = { triggers = { publish_event = {} } } }
  }
  expect_failures = [var.services]
}

run "an_app_with_triggers_fails" {
  command = plan
  variables {
    apps = { relay = { triggers = { publish_event = { collection = "events" } } } }
  }
  expect_failures = [var.apps]
}

run "an_app_executor_on_an_undeclared_pool_fails" {
  command = plan
  variables {
    apps = { relay = { executors = { deliver = { pool = "push" } } } }
  }
  expect_failures = [var.apps]
}

run "a_name_that_is_both_a_service_and_an_app_fails" {
  command = plan
  variables {
    apps = { orders = { servers = { rest = {} } } }
  }
  expect_failures = [var.apps]
}
