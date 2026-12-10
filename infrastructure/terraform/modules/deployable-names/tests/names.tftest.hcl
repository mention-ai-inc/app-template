run "lowercase_names_with_hyphens_are_accepted" {
  command = plan

  variables {
    names = ["billing", "push-deliverer", "bot2", "a"]
  }
}

run "an_underscore_is_refused" {
  command = plan

  variables {
    names = ["billing", "push_deliverer"]
  }

  expect_failures = [var.names]
}

run "an_uppercase_letter_is_refused" {
  command = plan

  variables {
    names = ["Billing"]
  }

  expect_failures = [var.names]
}

run "a_trailing_hyphen_is_refused" {
  command = plan

  variables {
    names = ["billing-"]
  }

  expect_failures = [var.names]
}

run "a_name_both_a_service_and_an_app_is_refused" {
  command = plan

  variables {
    names = ["billing", "billing"]
  }

  expect_failures = [var.names]
}
