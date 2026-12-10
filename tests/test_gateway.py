"""Tests for the Gateway lookup (app/agent/brief_auditor/gateway.py) and its Lambda target.

The agent looks every citation of a brief up through the AgentCore Gateway tool
`lookup_citations`, one tools/call per citation in one MCP session. The Gateway passes it to a small Lambda
(gateway/lambda_function.py) that has its own copy of cases.jsonl and answers
"found / not found, which case" for each citation.

Why these tests matter:
- The Architecture score counts tool calls that go through the Gateway, so the call must
  really happen, for every citation use.
- If the Gateway is missing, slow or down, the agent must fall back to its own copy of the
  database. A Gateway problem must never cost us a brief.
- The Lambda must work on its own and keep its answer small (metadata only, no ruling text).

No AWS here: `FakeMCP` stands in for the real MCP client, and the Lambda is imported and
called as a plain Python function.
"""
import json
import sys
import time
import types

import pytest

from brief_auditor import config, gateway
from brief_auditor.citations import find_items
from conftest import doc_of


class FakeTool:
    """A fake MCP tool entry: only has the `tool_name` the client code reads."""

    def __init__(self, name):
        self.tool_name = name


class FakeMCP:
    """Stands in for strands MCPClient: records calls, answers like the Lambda target.

    It lists one tool with the Gateway's "<target>___<tool>" name, saves every call in
    `FakeMCP.calls`, and answers from the given database in the Lambda's JSON format. With
    fail=True it raises ConnectionError, to act like a Gateway that is down.
    """
    calls = []

    def __init__(self, db, fail=False):
        self.db, self.fail = db, fail

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def list_tools_sync(self):
        # the real Gateway adds the target name in front: "caseLookup___lookup_citations"
        return [FakeTool("caseLookup___lookup_citations")]

    def call_tool_sync(self, tool_use_id, name, arguments):
        FakeMCP.calls.append((name, arguments))
        if self.fail:
            raise ConnectionError("gateway down")
        res = []
        for c in arguments["citations"]:
            r = self.db.lookup_cite(c)
            res.append({"citation": c, "found": bool(r), **({"case_id": r["case_id"]} if r else {})})
        # same shape as a real MCP tool result: the Lambda's JSON body as text in "content"
        return {"status": "success", "toolUseId": tool_use_id,
                "content": [{"text": json.dumps({"results": res})}]}


@pytest.fixture()
def gw_env(monkeypatch):
    """Turn the Gateway on with a fake URL, and clear the record of earlier fake calls.

    The URL comes in the env var that `agentcore deploy` injects
    (AGENTCORE_GATEWAY_<NAME>_URL), so the tests use the same path as the real runtime.
    """
    monkeypatch.setenv("AGENTCORE_GATEWAY_TOOLSGATEWAY_URL", "https://gw.example/mcp")
    monkeypatch.setattr(config, "GATEWAY_MODE", "on")
    FakeMCP.calls = []


def test_gateway_url_from_injected_env(gw_env):
    """The Gateway URL is read from the AGENTCORE_GATEWAY_..._URL env var.

    If this fails, the agent would never call the Gateway and lose Architecture credit.
    """
    assert gateway.gateway_url() == "https://gw.example/mcp"


def test_lookup_through_gateway(gw_env, monkeypatch, tiny_db):
    """One Gateway call answers for both citations: Harlow is "a", 358 Dun. 42 is not found.

    Stats show "ok" and exactly one call, and the call used the Gateway's full tool name.
    """
    # replace the real IAM-signed MCP client with the fake one
    monkeypatch.setattr(gateway, "_client", lambda url: FakeMCP(tiny_db))
    stats = {}
    out = gateway.lookup_citations(["412 Dun. Rep. 3d 218", "358 Dun. 42"], stats)
    assert out == {"412 Dun. Rep. 3d 218": "a", "358 Dun. 42": None}
    # one tools/call per citation (Architecture counts Gateway tool calls)
    assert stats["gateway"] == "ok" and stats["gateway_calls"] == 2
    assert [c[1]["citations"] for c in FakeMCP.calls] == [["412 Dun. Rep. 3d 218"], ["358 Dun. 42"]]
    assert FakeMCP.calls[0][0] == "caseLookup___lookup_citations"


