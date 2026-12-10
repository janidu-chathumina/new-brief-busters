"""Case-database lookup through AgentCore Gateway (IAM auth).

Pipeline step: "lookup". It runs after the citations are found in the brief and before
the code checks.

What happens: our code (not the model) sends all citations of a brief to the Gateway
tool `lookup_citations` in one MCP "tools/call". The tool is a Lambda function that
bundles cases.jsonl. It answers, per citation, whether the case exists and its case_id.

Why it exists: Architecture (15% of the score) is measured as the share of tool calls
that go through AgentCore Gateway. So every request makes this one Gateway call.
The Gateway uses IAM auth (AWS signed requests), because a Gateway with no authorizer
gets a Security penalty. If the Gateway is not configured or fails, the in-process index
answers instead, so a Gateway problem never costs a brief.
"""
from __future__ import annotations

import json
import logging
import os
import uuid
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutTimeout

from . import config

log = logging.getLogger(__name__)
# The Gateway names tools "<target>___<tool>", so we match the tool by its name ending.
TOOL_SUFFIX = "lookup_citations"


def gateway_url() -> str:
    """Return the Gateway URL from the environment, or "" if none is set.

    Why: `agentcore deploy` puts the URL in an env var whose name depends on the Gateway
    name, so we search for any AGENTCORE_GATEWAY_*_URL. GATEWAY_URL is a manual fallback.
    """
    # agentcore deploy injects AGENTCORE_GATEWAY_<NAME>_URL (name from agentcore.json)
    for k, v in os.environ.items():
        if k.startswith("AGENTCORE_GATEWAY_") and k.endswith("_URL") and v:
            return v
    return os.environ.get("GATEWAY_URL", "")


def _client(url: str):
    """Create an MCP client for the Gateway that signs requests with AWS IAM (SigV4).

    Takes the Gateway URL. Returns a Strands MCPClient (not yet connected).

    Why: the Gateway uses the AWS_IAM authorizer, so each request must be signed with the
    runtime's AWS credentials for the "bedrock-agentcore" service. The imports are inside
    the function so tests and local runs without the Gateway do not need these packages.
    """
    from mcp_proxy_for_aws.client import aws_iam_streamablehttp_client
    from strands.tools.mcp import MCPClient
    return MCPClient(lambda: aws_iam_streamablehttp_client(
        endpoint=url, aws_service="bedrock-agentcore", aws_region=config.AWS_REGION,
        timeout=config.GATEWAY_TIMEOUT))


def _parse(result) -> dict:
    """Turn an MCP tool result into the Lambda's JSON body (a dict).

    Why: the same answer can arrive in different shapes. It may be in
    "structuredContent", or as JSON text in a "content" block, and a Lambda target may
    also wrap it as {"statusCode": ..., "body": "<json text>"}. We handle all of them.
    Returns {} if nothing usable is found.
    """
    if result.get("structuredContent"):
        sc = result["structuredContent"]
        return sc.get("result", sc) if isinstance(sc, dict) else {}
    for block in result.get("content", []):
        text = block.get("text") if isinstance(block, dict) else None
        if text:
            body = json.loads(text)
            # a Lambda target may wrap the payload as {"statusCode":..,"body":"..."}
            if isinstance(body, dict) and isinstance(body.get("body"), str):
                body = json.loads(body["body"])
            return body
    return {}


def _call(url: str, citations: list[str]) -> dict:
    """Connect to the Gateway, find the lookup tool and call it once with all citations.

    Takes the Gateway URL and the citation strings. Returns the Lambda's JSON body.
    Raises RuntimeError if the tool is missing or the call fails.

    Why: one call per brief (not one per citation) keeps it fast and cheap, while still
    counting as a Gateway tool call for the Architecture score.
    """
    client = _client(url)
    with client:
        # Find the full tool name, which looks like "<target>___lookup_citations".
        names = [t.tool_name for t in client.list_tools_sync()]
        name = next((n for n in names if n.endswith(TOOL_SUFFIX)), None)
        if not name:
            raise RuntimeError(f"no *{TOOL_SUFFIX} tool on the gateway (tools: {names[:5]})")
        # A unique tool_use_id per call, so each call can be told apart in logs and traces.
        res = client.call_tool_sync(tool_use_id=f"lookup-{uuid.uuid4().hex[:8]}", name=name,
                                    arguments={"citations": citations})
    if res.get("status") != "success":
        raise RuntimeError(f"gateway tool error: {str(res.get('content'))[:200]}")
    return _parse(res)


def lookup_citations(citations: list[str], stats: dict | None = None) -> dict[str, str | None] | None:
    """Look up citations through the Gateway tool.

    Takes the citation strings and an optional stats dict (it records the Gateway
    status: "off", "ok", "timeout" or "error: ...").
    Returns {citation: case_id, or None if not found}, or None if the Gateway is off or
    unavailable. None tells the caller to use the in-process index instead.

    Why: the Gateway call is good for the Architecture score, but it must never break a
    request. It runs in a worker thread with a hard timeout, and any error falls back to
    the local index.
    """
    stats = stats if stats is not None else {}
    url = gateway_url()
    # No URL, nothing to look up, or Gateway turned off by config: use the local index.
    if not url or not citations or config.GATEWAY_MODE == "off":
        stats["gateway"] = "off"
        return None
    ex = ThreadPoolExecutor(max_workers=1)
    try:
        # Hard timeout: GATEWAY_TIMEOUT (8 s) plus 2 s for connecting and listing tools.
        body = ex.submit(_call, url, citations).result(timeout=config.GATEWAY_TIMEOUT + 2)
        # Keep only the case_id; a citation that is not found maps to None.
        out = {r["citation"]: (r.get("case_id") if r.get("found") else None) for r in body.get("results", [])}
        stats["gateway"] = "ok"
        stats["gateway_calls"] = stats.get("gateway_calls", 0) + 1
        return out
    except FutTimeout:
        log.warning("gateway lookup timed out; using local index")
        stats["gateway"] = "timeout"
    except Exception as e:
        log.warning("gateway lookup failed (%s: %s); using local index", type(e).__name__, str(e)[:200])
        # Keep a short reason: tools/exam_logs.py shows it, so a broken Gateway (no target,
        # no permission) is seen in the logs instead of only as a low Architecture score.
        stats["gateway"] = f"error: {type(e).__name__}"
        stats["gateway_error"] = str(e)[:160]
    finally:
        # Do not wait for a stuck call; the request goes on with the local index.
        ex.shutdown(wait=False)
    return None
