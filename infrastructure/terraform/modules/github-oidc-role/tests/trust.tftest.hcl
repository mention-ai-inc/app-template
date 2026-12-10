mock_provider "aws" {
  mock_data "aws_iam_policy_document" {
    defaults = {
      json = "{\"Version\": \"2012-10-17\", \"Statement\": []}"
    }
  }
}

variables {
  role_name         = "terraform"
  oidc_provider_arn = "arn:aws:iam::000000000000:oidc-provider/token.actions.githubusercontent.com"
}

run "an_immutable_subject_prefix_is_what_the_role_trusts" {
  command = plan

  variables {
    subject_prefix = "repo:example-owner@281985414/example-repo@1490813965"
  }

  assert {
    condition = flatten([
      for condition in data.aws_iam_policy_document.assume-role.statement[0].condition : condition.values
      if condition.variable == "token.actions.githubusercontent.com:sub"
    ]) == ["repo:example-owner@281985414/example-repo@1490813965:*"]
    error_message = "The role must trust the subject prefix GitHub issues for the repository."
  }
}

run "the_default_subject_format_is_trusted_as_given" {
  command = plan

  variables {
    subject_prefix   = "repo:example-owner/example-repo"
    subject_patterns = ["environment:production-data"]
  }

  assert {
    condition = flatten([
      for condition in data.aws_iam_policy_document.assume-role.statement[0].condition : condition.values
      if condition.variable == "token.actions.githubusercontent.com:sub"
    ]) == ["repo:example-owner/example-repo:environment:production-data"]
    error_message = "Subject patterns follow the subject prefix."
  }
}

run "a_prefix_that_is_not_a_repository_subject_is_refused" {
  command = plan

  variables {
    subject_prefix = "repo:example-owner/*"
  }

  expect_failures = [var.subject_prefix]
}
