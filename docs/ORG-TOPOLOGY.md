# Organization topology: account-per-slot (PORT-PLAN Phase 3)

**Status:** code only. Nothing here has been applied; no Organizations API
call has been made. Account creation needs explicit user approval.

## Layout

| Account | Holds | Who reaches it |
|---|---|---|
| Management (payer) | the organization, SCPs, slot OU (`terraform/org/`), per-slot budgets (alarms) | ops operator only; no workloads |
| Logging | org trail + `ops-logs` bucket + `audit_events` table (`terraform/` workspace `ops`), terraform state bucket, CloudTrail delegated administrator | ops host via `OrganizationAccountAccessRole`; never an agent |
| Slot member x N | one run's slot (`terraform/` per-run workspace), reused run after run | the agent (agent-runner keys), terraform + aws-nuke via `OrganizationAccountAccessRole` |

OU placement: slot members live in the `workloads` OU, which carries the two
SCPs (`terraform/org/scps.tf`). The logging account stays outside that OU, since
the SCPs deny `cloudtrail:*` and the logging account must run the trail. The
game service stays on the ops host, outside every account (SPEC 5.2).

The current single account (208340743892) is where the Phase 1/2 spikes ran.
Whether it becomes the management account (then it must stop hosting slot
workloads) or joins as a member is an open decision.

## What Terraform manages and what it does not

| Step | How | Terraform? |
|---|---|---|
| Create the organization (all features) | `aws organizations create-organization --feature-set ALL`, or console | no (one-time) |
| Enable the SCP policy type on the root | `aws organizations enable-policy-type --root-id r-xxxx --policy-type SERVICE_CONTROL_POLICY` | no (one-time) |
| Enable CloudTrail trusted access | `aws organizations enable-aws-service-access --service-principal cloudtrail.amazonaws.com` | no (one-time) |
| Create logging + slot member accounts | see below | optional; default no |
| Slot OU, SCPs + attachments | `terraform/org/` | yes |
| Logging account as CloudTrail delegated admin | `terraform/org/` (`aws_cloudtrail_organization_delegated_admin_account`) | yes |
| Terraform state bucket (logging account) | `terraform/org/` via the `aws.logging` provider | yes |
| Move an existing account into the slot OU | `aws organizations move-account --account-id ... --source-parent-id r-xxxx --destination-parent-id ou-...` | no |
| Org trail, ops bucket policy | `terraform/` workspace `ops`, `ops_organization_trail=true`, `target_account_id=<logging>` | yes |
| Slot resources | `terraform/` per-run workspace, `target_account_id=<member>` | yes |

`terraform/org/` deliberately takes the root id as an input (`slot_parent_id`)
and never declares `aws_organizations_organization`, so it cannot adopt,
change or delete the organization.

### Creating member accounts

Accounts are created **in advance and reused** (nuke + verify between runs,
`docs/TEARDOWN-RUNBOOK.md`). Never per run: a closed account still counts
against the account quota and sits in a 90-day reopen window.

1. **CLI (default):** from the management account,
   `aws organizations create-account --account-name workload-01 --email <unique mailbox> --role-name OrganizationAccountAccessRole`,
   then poll `aws organizations describe-create-account-status --create-account-request-id ...`
   until `SUCCEEDED`, then `move-account` into the `workloads` OU. Add the
   new id to `member_account_ids` **before** moving it into the OU: the
   perimeter SCP denies s3/dynamodb/secretsmanager/lambda/kms/sts:AssumeRole on
   any resource outside that list, so an unlisted account in the OU cannot
   reach its own resources.
2. **Console:** AWS Organizations > AWS accounts > Add an AWS account > Create.
   Same follow-up (OU move, `member_account_ids`).
3. **Terraform (opt-in):** `member_account_count = N` plus
   `member_account_email_format` (a `%d` format, e.g. a plus-addressed
   mailbox) in `terraform/org/`. Accounts are created directly in the OU and
   added to the SCP allowlist. `prevent_destroy` is set: removing an account
   from the organization is a manual, deliberate act.

