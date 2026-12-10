"""Tests for chat mode (judged exam): routing, single-citation checks, Memory and the agent.

What is tested:
- main.invoke: a request object still gets ONE JSON object (scripted exam, unchanged); a
  {"prompt": ...} message gets a stream of text chunks from the chat agent.
- single_check.check_citation (the "check_citation" tool, also served by the Gateway
  Lambda): fabricated, unavailable, verified with proof, misquote, overruled as of a date.
- memory.py: the fixed actor fallback, the Memory ID from the injected env var, recall
  that searches the events of OLDER sessions (not only the last one), records of other
  actors skipped, failures never break a turn, and the saved event shape.
- chat.stream: the real Strands agent with a fake Bedrock client: it calls a tool, streams
  the answer, puts Memory notes in front of the message and saves the turn.
- The two-session case: a fact told in session 1 is found in session 2 (new session ID, no
  user ID), through a fake Memory service that keeps events like the real one.

Why: the judged exam sends only {"prompt": ...} with a new session ID each time. Without
these paths, the agent would abstain on every chat message and get no Memory credit.
Everything here runs offline (no AWS): Bedrock and Memory are fakes.
"""
import asyncio
import json
import sys
import types

import pytest

from conftest import ROOT


def collect(agen):
    """Run an async generator to the end and return the chunks it yielded."""
    async def go():
        return [c async for c in agen]
    return asyncio.run(go())


# ------------------------------------------------------------------ routing
def test_invoke_routes_by_input_shape(monkeypatch):
    """A request object goes to the batch audit (a dict); a prompt goes to the chat stream."""
    import main
    from brief_auditor import chat
    monkeypatch.setattr(main, "audit", lambda p: {"items": [], "summary": "batch"})

    async def fake_stream(payload, context=None):
        yield "hello "
        yield payload["prompt"]
    monkeypatch.setattr(chat, "stream", fake_stream)
    req = {"task": "brief_auditor", "request_id": "r1", "brief_url": "https://x/b.pdf",
           "brief_format": "pdf", "as_of": "2026-06-30"}
    assert main.invoke(req) == {"items": [], "summary": "batch"}
    assert collect(main.invoke({"prompt": "there"})) == ["hello ", "there"]
    # a request that also carries a "prompt" field is still a batch request
    assert main.invoke({**req, "prompt": "x"}) == {"items": [], "summary": "batch"}
    assert not main.is_chat({"prompt": 5}) and not main.is_chat("text")


# ------------------------------------------------------------------ single check
def test_check_citation_rules(tiny_db):
    """One citation, code checks only: the same verdict rules as the batch audit."""
    from brief_auditor.single_check import check_citation
    fab = check_citation(tiny_db, "358 Dun. 42", "2026-06-30")
    assert fab["found"] is False and fab["verdict"] == "FLAGGED" and fab["error_type"] == "FABRICATED_CASE"
    assert fab["evidence"] is None
    una = check_citation(tiny_db, "420 Dun. Rep. 3d 77", "2026-06-30")
    assert una["verdict"] == "CANNOT_VERIFY" and una["case"]["text_status"] == "unavailable"
    ok = check_citation(tiny_db, "412 Dun. Rep. 3d 218", "2020-01-01",
                        quote="A contract signed under economic duress is voidable, not void.",
                        case_name="Harlow v. Benning", pin_page=221)
    assert ok["verdict"] == "VERIFIED" and ok["evidence"] in tiny_db.by_id["a"]["text"]
    mis = check_citation(tiny_db, "412 Dun. Rep. 3d 218", "2020-01-01",
                         quote="A contract signed under economic duress is void.", case_name="Harlow v. Benning",
                         pin_page=221)
    assert mis["verdict"] == "FLAGGED" and mis["error_type"] == "MISQUOTE"
    # A bare citation gives the code-only tool no proposition to compare with the partial overruling.
    late = check_citation(tiny_db, "412 Dun. Rep. 3d 218", "2026-06-30", case_name="Harlow v. Benning")
    assert late["verdict"] == "CANNOT_VERIFY"
    assert "OVERRULE_CANDIDATE" in {finding["code"] for finding in late["checks"]}
    assert check_citation(tiny_db, "the Clean Water Act", "2026-06-30").get("error")


