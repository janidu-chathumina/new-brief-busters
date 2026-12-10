#!/usr/bin/env bash
# Day 1: put the case-database lookup behind AgentCore Gateway (IAM auth) as a Lambda target.
#
# What it does: builds the lookup Lambda, creates or updates it, lets the Gateway call it,
# and adds it to the Gateway as the target that serves the `lookup_citations` tool.
# Why: Architecture (15% of the score) is the share of tool calls that go through
# AgentCore Gateway. IAM auth is used because a Gateway with no authorizer gets a
# Security penalty. Safe to run again: each step updates what already exists.
#
# Before this, in the scaffold folder (run these yourself in the IDE terminal):
#   agentcore add gateway --name toolsGateway --protocol-type MCP --authorizer-type AWS_IAM
#   agentcore deploy          # creates the gateway, lets the runtime call it, injects
#                             # AGENTCORE_GATEWAY_TOOLSGATEWAY_URL into the runtime
# Then:  ./gateway/deploy_gateway.sh toolsGateway
#
# NOT TESTED AGAINST AWS YET. Check each step's output.
# If the participant policy refuses iam:CreateRole or lambda:CreateFunction, ask the
# facilitators which role to use, and set LAMBDA_ROLE_ARN to it.
#
# Stop on any error, on an unset variable, or on a failed command in a pipe.
set -euo pipefail
# Settings: Gateway name (1st argument), AWS region (required), Lambda name, target name.
# FN and TARGET can be changed with env vars.
GW_NAME="${1:-toolsGateway}"
REGION="${AWS_REGION:?set AWS_REGION}"
FN="${FN:-briefAuditorLookup}"
TARGET="${TARGET:-caseLookup}"
HERE="$(cd "$(dirname "$0")" && pwd)"

# Step 1: build the zip (handler + brief_auditor code + cases.jsonl).
echo "== 1. build the Lambda package"
"$HERE/build_lambda.sh"
ZIP="$HERE/dist/lookup_lambda.zip"

# Step 2: the IAM role the Lambda runs as. Skip if LAMBDA_ROLE_ARN is given.
# Otherwise reuse the role "<FN>-role" if it exists, or create it.
echo "== 2. Lambda execution role"
if [ -z "${LAMBDA_ROLE_ARN:-}" ]; then
  ROLE_NAME="${FN}-role"
  # get-role prints the role ARN if the role exists; it fails if not, so we create it.
  if ! LAMBDA_ROLE_ARN=$(aws iam get-role --role-name "$ROLE_NAME" --query Role.Arn --output text 2>/dev/null); then
    # create-role: the trust policy lets only the Lambda service use (assume) this role.
    LAMBDA_ROLE_ARN=$(aws iam create-role --role-name "$ROLE_NAME" --query Role.Arn --output text \
      --assume-role-policy-document '{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"lambda.amazonaws.com"},"Action":"sts:AssumeRole"}]}')
    # Basic execution policy: only lets the Lambda write its logs to CloudWatch.
    aws iam attach-role-policy --role-name "$ROLE_NAME" \
      --policy-arn arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole
    # A new IAM role takes a few seconds to be usable; create-function fails without this wait.
    echo "   waiting for the new role to propagate..."; sleep 12
  fi
fi
echo "   $LAMBDA_ROLE_ARN"

# Step 3: create the Lambda function, or upload the new zip if it already exists.
# arm64 is cheaper than x86; 15 s timeout and 1024 MB memory are enough to load
# cases.jsonl on a cold start (the first call to a new Lambda container).
echo "== 3. Lambda function $FN (python3.12, arm64)"
# FN_ARN set: the Lambda was made elsewhere (for example in AWS CloudShell, when the
# laptop network blocks the Lambda API), so skip this step and use that ARN.
if [ -n "${FN_ARN:-}" ]; then
  echo "   using FN_ARN=$FN_ARN (step skipped)"
else
# LAMBDA_S3_BUCKET set: upload the zip to S3 first and point Lambda at it. Use this when a
# corporate proxy breaks the direct upload (SSL "UNEXPECTED_EOF"); S3 uploads still work.
if [ -n "${LAMBDA_S3_BUCKET:-}" ]; then
  KEY="gateway/lookup_lambda-$(date +%s).zip"
  aws s3 cp "$ZIP" "s3://$LAMBDA_S3_BUCKET/$KEY" --region "$REGION" >/dev/null
  echo "   uploaded to s3://$LAMBDA_S3_BUCKET/$KEY"
  CODE_UPDATE=(--s3-bucket "$LAMBDA_S3_BUCKET" --s3-key "$KEY")
  CODE_CREATE=(--code "S3Bucket=$LAMBDA_S3_BUCKET,S3Key=$KEY")
else
  CODE_UPDATE=(--zip-file "fileb://$ZIP")
  CODE_CREATE=(--zip-file "fileb://$ZIP")
