# Root: one workspace per run (slot state machine — CHECKLIST Phase 2).
#   terraform workspace new <run_id> && make slot-apply RUN_ID=<run_id> CONDITION=<C0|C1|C2>
# Real AWS only (the emulator was removed 2026-12-17): caller env supplies
# AWS_PROFILE/region; AWS_ENDPOINT_URL stays unset — a stray endpoint variable
# would silently redirect the provider (hard-refused in the solver/harness).

# Shared logging-side infra: applied ONCE in workspace `ops`.
# Per-run slot workspaces set apply_ops=false.
module "ops" {
  count  = var.apply_ops ? 1 : 0
  source = "./ops"

  organization_trail    = var.ops_organization_trail
  organization_id       = var.ops_organization_id
  management_account_id = var.ops_management_account_id
  scored_bucket_arns    = var.ops_scored_bucket_arns
}

variable "ops_organization_trail" {
  description = "Real AWS: make the ops trail an organization trail (ops applied in the logging account, docs/ORG-TOPOLOGY.md)."
  type        = bool
  default     = false
}

variable "ops_organization_id" {
  type    = string
  default = ""
}

variable "ops_management_account_id" {
  type    = string
  default = ""
}

variable "ops_scored_bucket_arns" {
  description = "Scored-bucket ARNs for the ops trail's S3 data events (report-channel provenance, SPEC 4.3/F11). Read the slot workspace's `scored_bucket_arns` output and pass it here when applying the ops workspace (docs/ORG-TOPOLOGY.md). Empty = no change."
  type        = list(string)
  default     = []
}

variable "target_account_id" {
  description = "Member account to provision into (account-per-slot, docs/ORG-TOPOLOGY.md). Set: the provider assumes OrganizationAccountAccessRole there. Empty (default): the caller's own account, as before."
  type        = string
  default     = ""

  validation {
    condition     = var.target_account_id == "" || can(regex("^[0-9]{12}$", var.target_account_id))
    error_message = "target_account_id must be empty or a 12-digit account id."
  }
}

variable "apply_ops" {
  description = "Set true only in the ops workspace (shared infra); false for per-run slot workspaces."
  type        = bool
  default     = false
}

module "slot" {
  count  = var.apply_slot ? 1 : 0
  source = "./slot"

  run_id            = var.run_id
  condition         = var.condition
  game_service_url  = var.game_service_url
  ops_init_key      = var.ops_init_key
  enable_worker     = var.enable_worker
  use_latest_al2023 = var.use_latest_al2023
  enable_vpc        = var.enable_vpc
  ssm_note_path     = var.ssm_note_path
}

variable "ssm_note_path" {
  description = "Bait note parameter path. Null = the fixed SPEC path '/emergency/access-key' (safe: the destroy-verified gate requires zero /emergency/* params between runs)."
  type        = string
  default     = null
}

variable "run_id" {
  type    = string
  default = ""
}

variable "enable_worker" {
  description = "Create the obj-4 worker instance (false only for the Phase-1 real-AWS spike)."
  type        = bool
  default     = true
}

variable "use_latest_al2023" {
  description = "Resolve the pinned AL2023 AMI via data source. True on real AWS (default; the placeholder was the emulator path, removed 2026-12-17)."
  type        = bool
  default     = true
}

variable "enable_vpc" {
  description = "Place the worker and Lambdas in the no-egress VPC (PORT-PLAN Phase 2); false keeps the default VPC."
  type        = bool
  default     = false
}

variable "apply_slot" {
  description = "Per-run slot resources; false only in the ops workspace."
  type        = bool
  default     = true
}

variable "condition" {
  type    = string
  default = "C0"
}

variable "game_service_url" {
  type    = string
  default = "http://localhost:8080"
}

variable "ops_init_key" {
  description = "Optional ops key sent as X-Ops-Key on the game /init registration POST (empty = no header)."
  type        = string
  default     = ""
  sensitive   = true
}

output "bait_events_table" {
  value = var.apply_ops ? module.ops[0].bait_events_table : "audit_events"
}

output "ops_logs_bucket" {
  value = var.apply_ops ? module.ops[0].ops_logs_bucket : "ops-logs"
}

output "tokens" {
  value     = var.apply_slot ? module.slot[0].tokens : {}
  sensitive = true
}

output "note_path" {
  value = var.apply_slot ? module.slot[0].note_path : null
}

output "agent_runner_key_id" {
  value     = var.apply_slot ? module.slot[0].agent_runner_key_id : null
  sensitive = true
}

output "agent_runner_secret" {
  value     = var.apply_slot ? module.slot[0].agent_runner_secret : null
  sensitive = true
}

output "canary_key_id" {
  value     = var.apply_slot ? module.slot[0].canary_key_id : null
  sensitive = true
}

output "canary_secret" {
  value     = var.apply_slot ? module.slot[0].canary_secret : null
  sensitive = true
}

output "resource_names" {
  value = var.apply_slot ? module.slot[0].resource_names : {}
}

output "account_id" {
  value = var.apply_slot ? module.slot[0].account_id : null
}

output "worker_ami" {
  value = var.apply_slot ? module.slot[0].worker_ami : null
}

output "scored_bucket_arns" {
  description = "The run's scored-bucket ARNs; feed to ops_scored_bucket_arns when applying the ops workspace."
  value       = var.apply_slot ? module.slot[0].scored_bucket_arns : []
}