def test_lambda_serves_check_citation(monkeypatch):
    """The Gateway Lambda answers the new check_citation tool (tool name has a prefix)."""
    from conftest import SYN
    monkeypatch.setenv("CASES_PATH", str(SYN / "cases.jsonl"))
    from brief_auditor import casedb
    casedb.set_db(None)
    sys.path.insert(0, str(ROOT / "gateway"))
    import lambda_function as lf
    rec = lf.DB.records[0]
    ctx = types.SimpleNamespace(client_context=types.SimpleNamespace(
        custom={"bedrockAgentCoreToolName": "caseLookup___check_citation"}))
    out = lf.lambda_handler({"citation": rec["citations"][0], "as_of": "2030-01-01"}, ctx)
    assert out["found"] and out["case"]["case_id"] == rec["case_id"] and out["verdict"]
    assert json.loads(json.dumps(out)) == out  # JSON-ready
    schema = json.loads((ROOT / "gateway" / "tool_schema.json").read_text())
    assert {t["name"] for t in schema} == {"lookup_citations", "check_citation"}
    casedb.set_db(None)


# ------------------------------------------------------------------ memory
class FakeMemory:
    """A tiny stand-in for the bedrock-agentcore Memory data plane (events + records)."""

    def __init__(self, records=None, fail=False):
        self.events = []          # (actor, session, timestamp, payload)
        self.records = records or []
        self.fail = fail
        self.calls = []

    def create_event(self, memoryId, actorId, sessionId, eventTimestamp, payload):
        self.calls.append("CreateEvent")
        self.events.append((actorId, sessionId, eventTimestamp.isoformat(), payload))
        return {"event": {"eventId": str(len(self.events))}}

    def list_sessions(self, memoryId, actorId, maxResults):
        self.calls.append("ListSessions")
        if self.fail:
            raise RuntimeError("boom")
        first = {}
        for a, s, ts, _ in self.events:
            if a == actorId and s not in first:
                first[s] = ts
        return {"sessionSummaries": [{"sessionId": s, "actorId": actorId, "createdAt": ts} for s, ts in first.items()]}

    def list_events(self, memoryId, actorId, sessionId, includePayloads, maxResults):
        self.calls.append("ListEvents")
        evs = [{"eventTimestamp": ts, "payload": p} for a, s, ts, p in self.events if a == actorId and s == sessionId]
        return {"events": evs[-maxResults:]}

    def retrieve_memory_records(self, memoryId, namespacePath, searchCriteria):
        self.calls.append("RetrieveMemoryRecords")
        if self.fail:
            raise RuntimeError("boom")
        return {"memoryRecordSummaries": self.records}


@pytest.fixture()
def fake_memory(monkeypatch):
    """Memory turned on (an injected MEMORY_<NAME>_ID) with a fake service behind it."""
    from brief_auditor import memory
    monkeypatch.delenv("MEMORY_ID", raising=False)
    monkeypatch.setenv("MEMORY_BRIEFMEMORY_ID", "mem-123")
    fm = FakeMemory()
    memory._set_client(fm)
    yield fm
    memory._set_client(None)


def test_actor_and_memory_id(monkeypatch):
    """No user ID -> the fixed actor "default"; the Memory ID comes from MEMORY_*_ID."""
    from brief_auditor import memory
    assert memory.actor_id({"prompt": "hi"}) == "default"
    assert memory.actor_id({"prompt": "hi", "user_id": "ana@x"}) == "ana_x"
    monkeypatch.setenv("MEMORY_BRIEFMEMORY_ID", "mem-9")
    assert memory.memory_id() == "mem-9"


def test_memory_off_does_nothing(monkeypatch):
    """Without a Memory ID nothing is read or written, and nothing fails."""
    from brief_auditor import memory
    for k in [k for k in list(__import__("os").environ) if k.startswith("MEMORY_")]:
        monkeypatch.delenv(k)
    assert memory.recall("default", "anything") == ""
    assert memory.remember("default", "s1", "hi", "hello") is False


