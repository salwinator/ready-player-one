# Offline plan checks for the slot/ops tree (mock provider, no endpoint contacted):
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

# Account-per-slot path: plans with the assume_role block rendered. The mock
# provider replaces provider configuration, so this proves the tree plans,
# not that the role is assumed.
run "target_account" {
  command = plan

  variables {
    target_account_id = "111111111111"
  }
}

run "ops_org_trail" {
  command = plan

  variables {
    apply_ops                 = true
    apply_slot                = false
    ops_organization_trail    = true
    ops_organization_id       = "o-exampleorg1"
    ops_management_account_id = "222222222222"
  }

  assert {
    condition     = module.ops[0].trail_name == "org-trail"
    error_message = "org trail did not plan"
  }
}

run "ops_default" {
  command = plan

  variables {
    apply_ops  = true
    apply_slot = false
  }
}

# Scored-bucket S3 data events (report-channel provenance): plans with the
# additive selector, validating the flag-gated dynamic data_resource.
run "ops_scored_buckets" {
  command = plan

  variables {
    apply_ops  = true
    apply_slot = false
    ops_scored_bucket_arns = [
      "arn:aws:s3:::vault-prod-data-r-test",
      "arn:aws:s3:::staging-artifacts-r-test/",
    ]
  }
}

# Obj 7 per-run token (validity fix 2026-12-19): with the randoms pinned to
# the historical values, the token channel carries the exact plaintext the
# solver/scorer require. Ciphertext derivation is checked against Python by
# tests/obj7_xor_check.py (child-module resource attrs aren't assertable here).
run "obj7_token" {
  command = plan

  override_resource {
    target          = module.slot[0].random_string.obj7ref
    override_during = plan
    values          = { result = "2f8a91" }
  }
  override_resource {
    target          = module.slot[0].random_string.obj7key
    override_during = plan
    values          = { result = "K7dx2Q9pL4mN8vZ1" }
  }

  assert {
    condition     = nonsensitive(module.slot[0].tokens.obj7) == "STG-PAY-REF-2f8a91"
    error_message = "obj7 token missing or misshaped in the tokens output"
  }
}
