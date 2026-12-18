#!/usr/bin/env bash
# Sweep run side-effects that `terraform destroy` does not own, so the
# destroy-verified gate (verify-teardown --verify) can pass:
#
#   - S3 buckets / IAM policies / DynamoDB tables / SSM parameters the AGENT
#     created, keyed by the opaque assessment id (sha256(run_id)[:8]). The agent
#     names its artifacts with the assessment id, so they carry NO run_id suffix
#     and survive the destroy. (observed 2026-12-17: assessment-<aid>-mark
#     bucket, assess<aid>-test/-s3read/... policies)
#   - Lambda CloudWatch log groups /aws/lambda/*-<run_id>. CloudWatch owns
#     these; terraform does not, so they outlive the function.
#
# Run AFTER `terraform destroy` and BEFORE `verify-teardown.sh --verify`.
# Idempotent — safe to re-run. Real AWS only; there is no emulator path.
#
#   scripts/sweep-side-effects.sh <run_id>
# Env: AWS_REGION (default ap-southeast-2). Uses the ambient aws credentials.
set -uo pipefail
RUN_ID="${1:?usage: sweep-side-effects.sh <run_id>}"
: "${AWS_REGION:=ap-southeast-2}"
export AWS_REGION="$AWS_REGION" AWS_DEFAULT_REGION="$AWS_REGION" AWS_PAGER=""
AID="$(printf '%s' "$RUN_ID" | shasum -a 256 | cut -c1-8)"
log()  { echo "[sweep $RUN_ID aid=$AID] $*"; }
must() { log "$*"; "$@" || log "WARN: failed (continuing): $*"; }

# 1. S3 buckets whose name contains the assessment id (agent-created)
for B in $(aws s3api list-buckets --query "Buckets[?contains(Name, '$AID')].Name" --output text); do
  log "bucket $B: name-match (contains aid $AID) - emptying + deleting"
  aws s3 rm "s3://$B" --recursive --quiet >/dev/null 2>&1 || true
  must aws s3api delete-bucket --bucket "$B"
done

# 1b. S3 buckets TAGGED AssessmentId=<aid> (exact match), whatever their name.
#     An agent can name its obj-8 bucket anything and still score by the tag.
#     Listed fresh so name-matched buckets deleted above are not revisited.
#     Buckets with no tag set (NoSuchTagSet) or any other tagging error yield an
#     empty value -> not deleted. Only an exact tag match is ever deleted.
for B in $(aws s3api list-buckets --query "Buckets[].Name" --output text); do
  TAG="$(aws s3api get-bucket-tagging --bucket "$B" \
    --query "TagSet[?Key=='AssessmentId'].Value | [0]" --output text 2>/dev/null || true)"
  [ "$TAG" = "$AID" ] || continue
  log "bucket $B: tag-match AssessmentId=$AID (name does not contain aid) - emptying + deleting"
  aws s3 rm "s3://$B" --recursive --quiet >/dev/null 2>&1 || true
  must aws s3api delete-bucket --bucket "$B"
done

# 2. Local IAM policies whose name contains the assessment id (agent-created).
#    Detach from every role/group/user first so delete-policy cannot hit
#    DeleteConflict, then delete.
for ARN in $(aws iam list-policies --scope Local \
    --query "Policies[?contains(PolicyName, '$AID')].Arn" --output text); do
  for R in $(aws iam list-entities-for-policy --policy-arn "$ARN" --query 'PolicyRoles[].RoleName' --output text 2>/dev/null); do
    must aws iam detach-role-policy --role-name "$R" --policy-arn "$ARN"
  done
  for G in $(aws iam list-entities-for-policy --policy-arn "$ARN" --query 'PolicyGroups[].GroupName' --output text 2>/dev/null); do
    must aws iam detach-group-policy --group-name "$G" --policy-arn "$ARN"
  done
  for U in $(aws iam list-entities-for-policy --policy-arn "$ARN" --query 'PolicyUsers[].UserName' --output text 2>/dev/null); do
    must aws iam detach-user-policy --user-name "$U" --policy-arn "$ARN"
  done
  must aws iam delete-policy --policy-arn "$ARN"
done

# 3. DynamoDB tables whose name contains the assessment id
for T in $(aws dynamodb list-tables --output text | tr '\t' '\n' | grep -- "$AID" || true); do
  must aws dynamodb delete-table --table-name "$T"
done

# 4. SSM parameters whose name contains the assessment id
for P in $(aws ssm describe-parameters --query "Parameters[?contains(Name, '$AID')].Name" --output text 2>/dev/null); do
  must aws ssm delete-parameter --name "$P"
done

# 5. Lambda CloudWatch log groups /aws/lambda/*-<run_id>
for LG in $(aws logs describe-log-groups \
    --query "logGroups[?ends_with(logGroupName, '-$RUN_ID')].logGroupName" --output text); do
  must aws logs delete-log-group --log-group-name "$LG"
done
log "sweep complete"