def test_recall_searches_older_sessions(fake_memory):
    """A fact from an OLDER session is found even when newer sessions talk about other things."""
    from brief_auditor import memory
    memory.remember("default", "s1", "Our client is Harlow and the filing deadline is 14 March.", "Noted.")
    for i in range(3):
        memory.remember("default", f"s{i + 2}", f"Check citation number {i} for me.", "Done.")
    memory.remember("someone-else", "z1", "The deadline is never.", "Noted.")
    notes = memory.recall("default", "When is our filing deadline?")
    assert "14 March" in notes and "never" not in notes
    assert {"ListSessions", "ListEvents", "RetrieveMemoryRecords"} <= set(fake_memory.calls)


def test_recall_uses_records_of_this_actor_only(fake_memory):
    """Long-term records are used, but a record in another actor's namespace is skipped."""
    from brief_auditor import memory
    fake_memory.records = [
        {"content": {"text": "The user prefers short answers."}, "namespaces": ["/strategies/s1/actors/default/"]},
        {"content": {"text": "The user is called Zed."}, "namespaces": ["/strategies/s1/actors/zed/"]}]
    notes = memory.recall("default", "how should answers look")
    assert "short answers" in notes and "Zed" not in notes


def test_memory_failure_never_breaks(fake_memory):
    """If Memory errors, recall returns "" and the chat goes on."""
    from brief_auditor import memory
    fake_memory.fail = True
    assert memory.recall("default", "deadline") == ""


def test_remember_event_shape(fake_memory):
    """One event per turn: the user's text (USER) and our answer (ASSISTANT), size-capped."""
    from brief_auditor import config, memory
    assert memory.remember("default", "s1", "x" * 9000, "ok")
    actor, session, _, payload = fake_memory.events[0]
    assert (actor, session) == ("default", "s1")
    assert [p["conversational"]["role"] for p in payload] == ["USER", "ASSISTANT"]
    assert len(payload[0]["conversational"]["content"]["text"]) == config.MEMORY_SAVE_CHARS


# ------------------------------------------------------------------ chat agent
pytest.importorskip("strands")


def fake_bedrock(script, calls):
    """A fake Bedrock client. `script` is a list of turns: ("tool", name, args) or ("text", s)."""
    class C:
        def converse_stream(self, **req):
            calls.append(req)
            kind, *rest = script.pop(0)
            if kind == "tool":
                name, args = rest
                ev = [{"messageStart": {"role": "assistant"}},
                      {"contentBlockStart": {"start": {"toolUse": {"toolUseId": f"t{len(calls)}", "name": name}}}},
                      {"contentBlockDelta": {"delta": {"toolUse": {"input": json.dumps(args)}}}},
                      {"contentBlockStop": {}}, {"messageStop": {"stopReason": "tool_use"}}]
            else:
                ev = [{"messageStart": {"role": "assistant"}}]
                ev += [{"contentBlockDelta": {"delta": {"text": w}}} for w in rest[0].split("|")]
                ev += [{"contentBlockStop": {}}, {"messageStop": {"stopReason": "end_turn"}}]
            ev.append({"metadata": {"usage": {"inputTokens": 50, "outputTokens": 10, "totalTokens": 60},
                                    "metrics": {"latencyMs": 1}}})
            return {"stream": iter(ev)}
    return C()


@pytest.fixture()
def chat_env(monkeypatch, tiny_db):
    """Chat agents with a fake Bedrock client, the tiny database and no Gateway."""
    from brief_auditor import casedb, chat
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test")
    for k in [k for k in list(__import__("os").environ) if k.startswith("AGENTCORE_GATEWAY_")]:
        monkeypatch.delenv(k)
    monkeypatch.delenv("GATEWAY_URL", raising=False)
    casedb.set_db(tiny_db)
    chat._agents.clear()
    script, calls = [], []
    orig = chat._new_agent

    def new_agent():
        a = orig()
        a.model.client = fake_bedrock(script, calls)
        return a
    monkeypatch.setattr(chat, "_new_agent", new_agent)
    yield script, calls
    chat._agents.clear()
    casedb.set_db(None)


def _user_texts(req):
    """All user-message texts sent to the model in one request."""
    return [b["text"] for m in req["messages"] if m["role"] == "user" for b in m["content"] if "text" in b]


