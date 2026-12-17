# Account/region context for outputs — the solver and scorer need the real
# account id for ARNs (agent-runner creds alone can't call sts:GetCallerIdentity
# on real AWS). On Floci this resolves to 000000000000, matching the emulator.
data "aws_caller_identity" "current" {}
