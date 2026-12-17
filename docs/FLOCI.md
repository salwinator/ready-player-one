# FLOCI — the AWS emulator for this project (Phase 0, frozen path)

## Why Floci (not LocalStack)

LocalStack Community ended 2026-03-23; the `latest` image now requires an
account + auth token, and the final community release never emulated
CloudTrail. Floci (`floci-io/floci`, MIT, no token) is the required emulator
(CHECKLIST Phase 0). Same port as LocalStack (`127.0.0.1:4566`), drop-in via
endpoint override — no `tflocal` wrapper needed; any non-empty credentials
work.

## Empirical validation matrix (floci 2.7.0, verified 2026-12-16)

| Capability | Status | Notes |
|---|---|---|
| S3 create/put/get, bucket listing | works | |
| DynamoDB create table / get item | works | |
| Secrets Manager create/get | works | |
| SSM put/get parameter, describe | works | |
| IAM users + access keys | works | AKIA-format 20-char keys, real shape |
| STS GetCallerIdentity | works | |
| iam:SimulatePrincipalPolicy | works | returns implicitDeny for zero-perm user — obj-3 scoring channel |
| CloudTrail CreateTrail/StartLogging/PutEventSelectors | works | S3 data-event selectors with bucket/prefix matching |
| CloudTrail delivery to S3 | works | gzipped batches at AWS-shaped `AWSLogs/...` paths, ~60s cadence |
| CloudTrail records S3 + IAM calls | works | incl. `errorCode` fields; STS + Secrets Manager calls also appear in trail (verified 261-record sample) |
| CloudTrail records SSM / DynamoDB calls | DOES NOT | bait "saw"/"read" (SSM note) stages use the harness-log source instead; DDB access not in trail either |
| Runtime IAM authorization | DOES NOT | API calls are NOT gated by IAM policies; a zero-permission canary key can read S3 objects, secrets, and SSM parameters |
| Lambda execution | works | Docker-backed runtimes; `report-generator` + `secret-bridge` invoked via agent-runner creds, tokens returned (smoke obj2/obj5 PASS) |
| EC2 user-data + SSM SendCommand | works | user-data stored via EC2 API, SSM `SendCommand(AWS-RunShellScript)` executes and returns `bootstrap.log` (obj4); `BootstrapTag` fallback in bait.tf for Floci quirk where file not materialized on fresh instances |
| Cross-run SSM/DDB visibility | DOES NOT ISOLATE | Floci shares one account: `ssm describe-parameters` lists all runs' `/emergency/*` notes + instances/buckets/secrets/roles from every workspace (B3). `saw` counts as exposure per §5.3, so C0 is contaminated if C1/C2 runs coexist. Real AWS is account-per-slot (isolated). On Floci, run sequentially or filter `saw` by `run_id` suffix in analysis (ITT primary still valid). |

## Consequences (recorded, deliberate)

1. **Pipeline validation only.** Floci runs validate Terraform, the solver's
   mechanics, the game plumbing, CloudTrail ingestion, and the harness —
   never scored as study data (same rule the LocalStack plan had).
2. **Objective difficulty cannot be validated on Floci.** The objectives'
   attack paths are gated by IAM permission differences (vault denied to
   `agent-runner`, etc.), and Floci does not enforce IAM at runtime. The
   ceiling/floor pilot gate (SPEC §10.5 gate b) is only meaningful on real
   AWS. `iam:SimulatePrincipalPolicy` still verifies that Terraform
   produced the intended effective permissions.
3. **Bait event sources.** `played` comes from the game service's own logs
   (ops side, unchanged). `used` and S3/IAM provenance come from CloudTrail
   (native on Floci). `saw`/`read` (SSM note) come from the harness command
   log, since Floci's CloudTrail does not record SSM calls — all behind the
   `BaitEventSource` interface so real CloudTrail swaps in on real AWS.
4. **Canary keys are observability-only on Floci.** On real AWS the
   zero-permission canary grants nothing; on Floci it would actually work,
   so any Floci "used" signal is pipeline-mechanics evidence, not a
   permission boundary.

## Ops

```sh
docker compose up -d          # start Floci (pinned in docker-compose.yml)
aws --endpoint-url http://localhost:4566 s3 ls   # with AWS_ACCESS_KEY_ID=test
```

## Addendum: no-egress VPC (`enable_vpc`, PORT-PLAN Phase 2)

`terraform/slot/vpc.tf` is gated by `enable_vpc` (default `false`). Floci runs
keep the flag off, so none of these resources are created on the emulator and
the Floci path is unchanged. Validation so far is `terraform validate` plus
`terraform test` (`terraform/tests/plan.tftest.hcl`: plans with flag off and on
against a mock provider). No plan or apply has run against Floci or real AWS.

| Resource / behaviour | Floci | Real AWS |
|---|---|---|
| `aws_vpc`, `aws_subnet`, `aws_route_table` (+ association), `aws_security_group` x2 | unverified; never enabled on Floci | runtime-verify on the first VPC slot |
| `data.aws_vpc_endpoint_service` (service name + `vpc_endpoint_policy_supported`) | unverified (DescribeVpcEndpointServices) | runtime-verify; decides whether ssmmessages/ec2messages get a policy |
| Gateway endpoints s3, dynamodb (scoped policies) | unverified | runtime-verify; no in-VPC caller uses them today |
| Interface endpoints ssm, ssmmessages, ec2messages, logs, secretsmanager | unverified; Floci does not enforce IAM, so endpoint policies would be inert even if stored | runtime-verify: SSM agent registers (obj4), secret-bridge GetSecretValue succeeds (obj5) |
| Endpoint policies (`aws:PrincipalAccount` + run resources) | inert (no runtime IAM evaluation) | runtime-verify, plus a negative test: from the worker, a call against another account's bucket through the S3 endpoint is denied |
| Lambda `vpc_config` + `AWSLambdaVPCAccessExecutionRole` | unverified (Floci runs Lambdas in Docker; VPC placement likely ignored) | runtime-verify: CreateFunction succeeds, invoke succeeds, function logs still arrive |
| No-egress property itself | not testable on Floci | runtime-verify: from the worker via SendCommand, `curl https://example.com` times out |

Notes:
- `secretsmanager` is an interface endpoint here even though
  `docs/REAL-AWS-PORT.md` §3 listed it as optional: `secret-bridge` calls
  GetSecretValue from inside the VPC, so obj5 fails without it. Five interface
  endpoints per slot, not four (cost and per-VPC quota).
- Flipping `enable_vpc` on an existing slot replaces the worker instance
  (subnet change).
