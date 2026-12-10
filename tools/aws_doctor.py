"""Check the deployed AWS setup that the Architecture score depends on.

    python -m tools.aws_doctor                  # gateway toolsGateway, runtime "agent"
    python -m tools.aws_doctor --no-call        # skip the live Gateway tool call

What it checks, one line each (OK / WARN / FAIL):
1. the Gateway exists, is READY and uses AWS_IAM auth;
2. its Lambda target (caseLookup) exists and is READY. agentcore.json lists no targets,
   because gateway/deploy_gateway.sh adds the target outside the CloudFormation stack, so
   the file alone cannot tell whether a target is attached;
3. a live tools/call through the Gateway (with this terminal's credentials) returns a
   case_id for a known citation;
4. the runtime is READY, has the Gateway URL env var and the scored tag;
5. the runtime role may call the Gateway and Textract (IAM simulation; if refused, the
   role's own policies, then the deployed CloudFormation template);
6. log/trace delivery is set up for the Gateway and the runtime (Participant guide 3.4).
Why: the pipeline falls back to the local index when the Gateway fails, so a broken
Gateway costs no brief but silently drops the Architecture score. This finds such a fault.
Needs AWS credentials (the terminal you deploy from). Prints no secrets.
"""
import argparse
import json
import os
import sys
from pathlib import Path

import boto3

ROOT = Path(__file__).resolve().parents[1]
SCORED_TAG = ("agent-battleground:scored", "true")


def say(level: str, msg: str):
    print(f"[{level:<4}] {msg}")


def find_gateway(ctl, name: str) -> dict | None:
    """The gateway whose name contains NAME (case ignored), or None."""
    for page in ctl.get_paginator("list_gateways").paginate():
        for g in page["items"]:
            if name.lower() in g["name"].lower():
                return ctl.get_gateway(gatewayIdentifier=g["gatewayId"])
    return None


def find_runtime(ctl, name: str) -> dict | None:
    """The runtime named NAME (or whose name contains it), or None."""
    found = []
    for page in ctl.get_paginator("list_agent_runtimes").paginate():
        found += [r for r in page["agentRuntimes"] if name.lower() in r["agentRuntimeName"].lower()]
    if not found:
        return None
    exact = [r for r in found if r["agentRuntimeName"].lower() == name.lower()]
    r = (exact or found)[0]
    return ctl.get_agent_runtime(agentRuntimeId=r["agentRuntimeId"])


def _err(e: Exception) -> str:
    """The AWS error code of a ClientError (e.g. AccessDenied), else the class name."""
    return getattr(e, "response", {}).get("Error", {}).get("Code") or type(e).__name__


def _role_actions(iam, role_name: str) -> set[str] | None:
    """Every action named in the role's inline and attached policies (None if not readable)."""
    try:
        docs = [iam.get_role_policy(RoleName=role_name, PolicyName=n)["PolicyDocument"]
                for p in iam.get_paginator("list_role_policies").paginate(RoleName=role_name)
                for n in p["PolicyNames"]]
        for p in iam.get_paginator("list_attached_role_policies").paginate(RoleName=role_name):
            for ap in p["AttachedPolicies"]:
                ver = iam.get_policy(PolicyArn=ap["PolicyArn"])["Policy"]["DefaultVersionId"]
                docs.append(iam.get_policy_version(PolicyArn=ap["PolicyArn"], VersionId=ver)["PolicyVersion"]["Document"])
    except Exception:
        return None
    acts = set()
    for d in docs:
        sts = d.get("Statement", [])
        for st in sts if isinstance(sts, list) else [sts]:
            if st.get("Effect") == "Allow":
                a = st.get("Action", [])
                acts.update([a] if isinstance(a, str) else a)
    return acts


def _stack_has(region: str, needle: str) -> bool | None:
    """Does a deployed AgentCore CloudFormation stack template contain `needle`? None if unreadable."""
    try:
        cfn = boto3.client("cloudformation", region_name=region)
        names = [st["StackName"] for p in cfn.get_paginator("list_stacks").paginate(
                     StackStatusFilter=["CREATE_COMPLETE", "UPDATE_COMPLETE", "UPDATE_ROLLBACK_COMPLETE"])
                 for st in p["StackSummaries"] if st["StackName"].startswith("AgentCore-")]
        if not names:
            return None
        return any(needle in json.dumps(cfn.get_template(StackName=n)["TemplateBody"]) for n in names)
    except Exception:
        return None