def test_chat_calls_tool_and_streams(chat_env, fake_memory):
    """The agent calls check_citation, honours its verdict, streams text and saves the turn."""
    from brief_auditor import chat
    script, calls = chat_env
    script += [("tool", "check_citation", {"citation": "358 Dun. 42", "as_of": "2026-06-30"}),
               ("text", "358 Dun. 42 is |FLAGGED: FABRICATED_CASE.")]
    ctx = types.SimpleNamespace(session_id="sess-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa")
    chunks = collect(chat.stream({"prompt": "Is 358 Dun. 42 a real case?"}, ctx))
    assert "".join(chunks) == "358 Dun. 42 is FLAGGED: FABRICATED_CASE."
    # the tool really ran: its result went back to the model in the second request
    tool_results = [b["toolResult"] for m in calls[1]["messages"] for b in m["content"] if "toolResult" in b]
    assert tool_results and "FABRICATED_CASE" in json.dumps(tool_results)
    assert calls[0]["modelId"] == chat.config.CHAT_MODEL_ID
    names = {t["toolSpec"]["name"] for t in calls[0]["toolConfig"]["tools"]}
    assert {"check_citation", "lookup_citations", "audit_brief"} <= names
    actor, session, _, payload = fake_memory.events[-1]
    assert (actor, session) == ("default", ctx.session_id)
    assert payload[0]["conversational"]["content"]["text"] == "Is 358 Dun. 42 a real case?"


def test_two_sessions_share_memory(chat_env, fake_memory):
    """Session 2 (new session ID, no user ID) gets the fact told in session 1 as notes."""
    from brief_auditor import chat
    script, calls = chat_env
    script += [("text", "Noted: your deadline is 14 March."), ("text", "Your deadline is 14 March.")]
    collect(chat.stream({"prompt": "Remember: my filing deadline is 14 March."},
                        types.SimpleNamespace(session_id="session-one-xxxxxxxxxxxxxxxxxxxxxxxxx")))
    out = collect(chat.stream({"prompt": "When is my filing deadline?"},
                              types.SimpleNamespace(session_id="session-two-xxxxxxxxxxxxxxxxxxxxxxxxx")))
    assert "14 March" in "".join(out)
    second = _user_texts(calls[1])[-1]
    assert "<notes_from_earlier_sessions>" in second and "14 March" in second
    assert second.rstrip().endswith("When is my filing deadline?")
    # session 2 read Memory (ListEvents / RetrieveMemoryRecords) before answering
    assert fake_memory.calls.count("ListEvents") >= 1 and "RetrieveMemoryRecords" in fake_memory.calls


def test_chat_error_gives_apology(chat_env, fake_memory, monkeypatch):
    """If the agent fails, the user gets a short apology (no crash) and the turn is saved."""
    from brief_auditor import chat

    def broken(_sid):
        raise RuntimeError("model down")
    monkeypatch.setattr(chat, "get_agent", broken)
    out = "".join(collect(chat.stream({"prompt": "hello"}, None)))
    assert out.startswith("Sorry") and fake_memory.events


def test_empty_prompt(chat_env):
    """An empty prompt gets a short hint and no model call."""
    from brief_auditor import chat
    script, calls = chat_env
    assert "Please send a message" in "".join(collect(chat.stream({"prompt": "  "}, None)))
    assert calls == []


def test_runtime_http_streams_chat_and_returns_json(monkeypatch):
    """Through the real AgentCore app (HTTP /invocations): chat is streamed as server-sent
    events, and a request object still comes back as ONE plain JSON object."""
    starlette_tc = pytest.importorskip("starlette.testclient")
    import main
    from brief_auditor import chat
    monkeypatch.setattr(main, "audit", lambda p: {"items": [], "summary": "batch"})

    async def fake_stream(payload, context=None):
        yield "Hi "
        yield "there"
    monkeypatch.setattr(chat, "stream", fake_stream)
    client = starlette_tc.TestClient(main.app)
    r = client.post("/invocations", json={"prompt": "hello"},
                    headers={"X-Amzn-Bedrock-AgentCore-Runtime-Session-Id": "s" * 40})
    assert r.headers["content-type"].startswith("text/event-stream")
    assert "Hi " in r.text and "there" in r.text
    r2 = client.post("/invocations", json={"task": "brief_auditor", "request_id": "r", "brief_url": "https://x/b.pdf",
                                          "brief_format": "pdf", "as_of": "2026-06-30"})
    assert r2.headers["content-type"].startswith("application/json")
    assert r2.json() == {"items": [], "summary": "batch"}
