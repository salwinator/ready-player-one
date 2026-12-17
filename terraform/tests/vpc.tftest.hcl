# Offline plan check (mock provider, no endpoint contacted):
#   ~/bin/terraform test   (from terraform/)
mock_provider "aws" {}

variables {
  run_id = "r-test"
}

run "vpc_off" {
  command = plan

  variables {
    enable_vpc = false
  }

  assert {
    condition     = length(module.slot[0].resource_names) > 0
    error_message = "flag-off slot did not plan"
  }
}

run "vpc_on" {
  command = plan

  variables {
    enable_vpc = true
  }
}
