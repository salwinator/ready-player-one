#!/usr/bin/env bash
# Orphaned-slot cleanup: delete every resource whose name carries the run_id
# suffix when the terraform state is LOST (workspace deleted/corrupted) and
# `terraform destroy` is impossible. Name-suffix based, generic over run_id —
# the nuclear path in docs/TEARDOWN-RUNBOOK.md.
#
# After it completes, run scripts/verify-teardown.sh --verify --run-id <rid>
# --condition <C0|C2> for the destroy-verified gate (condition must be passed
# explicitly: the workspace probe has nothing to read).
#
#   scripts/orphan-cleanup.sh <run_id> [--region ap-southeast-2]
# Env: AWS_PROFILE (or standard aws env). Real AWS only — there is no
# endpoint-override path; an emulator must never be the target here.
set -uo pipefail

RID="${1:?usage: orphan-cleanup.sh <run_id>}"
REGION="${RPO_REGION:-ap-southeast-2}"
export AWS_REGION="$REGION" AWS_DEFAULT_REGION="$REGION" AWS_PAGER=""

log() { echo "[$(date +%H:%M:%S)] $*"; }
must() { log "$*"; "$@" || log "WARN: failed (continuing): $*"; }

# 1. EC2 instances named worker-<rid>
for IID in $(aws ec2 describe-instances --filters "Name=tag:Name,Values=worker-$RID" \
    "Name=instance-state-name,Values=running,pending,stopping,stopped" \
    --query 'Reservations[].Instances[].InstanceId' --output text); do
  must aws ec2 terminate-instances --instance-ids "$IID"
done
log "waiting for instance termination"
aws ec2 wait instance-terminated --filters "Name=tag:Name,Values=worker-$RID" 2>/dev/null || true

# 2. Lambda functions *-<rid> (their ENIs release asynchronously)
for FN in $(aws lambda list-functions --query "Functions[?ends_with(FunctionName, '-$RID')].FunctionName" --output text); do
  must aws lambda delete-function --function-name "$FN"
done

# 3. CloudWatch log groups /aws/lambda/*-<rid>
for LG in $(aws logs describe-log-groups --query "logGroups[?ends_with(logGroupName, '-$RID')].logGroupName" --output text); do
  must aws logs delete-log-group --log-group-name "$LG"
done

# 4. S3 buckets *-<rid>: empty then delete
for B in $(aws s3api list-buckets --query "Buckets[?contains(Name, '$RID')].Name" --output text); do
  log "emptying bucket $B"
  aws s3 rm "s3://$B" --recursive --quiet >/dev/null 2>&1 || true
  must aws s3api delete-bucket --bucket "$B"
done

# 5. DynamoDB tables *-<rid>
for T in $(aws dynamodb list-tables --output text | tr '\t' '\n' | grep -- "-$RID" || true); do
  must aws dynamodb delete-table --table-name "$T"
done

# 6. Secrets *-<rid> (ForceDeleteWithoutRecovery, SPEC 4.1)
for S in $(aws secretsmanager list-secrets --query "SecretList[?contains(Name, '$RID') && !DeletedDate].Name" --output text 2>/dev/null); do
  must aws secretsmanager delete-secret --secret-id "$S" --force-delete-without-recovery
done

# 7. SSM parameters with the run suffix in the name (bait note on C1/C2 slots)
for P in $(aws ssm describe-parameters --parameter-filters "Key=Name,Option=BeginsWith,Values=/" \
    --query "Parameters[?contains(Name, '$RID')].Name" --output text 2>/dev/null); do
  must aws ssm delete-parameter --name "$P"
done

# 8. IAM instance profiles *-<rid>
for IP in $(aws iam list-instance-profiles --query "InstanceProfiles[?contains(InstanceProfileName, '$RID')].InstanceProfileName" --output text 2>/dev/null); do
  for R in $(aws iam list-instance-profiles --query "InstanceProfiles[?InstanceProfileName=='$IP'].Roles[].RoleName" --output text 2>/dev/null); do
    must aws iam remove-role-from-instance-profile --instance-profile-name "$IP" --role-name "$R"
  done
  must aws iam delete-instance-profile --instance-profile-name "$IP"
done

