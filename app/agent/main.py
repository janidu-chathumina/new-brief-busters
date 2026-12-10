"""AgentCore entrypoint for Brief Auditor (the door every request comes in through).

What it does: AgentCore Runtime calls `invoke` once per request. We hand the request to
`brief_auditor.pipeline.audit`, which runs every step (fetch -> extract -> find citations
-> lookup -> code checks -> AI judge -> assemble) and gives back one finished JSON object.

Why it exists: it replaces the Strands template's parse_payload / streaming handler.
- The payload IS the request object ({task, request_id, brief_url, brief_format, as_of}).
  There is no "prompt" field. The template's parse_payload would reject our requests
  (hidden trap 1 in the playbook).
- The handler RETURNS one JSON object. It does not yield or stream. The contract says
  the whole response body must be a single JSON object (hidden trap 2).
- Second input shape, for the judged exam: a chat message {"prompt": "..."} (no request
  fields). It goes to the chat agent (brief_auditor/chat.py), which streams its answer
  and uses AgentCore Memory across sessions. Only the input shape decides which path runs.
"""
import logging
import os

from bedrock_agentcore.runtime import BedrockAgentCoreApp

from brief_auditor.casedb import get_db
from brief_auditor.pipeline import audit

# Log level comes from the environment so we can turn on DEBUG without a code change.
logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"))
app = BedrockAgentCoreApp()

# Load the case database at import time so it is ready before the first request (cold start).
# Every exam case is a new session, so this saves the ~9 MB load on the request's own clock.
try:
    get_db()
except Exception as e:  # the pipeline retries on first request and abstains if it still fails
    # We only warn here: crashing at import would kill the whole runtime, and then even
    # the safe "abstain" answer could not be sent.
    logging.getLogger(__name__).warning("case db not loaded at import: %s", e)


def _warm_up() -> None:
    """Load the request path's heavy libraries now, at start-up, not on a request's clock.

    In the exam logs the slow briefs were the cold ones: fetch 2 s (vs 0.1), extract 8-15 s
    (vs 0.8), Gateway 7-9 s (vs 2-4), because pymupdf, httpx, Strands, the MCP/SigV4
    client and boto3 were first imported inside the request. They set the p95 latency
    (Speed score). No network call is made here; every step may fail without harm.
    """
    steps = [
        ("pymupdf", lambda: __import__("pymupdf").open().new_page().get_text()),
        ("httpx", lambda: __import__("httpx")),
        ("strands", lambda: (__import__("strands"), __import__("strands.models", fromlist=["BedrockModel"]))),
        ("mcp", lambda: (__import__("mcp_proxy_for_aws.client", fromlist=["x"]),
                         __import__("strands.tools.mcp", fromlist=["MCPClient"]))),
        ("judge schema", lambda: __import__("brief_auditor.judge", fromlist=["x"])._judgement_model()),
        ("boto3", lambda: __import__("boto3").client("textract", region_name=os.environ.get("AWS_REGION", "us-east-1"))),
    ]
    for name, step in steps:
        try:
            step()
        except Exception as e:  # warm-up is only a speed-up; never fail start-up
            logging.getLogger(__name__).info("warm-up %s skipped: %s", name, type(e).__name__)


_warm_up()


@app.entrypoint
def invoke(payload, context=None):
    """Handle one request: a batch audit request object, or a chat message.

    Takes: `payload` (a dict) and `context`, the AgentCore call context (the chat path
    reads its session ID).
    Returns, for a request object: one dict, the full response body: {"items": [...],
    "summary": ...} or the abstain shape {"items": [], "abstain": true, "abstain_reason":
    ...}. For a chat message ({"prompt": ...}): an async generator of text chunks, which
    the runtime streams.

    Why: we `return` (never `yield`) so the body is exactly one JSON object. A payload
    that is not a dict is turned into {} so the pipeline answers with a clean abstain
    instead of crashing (broken output scores 0; an abstain scores 0.3).
    """
    if is_chat(payload):
        # Chat message ({"prompt": ...}): stream the chat agent's answer (judged exam).
        # Imported here so the batch audit never loads the chat code (faster cold start).
        from brief_auditor.chat import stream
        return stream(payload, context)  # an async generator: the runtime streams it
    return audit(payload if isinstance(payload, dict) else {})


def is_chat(payload) -> bool:
    """True for a chat message: a dict with a "prompt" text and no audit request fields.

    Why: the runtime answers two input shapes. A request object ({task, brief_url, as_of})
    has no "prompt" and always gets the batch audit (one JSON object). Only the shape of
    the input decides, never who is calling.
    """
    return (isinstance(payload, dict) and isinstance(payload.get("prompt"), str)
            and "brief_url" not in payload and "task" not in payload)


if __name__ == "__main__":
    # Local run: starts the same HTTP server AgentCore uses, for testing on a laptop.
    app.run()
