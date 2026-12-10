#!/usr/bin/env bash
# Gateway setup for a laptop whose network blocks the Lambda API (SSL "UNEXPECTED_EOF").
#   AWS_REGION=us-east-1 ./gateway/deploy_gateway_cfn.sh [toolsGateway]
#
# What it does: builds the lookup zip, uploads it to S3, creates or updates the Lambda with
# CloudFormation (stack BriefAuditor-lookup-lambda), then runs deploy_gateway.sh with that
# Lambda's ARN, which does the rest (Gateway permission and target).
# Before this: agentcore add gateway ... and agentcore deploy (the Gateway must exist), and
# the Lambda role briefAuditorLookup-role must exist (deploy_gateway.sh step 2 makes it).
# Safe to run again: it updates the stack with the new zip.
set -euo pipefail
GW_NAME="${1:-toolsGateway}"
REGION="${AWS_REGION:-us-east-1}"
FN="${FN:-briefAuditorLookup}"
STACK="${STACK:-BriefAuditor-lookup-lambda}"
HERE="$(cd "$(dirname "$0")" && pwd)"

echo "== a. account, bucket, role"
ACC=$(aws sts get-caller-identity --query Account --output text)
# The CDK bootstrap bucket that agentcore deploy already uses.
BUCKET="${LAMBDA_S3_BUCKET:-cdk-hnb659fds-assets-$ACC-$REGION}"
ROLE_ARN="${LAMBDA_ROLE_ARN:-arn:aws:iam::$ACC:role/${FN}-role}"
aws iam get-role --role-name "${ROLE_ARN##*/}" >/dev/null \
  || { echo "role ${ROLE_ARN##*/} not found: run ./gateway/deploy_gateway.sh once to make it"; exit 1; }
echo "   bucket $BUCKET, role ${ROLE_ARN##*/}"

echo "== b. build and upload the zip"
"$HERE/build_lambda.sh"
KEY="gateway/lookup_lambda-$(date +%s).zip"
aws s3 cp "$HERE/dist/lookup_lambda.zip" "s3://$BUCKET/$KEY" --region "$REGION" >/dev/null
echo "   s3://$BUCKET/$KEY"

echo "== c. Lambda via CloudFormation (stack $STACK; takes about a minute)"
aws cloudformation deploy --stack-name "$STACK" --template-file "$HERE/lambda_stack.yaml" \
  --parameter-overrides "CodeBucket=$BUCKET" "CodeKey=$KEY" "RoleArn=$ROLE_ARN" "FunctionName=$FN" \
  --region "$REGION" --no-fail-on-empty-changeset
FN_ARN=$(aws cloudformation describe-stacks --stack-name "$STACK" --region "$REGION" \
  --query "Stacks[0].Outputs[?OutputKey=='FunctionArn'].OutputValue" --output text)
echo "   $FN_ARN"

echo "== d. Gateway permission and target (deploy_gateway.sh steps 4-6)"
FN_ARN="$FN_ARN" AWS_REGION="$REGION" "$HERE/deploy_gateway.sh" "$GW_NAME"