def test_slow_gateway_batches_the_rest(gw_env, monkeypatch, tiny_db):
    """Past the time budget, the citations left go in one batched call (no timeout)."""
    monkeypatch.setattr(gateway, "_client", lambda url: FakeMCP(tiny_db))
    monkeypatch.setattr(config, "GATEWAY_PER_CITE_BUDGET", -1)  # budget already spent
    stats = {}
    cites = ["412 Dun. Rep. 3d 218", "358 Dun. 42", "112 Dun. App. 119"]
    out = gateway.lookup_citations(cites, stats)
    assert set(out) == set(cites) and stats["gateway_calls"] == 1
    assert FakeMCP.calls[0][1]["citations"] == cites


def test_gateway_failure_falls_back(gw_env, monkeypatch, tiny_db):
    """When the Gateway call fails, lookup returns None and stats record the error.

    None tells the pipeline to keep the local index answer, so a Gateway outage never costs
    a brief.
    """
    monkeypatch.setattr(gateway, "_client", lambda url: FakeMCP(tiny_db, fail=True))
    stats = {}
    assert gateway.lookup_citations(["412 Dun. Rep. 3d 218"], stats) is None
    assert stats["gateway"].startswith("error")
    assert stats["gateway_error"]  # the reason is kept for the exam logs


def test_no_gateway_configured(monkeypatch):
    """With no Gateway URL set at all, lookup returns None and stats say "off".

    This is the laptop case: the agent must still work, using only its local index.
    """
    # remove every Gateway URL env var, so no Gateway is configured
    for k in list(__import__("os").environ):
        if k.startswith("AGENTCORE_GATEWAY_") or k == "GATEWAY_URL":
            monkeypatch.delenv(k)
    stats = {}
    assert gateway.lookup_citations(["412 Dun. Rep. 3d 218"], stats) is None and stats["gateway"] == "off"


def test_pipeline_reconcile(gw_env, monkeypatch, tiny_db):
    """The pipeline looks up every citation use of the brief, in brief order.

    Harlow's main and parallel citations are both sent, plus Pemberton: three citations,
    one tools/call each. Every use is looked up, not just one per item.
    """
    from brief_auditor.pipeline import reconcile_with_gateway
    monkeypatch.setattr(gateway, "_client", lambda url: FakeMCP(tiny_db))
    items = find_items(doc_of("Harlow v. Benning, 412 Dun. Rep. 3d 218, 220; 112 Dun. App. 119. "
                              "Pemberton v. Marsh, 358 Dun. 42."), tiny_db)
    stats = {}
    reconcile_with_gateway(items, tiny_db, stats)
    assert stats["gateway"] == "ok"
    sent = [c for call in FakeMCP.calls for c in call[1]["citations"]]
    assert sent == ["412 Dun. Rep. 3d 218", "112 Dun. App. 119", "358 Dun. 42"]   # every use
    assert stats["gateway_calls"] == 3


def test_lambda_handler(monkeypatch):
    """The Lambda target, called directly, finds a real citation and reports a missing one.

    It loads the synthetic database, answers found with the right case_id for a known
    citation and {"found": False} for "999 Dun. 1", and keeps the answer under 20,000
    characters (metadata only, no ruling text).
    """
    from conftest import ROOT, SYN
    monkeypatch.setenv("CASES_PATH", str(SYN / "cases.jsonl"))
    from brief_auditor import casedb
    # clear any shared database, so the Lambda loads its own from CASES_PATH
    casedb.set_db(None)
    sys.path.insert(0, str(ROOT / "gateway"))
    import lambda_function as lf
    rec = lf.DB.records[0]
    # fake Lambda context: the Gateway passes the tool name as "<target>___<tool>"
    ctx = types.SimpleNamespace(client_context=types.SimpleNamespace(custom={"bedrockAgentCoreToolName": "caseLookup___lookup_citations"}))
    out = lf.lambda_handler({"citations": [rec["citations"][0], "999 Dun. 1"]}, ctx)
    assert out["results"][0]["found"] and out["results"][0]["case_id"] == rec["case_id"]
    assert out["results"][1] == {"citation": "999 Dun. 1", "found": False}
    assert len(json.dumps(out)) < 20_000
    # reset again so later tests do not use the database the Lambda loaded
    casedb.set_db(None)
