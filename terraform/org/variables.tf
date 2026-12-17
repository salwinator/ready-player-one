variable "slot_parent_id" {
  description = "Organization root id (r-xxxx) or parent OU id under which the slot OU is created. Taken as input so this root never manages the organization itself."
  type        = string
}

variable "logging_account_id" {
  description = "Logging account: CloudTrail delegated administrator (org trail) and holder of the terraform state bucket. Must NOT be placed in the slot OU (the SCPs deny cloudtrail:*)."
  type        = string

  validation {
    condition     = can(regex("^[0-9]{12}$", var.logging_account_id))
    error_message = "logging_account_id must be a 12-digit account id."
  }
}

variable "member_account_ids" {
  description = "Existing slot member accounts (created by CLI/console, see docs/ORG-TOPOLOGY.md). They feed the SCP aws:ResourceAccount allowlist; move them into the slot OU separately."
  type        = list(string)
  default     = []

  validation {
    condition     = alltrue([for id in var.member_account_ids : can(regex("^[0-9]{12}$", id))])
    error_message = "member_account_ids must be 12-digit account ids."
  }
}

variable "member_account_count" {
  description = "Slot member accounts for terraform to CREATE (in advance, amortised across runs; never per run). Default 0: accounts are created by CLI/console unless explicitly approved."
  type        = number
  default     = 0
}

variable "member_account_email_format" {
  description = "printf format for created accounts' root emails, one %d per account (e.g. a plus-addressed mailbox). Required when member_account_count > 0."
  type        = string
  default     = ""

  validation {
    condition     = var.member_account_count == 0 || strcontains(var.member_account_email_format, "%")
    error_message = "member_account_email_format must contain a %d placeholder when member_account_count > 0."
  }
}

variable "allowed_regions" {
  description = "Regions slot accounts may use for regional services. Global services (iam, sts, organizations, cloudfront, ...) are exempt and resolve to us-east-1."
  type        = list(string)
  default     = ["ap-southeast-2"]
}

variable "allowed_instance_types" {
  description = "EC2 instance types slot accounts may launch."
  type        = list(string)
  default     = ["t3.micro", "t3.nano"]
}

variable "state_bucket_name" {
  description = "Terraform state bucket in the logging account (globally unique name)."
  type        = string
}