def check_role(role_arn: str, gateway_arn: str | None, region: str) -> None:
    """Say whether the runtime role may call the Gateway and Textract.

    Tries three ways, as the participant policy may refuse some of them:
    1. IAM policy simulation (exact answer);
    2. read the role's own policies and look for the actions;
    3. look for the action in the deployed AgentCore CloudFormation template (shows the
       grant is deployed, e.g. textract from agentcore/cdk/lib/cdk-stack.ts).
    About 30% of exam briefs are scans (hint 1): without Textract the slower vision model reads them.
    """
    iam = boto3.client("iam")
    wanted = [("bedrock-agentcore:InvokeGateway", gateway_arn), ("textract:DetectDocumentText", None)]
    try:
        for action, res in wanted:
            if action.endswith("InvokeGateway") and not res:
                continue
            r = iam.simulate_principal_policy(PolicySourceArn=role_arn, ActionNames=[action],
                                              **({"ResourceArns": [res]} if res else {}))
            dec = r["EvaluationResults"][0]["EvalDecision"]
            say("OK" if dec == "allowed" else ("FAIL" if res else "WARN"), f"runtime role {action}: {dec} (simulated)")
        return
    except Exception as e:
        sim_err = _err(e)
    acts = _role_actions(iam, role_arn.rsplit("/", 1)[-1])
    for action, _ in wanted:
        svc = action.split(":")[0]
        if acts is not None and (action in acts or f"{svc}:*" in acts or "*" in acts):
            say("OK", f"runtime role {action}: in the role's policies")
            continue
        in_stack = _stack_has(region, action)
        if in_stack:
            say("OK", f"runtime role {action}: granted in the deployed CloudFormation template")
        elif acts is not None or in_stack is False:
            # The Gateway grant may come from a wildcard or another path the template does not spell out.
            say("WARN", f"runtime role {action}: not found in the role's policies or the stack"
                + (" (OCR falls back to the vision model)" if svc == "textract" else ""))
        else:
            say("WARN", f"runtime role {action}: cannot check (simulation {sim_err}; role and stack not readable)")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--gateway", default="toolsGateway")
    ap.add_argument("--runtime", default="agent")
    ap.add_argument("--region", default=os.environ.get("AWS_REGION", "us-east-1"))
    ap.add_argument("--citation", default="412 Dun. Rep. 3d 218", help="a citation that is in the database")
    ap.add_argument("--no-call", action="store_true", help="skip the live Gateway tool call")
    a = ap.parse_args()
    ctl = boto3.client("bedrock-agentcore-control", region_name=a.region)
    bad = 0

    # 1. Gateway
    gw = find_gateway(ctl, a.gateway)
    if not gw:
        say("FAIL", f"no gateway whose name contains '{a.gateway}' in {a.region}")
        return 1
    ok = gw["status"] == "READY" and gw["authorizerType"] == "AWS_IAM"
    bad += not ok
    say("OK" if ok else "FAIL", f"gateway {gw['gatewayId']}: status {gw['status']}, authorizer {gw['authorizerType']}"
        + (f", reasons {gw.get('statusReasons')}" if gw.get("statusReasons") else ""))

    # 2. Targets
    targets = [t for page in ctl.get_paginator("list_gateway_targets").paginate(gatewayIdentifier=gw["gatewayId"])
               for t in page["items"]]
    if not targets:
        bad += 1
        say("FAIL", "the gateway has NO target: run ./gateway/deploy_gateway_cfn.sh (or deploy_gateway.sh) again")
    for t in targets:
        d = ctl.get_gateway_target(gatewayIdentifier=gw["gatewayId"], targetId=t["targetId"])
        lam = (d.get("targetConfiguration", {}).get("mcp", {}).get("lambda", {}) or {}).get("lambdaArn", "?")
        ok = d["status"] == "READY"
        bad += not ok
        say("OK" if ok else "FAIL", f"target {d['name']} ({d['targetId']}): status {d['status']}, lambda {lam.rsplit(':', 1)[-1]}"
            + (f", reasons {d.get('statusReasons')}" if d.get("statusReasons") else ""))

    # 3. Live tool call through the Gateway, with the same client code the runtime uses
    if not a.no_call:
        sys.path.insert(0, str(ROOT / "app" / "agent"))
        os.environ.setdefault("AWS_REGION", a.region)
        try:
            from brief_auditor import gateway as g
            body = g._call(gw["gatewayUrl"], [a.citation])
            res = body.get("results", [])
            hit = next((r for r in res if r.get("found")), None)
            if hit:
                say("OK", f"live tools/call: {a.citation} -> {hit.get('case_id')}")
            else:
                bad += 1
                say("FAIL", f"live tools/call answered but found nothing: {json.dumps(body)[:200]}")
        except Exception as e:
            bad += 1
            say("FAIL", f"live tools/call failed: {type(e).__name__}: {str(e)[:300]}")

    # 4. Runtime
    rt = find_runtime(ctl, a.runtime)
    if not rt:
        bad += 1
        say("FAIL", f"no runtime named '{a.runtime}'")
    else:
        ok = rt["status"] == "READY"
        bad += not ok
        say("OK" if ok else "FAIL", f"runtime {rt['agentRuntimeName']} v{rt['agentRuntimeVersion']}: status {rt['status']}, "
            f"last updated {rt['lastUpdatedAt']:%Y-%m-%d %H:%M:%S %Z}")
        env = rt.get("environmentVariables") or {}
        gw_vars = [k for k in env if k.startswith("AGENTCORE_GATEWAY_") and k.endswith("_URL")]
        if gw_vars and env[gw_vars[0]] == gw["gatewayUrl"]:
            say("OK", f"runtime env {gw_vars[0]} points at this gateway")
        elif gw_vars:
            bad += 1
            say("FAIL", f"runtime env {gw_vars[0]} points at a DIFFERENT gateway URL")
        else:
            bad += 1
            say("FAIL", "runtime has no AGENTCORE_GATEWAY_*_URL env var: every lookup uses the local index")
        if env.get("GATEWAY_MODE") == "off":
            bad += 1
            say("FAIL", "runtime env GATEWAY_MODE=off")
        try:
            tags = ctl.list_tags_for_resource(resourceArn=rt["agentRuntimeArn"]).get("tags", {})
            ok = tags.get(SCORED_TAG[0]) == SCORED_TAG[1]
            bad += not ok
            say("OK" if ok else "FAIL", f"runtime tag {SCORED_TAG[0]}={tags.get(SCORED_TAG[0])}")
        except Exception as e:
            say("WARN", f"could not read runtime tags: {type(e).__name__}")

        # 5. May the runtime role call the Gateway and Textract?
        check_role(rt["roleArn"], gw["gatewayArn"] if gw else None, a.region)

    # 6. Log and trace delivery (Participant guide 3.4)
    try:
        logs = boto3.client("logs", region_name=a.region)
        srcs = [s for page in logs.get_paginator("describe_delivery_sources").paginate() for s in page["deliverySources"]]
        dels = [d for page in logs.get_paginator("describe_deliveries").paginate() for d in page["deliveries"]]
        for label, arn in (("gateway", gw["gatewayArn"]), ("runtime", rt["agentRuntimeArn"] if rt else None)):
            if not arn:
                continue
            mine = [s for s in srcs if arn in (s.get("resourceArns") or [])]
            types = sorted({s.get("logType") for s in mine if any(d["deliverySourceName"] == s["name"] for d in dels)})
            ok = bool(types)
            say("OK" if ok else "WARN", f"{label} log/trace delivery: {', '.join(types) if types else 'NONE (guide 3.4)'}")
    except Exception as e:
        say("WARN", f"could not read log deliveries: {type(e).__name__}")

    print("\nall checks passed" if not bad else f"\n{bad} check(s) failed")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
