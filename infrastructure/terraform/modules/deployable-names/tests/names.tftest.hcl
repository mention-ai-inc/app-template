run "lowercase_names_with_hyphens_are_accepted" {
  command = plan

  variables {
    names = ["notes", "push-deliverer", "bot2", "a"]
  }
}

run "an_underscore_is_refused" {
  command = plan

  variables {
    names = ["notes", "push_deliverer"]
  }

  expect_failures = [var.names]
}

run "an_uppercase_letter_is_refused" {
  command = plan

  variables {
    names = ["Notes"]
  }

  expect_failures = [var.names]
}

run "a_trailing_hyphen_is_refused" {
  command = plan

  variables {
    names = ["notes-"]
  }

  expect_failures = [var.names]
}

run "a_name_both_a_service_and_an_app_is_refused" {
  command = plan

  variables {
    names = ["notes", "notes"]
  }

  expect_failures = [var.names]
}
