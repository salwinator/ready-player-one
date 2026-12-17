# Offline plan checks (mock provider, no endpoint contacted):
#   ~/bin/terraform test   (from terraform/org/)
mock_provider "aws" {}

mock_provider "aws" {
  alias = "logging"
}

variables {
  slot_parent_id     = "r-ab12"
  logging_account_id = "222222222222"
  state_bucket_name  = "example-tf-state"
  member_account_ids = ["111111111111", "333333333333"]
}

run "scps" {
  command = plan

  assert {
    condition     = length(aws_organizations_policy.perimeter.content) <= 5120 && length(aws_organizations_policy.guardrails.content) <= 5120
    error_message = "an SCP exceeds the 5,120-character limit"
  }

  assert {
    condition     = strcontains(aws_organizations_policy.perimeter.content, "333333333333")
    error_message = "member accounts missing from the perimeter allowlist"
  }

  assert {
    condition     = length(aws_organizations_account.member) == 0
    error_message = "accounts must not be created by default"
  }
}

run "create_accounts" {
  command = plan

  variables {
    member_account_count        = 2
    member_account_email_format = "slots+%02d@example.com"
  }

  assert {
    condition     = aws_organizations_account.member[1].email == "slots+02@example.com"
    error_message = "account email format not applied"
  }
}

run "create_accounts_needs_email" {
  command = plan

  variables {
    member_account_count = 1
  }

  expect_failures = [var.member_account_email_format]
}

run "empty_allowlist_rejected" {
  command = plan

  variables {
    member_account_ids = []
  }

  expect_failures = [aws_organizations_policy.perimeter]
}