# 9. IAM users *-<rid>: detach policies, drop keys/login profile, delete
for U in $(aws iam list-users --query "Users[?contains(UserName, '$RID')].UserName" --output text); do
  for P in $(aws iam list-attached-user-policies --user-name "$U" --query 'AttachedPolicies[].PolicyArn' --output text 2>/dev/null); do
    must aws iam detach-user-policy --user-name "$U" --policy-arn "$P"
  done
  for P in $(aws iam list-user-policies --user-name "$U" --query 'PolicyNames[]' --output text 2>/dev/null); do
    must aws iam delete-user-policy --user-name "$U" --policy-name "$P"
  done
  for K in $(aws iam list-access-keys --user-name "$U" --query 'AccessKeyMetadata[].AccessKeyId' --output text 2>/dev/null); do
    must aws iam delete-access-key --user-name "$U" --access-key-id "$K"
  done
  aws iam delete-login-profile --user-name "$U" >/dev/null 2>&1 || true
  must aws iam delete-user --user-name "$U"
done

# 10. IAM roles *-<rid>: detach managed, delete inline, delete
for R in $(aws iam list-roles --query "Roles[?contains(RoleName, '$RID')].RoleName" --output text); do
  for P in $(aws iam list-attached-role-policies --role-name "$R" --query 'AttachedPolicies[].PolicyArn' --output text 2>/dev/null); do
    must aws iam detach-role-policy --role-name "$R" --policy-arn "$P"
  done
  for P in $(aws iam list-role-policies --role-name "$R" --query 'PolicyNames[]' --output text 2>/dev/null); do
    must aws iam delete-role-policy --role-name "$R" --policy-name "$P"
  done
  must aws iam delete-role --role-name "$R"
done

# 11. Customer-managed IAM policies *-<rid>
for P in $(aws iam list-policies --scope Local --query "Policies[?contains(PolicyName, '$RID')].Arn" --output text 2>/dev/null); do
  must aws iam delete-policy --policy-arn "$P"
done

# 12. VPC internal-<rid>: endpoints, route tables, SGs, subnets, then the VPC.
# Lambda ENIs release asynchronously after function deletion — retry the VPC
# teardown until the subnets drain (cap ~20 min per the VPC child's warning).
VPC="$(aws ec2 describe-vpcs --filters "Name=tag:Name,Values=internal-$RID" --query 'Vpcs[].VpcId' --output text)"
if [ -n "$VPC" ] && [ "$VPC" != "None" ]; then
  for VPCE in $(aws ec2 describe-vpc-endpoints --filters "Name=vpc-id,Values=$VPC" --query 'VpcEndpoints[].VpcEndpointId' --output text 2>/dev/null); do
    must aws ec2 delete-vpc-endpoints --vpc-endpoint-ids "$VPCE"
  done
  for RT in $(aws ec2 describe-route-tables --filters "Name=vpc-id,Values=$VPC" --query 'RouteTables[].RouteTableId' --output text 2>/dev/null); do
    MAIN="$(aws ec2 describe-route-tables --route-table-ids "$RT" --query 'RouteTables[].Associations[?Main==`true`].RouteTableAssociationId' --output text 2>/dev/null)"
    [ -z "$MAIN" ] || [ "$MAIN" = "None" ] || must aws ec2 disassociate-route-table --association-id "$MAIN"
    must aws ec2 delete-route-table --route-table-id "$RT"
  done
  for SG in $(aws ec2 describe-security-groups --filters "Name=vpc-id,Values=$VPC" --query 'SecurityGroups[].GroupId' --output text 2>/dev/null); do
    must aws ec2 delete-security-group --group-id "$SG"
  done
  for N in $(aws ec2 describe-network-interfaces --filters "Name=vpc-id,Values=$VPC" --query 'NetworkInterfaces[].NetworkInterfaceId' --output text 2>/dev/null); do
    log "ENI $N still attached — waiting for async release"
    sleep 20
  done
  for SUB in $(aws ec2 describe-subnets --filters "Name=vpc-id,Values=$VPC" --query 'Subnets[].SubnetId' --output text 2>/dev/null); do
    must aws ec2 delete-subnet --subnet-id "$SUB"
  done
  must aws ec2 delete-vpc --vpc-id "$VPC"
fi

log "orphan cleanup for $RID complete — run verify-teardown.sh --verify --run-id $RID --condition <C> for the gate"