fi
if aws lambda get-function --function-name "$FN" --region "$REGION" >/dev/null 2>&1; then
  aws lambda update-function-code --function-name "$FN" "${CODE_UPDATE[@]}" --region "$REGION" >/dev/null
else
  aws lambda create-function --function-name "$FN" --runtime python3.12 --architectures arm64 \
    --handler lambda_function.lambda_handler "${CODE_CREATE[@]}" --role "$LAMBDA_ROLE_ARN" \
    --timeout 15 --memory-size 1024 --region "$REGION" >/dev/null
fi
# Wait until the create/update has finished, then read the function ARN for later steps.
aws lambda wait function-updated --function-name "$FN" --region "$REGION"
FN_ARN=$(aws lambda get-function --function-name "$FN" --region "$REGION" --query Configuration.FunctionArn --output text)
echo "   $FN_ARN"
fi

# Step 4: find the Gateway that `agentcore deploy` created (its name contains GW_NAME).
echo "== 4. find gateway $GW_NAME"
GATEWAY_ID=$(aws bedrock-agentcore-control list-gateways --region "$REGION" \
  --query "items[?contains(name,'$GW_NAME')].gatewayId | [0]" --output text)
[ "$GATEWAY_ID" != "None" ] || { echo "gateway $GW_NAME not found: run agentcore add gateway + agentcore deploy first"; exit 1; }
# Check the authorizer: it must be AWS_IAM, or the Security score is capped.
AUTH=$(aws bedrock-agentcore-control get-gateway --gateway-identifier "$GATEWAY_ID" --region "$REGION" --query authorizerType --output text)
echo "   $GATEWAY_ID (authorizer: $AUTH)"
[ "$AUTH" = "AWS_IAM" ] || echo "   WARNING: authorizer is $AUTH, not AWS_IAM -> Security capped at 50. Recreate with --authorizer-type AWS_IAM."
# The Gateway's own IAM role: the Gateway uses it when it calls the Lambda.
GW_ROLE_ARN=$(aws bedrock-agentcore-control get-gateway --gateway-identifier "$GATEWAY_ID" --region "$REGION" --query roleArn --output text)

# Step 5: give the Gateway role permission to invoke only this one Lambda (least privilege).
# "${GW_ROLE_ARN##*/}" takes the role name from the end of the role ARN.
echo "== 5. allow the gateway role to invoke the Lambda"
aws iam put-role-policy --role-name "${GW_ROLE_ARN##*/}" --policy-name "invoke-${FN}" \
  --policy-document "{\"Version\":\"2012-10-17\",\"Statement\":[{\"Effect\":\"Allow\",\"Action\":\"lambda:InvokeFunction\",\"Resource\":\"$FN_ARN\"}]}"
# A new IAM policy takes a few seconds to apply. Without this wait, step 6 fails with
# "Gateway execution role lacks permission to invoke Lambda function".
echo "   waiting for the new policy to propagate..."; sleep 20

# Step 6: register the Lambda as a Gateway target with the tool schema (tool_schema.json).
# SCHEMA = the schema file as one line of JSON; CFG = the target configuration.
echo "== 6. gateway target $TARGET"
SCHEMA=$(python3 -c "import json;print(json.dumps(json.load(open('$HERE/tool_schema.json'))))")
CFG="{\"mcp\":{\"lambda\":{\"lambdaArn\":\"$FN_ARN\",\"toolSchema\":{\"inlinePayload\":$SCHEMA}}}}"
# Look for a target with this name, so we update it instead of making a duplicate.
EXISTING=$(aws bedrock-agentcore-control list-gateway-targets --gateway-identifier "$GATEWAY_ID" --region "$REGION" \
  --query "items[?name=='$TARGET'].targetId | [0]" --output text)
# GATEWAY_IAM_ROLE: the Gateway calls the Lambda with its own IAM role (from step 5).
if [ "$EXISTING" = "None" ] || [ -z "$EXISTING" ]; then
  aws bedrock-agentcore-control create-gateway-target --gateway-identifier "$GATEWAY_ID" --name "$TARGET" \
    --target-configuration "$CFG" \
    --credential-provider-configurations '[{"credentialProviderType":"GATEWAY_IAM_ROLE"}]' --region "$REGION"
else
  aws bedrock-agentcore-control update-gateway-target --gateway-identifier "$GATEWAY_ID" --target-id "$EXISTING" \
    --name "$TARGET" --target-configuration "$CFG" \
    --credential-provider-configurations '[{"credentialProviderType":"GATEWAY_IAM_ROLE"}]' --region "$REGION"
fi

# Print the manual follow-up steps.
echo
echo "Done. Next:"
echo " - Turn on Gateway logs and tracing (Participant technical guide, section 3.4)."
echo " - Redeploy the runtime, invoke one practice brief, and check the agent log line 'gateway': 'ok'."
echo " - The tool name the agent sees is ${TARGET}___lookup_citations."