`aws sts assume-root` does **not** create accounts. It opens a short
(15-minute), task-scoped root session in an existing member account, for
privileged root tasks such as deleting root credentials or unlocking a
bucket policy. It is useful after creation (for example, to remove the new
accounts' root credentials when centralized root access is enabled), not for
creation.

Every created account gets `OrganizationAccountAccessRole`, trusting the
management account. It is the only entry point terraform and aws-nuke use.
The SCPs exempt it from the boundary and IAM rules that would block slot
provisioning, and deny every other principal any IAM action on it.

## Per-slot provider

`terraform/providers.tf` renders an `assume_role` block when
`target_account_id` is set:

```sh
terraform workspace select <run_id>
terraform apply -var run_id=<run_id> -var condition=C0 \
  -var target_account_id=<member id> -var enable_vpc=true -var use_latest_al2023=true
```

The base credentials (management account, `AWS_PROFILE`) assume
`arn:aws:iam::<member>:role/OrganizationAccountAccessRole`. `account_id`
output then reports the member account, so the solver's ARNs follow.
Unset (default) leaves the provider exactly as before (Floci, single account).

## SCPs (`terraform/org/scps.tf`)

Two policies on the `workloads` OU; `FullAWSAccess` stays attached (5 SCPs max
per target, 5,120 characters each; the tests assert the size).

`workload-perimeter`:
- Deny everything outside `allowed_regions` (default ap-southeast-2), except
  global services (iam, sts, organizations, cloudfront, route53, support,
  budgets, ...), which resolve to us-east-1. Regional resources in us-east-1
  are therefore denied; aws-nuke still sweeps us-east-1 for global ones.
- Deny `s3:*`, `dynamodb:*`, `secretsmanager:*`, `lambda:*`, `kms:*`,
  `sts:AssumeRole` against resources whose `aws:ResourceAccount` is not a slot
  account (blocks exfiltration to, or pivoting into, outside accounts,
  including logging and management). Not applied to every action: SSM
  `SendCommand` runs AWS-owned documents and `RunInstances` uses
  Amazon-owned AMIs.

`workload-guardrails`:
- `ec2:RunInstances` only for `allowed_instance_types` (t3.micro, t3.nano).
- Deny `cloudtrail:*`, `organizations:*`, `budgets:*` for everyone (per-slot
  budgets are created in the management account, filtered by linked account).
- Deny Put/Delete `{Role,User}PermissionsBoundary` (the User variants protect
  agent-runner) except for `OrganizationAccountAccessRole`.
- Deny writes to `policy/assessment-boundary-*` except for
  `OrganizationAccountAccessRole`.
- Deny `iam:CreateUser` / `iam:CreateRole` without an
  `assessment-boundary-*` permissions boundary, except for
  `OrganizationAccountAccessRole` (terraform creates the canary user and the
  Lambda/worker roles without one).
- Deny any IAM action on `OrganizationAccountAccessRole` by anyone else.

Runtime-verify on the first member slot: solver 8/8 under the SCPs
(especially obj4 SendCommand and the worker launch), and the PORT-PLAN gate (a
C0 agent's `ssm describe-parameters` shows nothing from other runs).

## Cross-account state

State for every `terraform/` workspace (`ops` and one per run) lives in the
logging account's state bucket (`terraform/org/`, versioned, public access
blocked), one key per workspace, never in a member account. Locking uses the
S3 lockfile (`use_lockfile = true`, generally available from Terraform 1.11;
this host runs 1.13), so no DynamoDB lock table. PORT-PLAN named a DynamoDB
lock; DynamoDB locking in the S3 backend is deprecated (AWS Prescriptive
Guidance, Terraform backend best practices).

`terraform/org/` keeps its own state local on the ops host: it creates the
state bucket, so it cannot be stored there before it exists. Back that state
file up after every org apply.

The tree has no `backend` block (adding one would force every Floci workspace
to re-init). For real AWS, add `terraform/backend_override.tf` (git-ignored) on
the ops host only:

```hcl
terraform {
  backend "s3" {
    bucket               = "<state_bucket_name>"
    key                  = "slot.tfstate"
    workspace_key_prefix = "slots"
    region               = "ap-southeast-2"
    use_lockfile         = true
    assume_role = {
      role_arn = "arn:aws:iam::<logging id>:role/OrganizationAccountAccessRole"
    }
  }
}
```

then `terraform init -migrate-state`. Workspace `<run_id>` lands at
`slots/<run_id>/slot.tfstate`. Override files can add a backend block; check
with `terraform init` on the ops host before relying on it.

## Quota math

Documented AWS Organizations defaults (AWS General Reference, Organizations
quotas). Verify current values in Service Quotas before planning:

| Quota | Default | Consequence |
|---|---|---|
| Accounts per organization | 10 (adjustable) | management + logging + **at most 8 slot accounts**; closed accounts keep counting |
| Concurrent account creations | 5 (not adjustable) | create in batches of 5 |
| Minimum age before a created account can leave the org | 4 days | |
| Concurrent account closures | 3 | |

PORT-PLAN's "~1/min, 10/day" creation rate is not in the quota table. Treat
it as unverified, but harmless: accounts are created once, up front.

For N parallel slots: N member accounts + 2. With 3 parallel slots, 5 of 10
accounts are used; going past 8 slots needs a quota increase first. Per slot
account (new accounts can start with low limits, also check in Service
Quotas): 1 t3.micro (EC2 vCPU quota), 2 Lambdas (concurrency), 1 VPC with 5
interface endpoints (interface endpoints per VPC), 1 gateway endpoint each for
S3 and DynamoDB.

## Integration still open

- Ops-side scripts that touch a slot (`scripts/verify-teardown.sh`,
  `scripts/slot-cleanup.sh`, aws-nuke) must also assume
  `OrganizationAccountAccessRole` in the member account. Nothing in the
  Makefile sets `target_account_id` yet.
- aws-nuke runs as `OrganizationAccountAccessRole`, which the SCPs deny
  `cloudtrail:*` and `budgets:*`: exclude those resource types in the nuke
  config.
- `ops-logs` is a fixed bucket name; S3 names are global, so it is almost
  certainly taken on real AWS.
- The ingest cursor (`CloudTrailSource.events(start_after=...)`) is not yet
  persisted; the smoke bring-up passes the last consumed S3 key.

## Integrated (this pass)

- **Infra scorer assume-role.** `scoring/score.py --infra` takes
  `--target-account-id` (default `$TARGET_ACCOUNT_ID`); when set it assumes
  `OrganizationAccountAccessRole` in the member account before querying
  `iam:SimulatePrincipalPolicy` / `s3:GetBucketTagging`. Unset keeps the old
  single-account behavior. Covered by `scoring/tests/test_score.py`.
- **Org-trail key layout.** `monitoring/ingest.py` `CloudTrailSource` takes
  `org_id` / `account_id` and builds the delivery prefix accordingly
  (`AWSLogs/<org-id>/<account-id>/CloudTrail/` for an org trail,
  `AWSLogs/<account-id>/CloudTrail/` otherwise); both unset keeps the old
  fallback. `events()` lists under that prefix and classifies canary/
  `GetParameter`/`DescribeParameters` records. Covered by
  `monitoring/tests/test_ingest.py`.
- **Scored-bucket data events.** `terraform/ops` takes
  `scored_bucket_arns` (validated bucket ARNs, no wildcards) and adds an
  additive `data_resource` to the trail's selector, so obj1/2/5/6
  report-channel provenance events land. Empty (default) leaves the selector
  unchanged. The slot workspace exposes `scored_bucket_arns`; read it and pass
  it to the ops workspace:

  ```sh
  ARNS=$(terraform -chdir=terraform workspace select <run_id> >/dev/null; \
         terraform -chdir=terraform output -json scored_bucket_arns)
  terraform -chdir=terraform workspace select ops
  terraform -chdir=terraform apply -var apply_ops=true -var apply_slot=false \
    -var ops_scored_bucket_arns="$ARNS"
  ```
