"""Turn on log and trace delivery for the Gateway and the runtime (Participant guide 3.4).

    python -m tools.enable_observability            # show what would be done (changes nothing)
    python -m tools.enable_observability --apply    # do it

What it does, for the Gateway (toolsGateway) and the runtime (agent):
1. asks CloudWatch which log types bedrock-agentcore can deliver for each resource;
2. APPLICATION_LOGS -> a CloudWatch log group /aws/vendedlogs/bedrock-agentcore/<kind>/
   APPLICATION_LOGS/<id>; TRACES -> X-Ray;
3. makes sure X-Ray traces go to CloudWatch (Transaction Search). That is account-wide, so
   it is done only if it is not on already.
Why: tools/aws_doctor.py found no delivery for either resource. Architecture is the share
of tool calls that go through the Gateway, and without Gateway traces those calls may not
be visible to the scorer. Safe to run again: existing sources, destinations and deliveries
are kept. If the console way in guide 3.4 differs from this, follow the guide.
Needs AWS credentials (the terminal you deploy from). Prints no secrets.
"""
import argparse
import json
import os

import boto3
from botocore.exceptions import ClientError

from tools.aws_doctor import find_gateway, find_runtime

DEFAULT_TYPES = {"APPLICATION_LOGS": "CWL", "TRACES": "XRAY"}


def supported(logs, resource_type: str) -> dict[str, str]:
    """{logType: destination type} that bedrock-agentcore supports for this resource type.

    Falls back to APPLICATION_LOGS -> CWL and TRACES -> XRAY if the templates cannot be read.
    """
    out: dict[str, str] = {}
    try:
        for page in logs.get_paginator("describe_configuration_templates").paginate(service="bedrock-agentcore"):
            for t in page.get("configurationTemplates", []):
                if t.get("resourceType", "").upper() != resource_type.upper():
                    continue
                lt, dt = t.get("logType"), t.get("deliveryDestinationType")
                if lt in DEFAULT_TYPES and dt == DEFAULT_TYPES[lt]:
                    out[lt] = dt
    except ClientError as e:
        print(f"   (could not read delivery templates: {e.response['Error']['Code']}; using defaults)")
    return out or dict(DEFAULT_TYPES)


def ensure_transaction_search(region: str, account: str, apply: bool):
    """Send X-Ray trace segments to CloudWatch Logs (needed for TRACES delivery to show)."""
    xray = boto3.client("xray", region_name=region)
    try:
        cur = xray.get_trace_segment_destination()
    except ClientError as e:
        print(f"[WARN] cannot read the X-Ray segment destination: {e.response['Error']['Code']}")
        return
    if cur.get("Destination") == "CloudWatchLogs":
        print(f"[OK  ] X-Ray traces already go to CloudWatch Logs ({cur.get('Status')})")
        return
    print(f"[TODO] X-Ray traces go to {cur.get('Destination')}: switch to CloudWatch Logs (Transaction Search)")
    if not apply:
        return
    policy = {"Version": "2012-10-17", "Statement": [{
        "Sid": "TransactionSearchXRayAccess", "Effect": "Allow",
        "Principal": {"Service": "xray.amazonaws.com"}, "Action": "logs:PutLogEvents",
        "Resource": [f"arn:aws:logs:{region}:{account}:log-group:aws/spans:*",
                     f"arn:aws:logs:{region}:{account}:log-group:/aws/application-signals/data:*"],
        "Condition": {"ArnLike": {"aws:SourceArn": f"arn:aws:xray:{region}:{account}:*"},
                      "StringEquals": {"aws:SourceAccount": account}}}]}
    boto3.client("logs", region_name=region).put_resource_policy(
        policyName="TransactionSearchXRayAccess", policyDocument=json.dumps(policy))
    xray.update_trace_segment_destination(Destination="CloudWatchLogs")
    print("       done")


def ensure_delivery(logs, kind: str, rid: str, arn: str, log_type: str, dest_type: str,
                    region: str, account: str, apply: bool):
    """One delivery source -> destination -> delivery, skipping the parts that exist."""
    src = f"{rid}-{log_type}"[:60]
    dst = f"{rid}-{log_type}-dest"[:60]
    sources = {s["name"]: s for p in logs.get_paginator("describe_delivery_sources").paginate() for s in p["deliverySources"]}
    deliveries = [d for p in logs.get_paginator("describe_deliveries").paginate() for d in p["deliveries"]]
    mine = [s["name"] for s in sources.values() if arn in (s.get("resourceArns") or []) and s.get("logType") == log_type]
    if any(d["deliverySourceName"] in mine for d in deliveries):
        print(f"[OK  ] {kind} {log_type}: delivery exists")
        return
    print(f"[TODO] {kind} {log_type} -> {dest_type}")
    if not apply:
        return
    if not mine:
        logs.put_delivery_source(name=src, resourceArn=arn, logType=log_type)
        mine = [src]
    if dest_type == "CWL":
        group = f"/aws/vendedlogs/bedrock-agentcore/{kind}/{log_type}/{rid}"
        try:
            logs.create_log_group(logGroupName=group)
        except ClientError as e:
            if e.response["Error"]["Code"] != "ResourceAlreadyExistsException":
                raise
        dest = logs.put_delivery_destination(
            name=dst, deliveryDestinationType="CWL",
            deliveryDestinationConfiguration={"destinationResourceArn": f"arn:aws:logs:{region}:{account}:log-group:{group}"})
    else:
        dest = logs.put_delivery_destination(name=dst, deliveryDestinationType=dest_type)
    logs.create_delivery(deliverySourceName=mine[0], deliveryDestinationArn=dest["deliveryDestination"]["arn"])
    print("       done")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--gateway", default="toolsGateway")
    ap.add_argument("--runtime", default="agent")
    ap.add_argument("--region", default=os.environ.get("AWS_REGION", "us-east-1"))
    ap.add_argument("--apply", action="store_true", help="make the changes (default: only show them)")
    a = ap.parse_args()
    account = boto3.client("sts", region_name=a.region).get_caller_identity()["Account"]
    ctl = boto3.client("bedrock-agentcore-control", region_name=a.region)
    logs = boto3.client("logs", region_name=a.region)
    gw, rt = find_gateway(ctl, a.gateway), find_runtime(ctl, a.runtime)
    targets = []
    if gw:
        targets.append(("gateway", "GATEWAY", gw["gatewayId"], gw["gatewayArn"]))
    if rt:
        targets.append(("runtime", "RUNTIME", rt["agentRuntimeId"], rt["agentRuntimeArn"]))
    if not targets:
        print("no gateway or runtime found")
        return 1
    failed = 0
    ensure_transaction_search(a.region, account, a.apply)
    for kind, rtype, rid, arn in targets:
        for log_type, dest_type in supported(logs, rtype).items():
            try:
                ensure_delivery(logs, kind, rid, arn, log_type, dest_type, a.region, account, a.apply)
            except ClientError as e:
                failed += 1
                print(f"[FAIL] {kind} {log_type}: {e.response['Error']['Code']}: {e.response['Error']['Message'][:200]}")
    if not a.apply:
        print("\nNothing changed. Run again with --apply to make the [TODO] changes.")
    elif failed:
        print(f"\n{failed} step(s) failed: the participant policy may not allow them; use the console steps in guide 3.4.")
    else:
        print("\nDone. Check again with: python -m tools.aws_doctor --no-call")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
