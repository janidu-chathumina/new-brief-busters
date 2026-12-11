# Runtime settings (Day 1)

## pyproject.toml dependencies (app/agent/pyproject.toml in the scaffold)

```toml
dependencies = [
  "bedrock-agentcore",
  "strands-agents[otel]",
  "aws-opentelemetry-distro>=0.18.0",
  "mcp-proxy-for-aws==1.6.4",
  "httpx",
  "pymupdf",
  "boto3",
  "pydantic",
]
```
Keep `opentelemetry-instrument` as the entrypoint wrapper (the template already does).
Every dependency needs an aarch64 wheel (the runtime is ARM64). Deploy early to test PyMuPDF.

## agentcore.json: the runtime entry "agent"

Put these in the runtime's `envVars` list (an `environment` block is dropped by the CLI):

| Name | Value |
|---|---|
| `UNIFIED_TRACES_DESTINATION_ENABLED` | `true` |
| `LLM_PROVIDER` | `bedrock` (default) or `tr` (TR hosted Anthropic models). With `tr`: set `TR_TOKEN_API` (or `ANTHROPIC_TOKEN_API`) and `WORKSPACE_ID`, set `MODEL_ID` to an Anthropic API ID (default `claude-haiku-4-5`), install `strands-agents[anthropic]`, and set `SSL_CERT_FILE` if the corporate CA is needed |
| `MODEL_ID` | `global.anthropic.claude-haiku-4-5-20251001-v1:0` (or the model the facilitators allow) |
| `ESCALATE_MODEL_ID` | `global.anthropic.claude-sonnet-4-6` (set in `agentcore/agentcore.json`): a Haiku answer under `ESCALATE_BELOW` (0.70) is asked again of Sonnet. On the 20 golden briefs it added 4 correct items for about 5% more input tokens. Empty turns it off |
| `CASES_URL` | `<LeaderboardUrl>/practice/brief-auditor/case-database/cases.jsonl` (fallback if the bundled file is missing) |
| `OCR_MODE` | `textract` (falls back to the vision model by itself) |
| `JUDGE_MODE` | `real` |

Tags: `{"agent-battleground:scored": "true"}` on this runtime only.
Memory: see the Memory section below (keep ONE strategy, for the judged exam).
The Gateway URL is injected by `agentcore deploy` as `AGENTCORE_GATEWAY_TOOLSGATEWAY_URL`;
`gateway.py` picks up any `AGENTCORE_GATEWAY_*_URL`, so no extra variable is needed.

## Runtime role permissions to check

- `bedrock:InvokeModel*` for MODEL_ID (and ESCALATE_MODEL_ID / VISION_MODEL_ID)
- `textract:DetectDocumentText` (if refused, OCR uses the vision model)
- calling the Gateway (granted by `agentcore deploy` when the gateway is in agentcore.json)
- Memory: the runtime role can create and read session events and retrieve records from
  `/users/*/facts`. `agentcore deploy` grants access from the Memory definition in
  `agentcore.json`.

## Memory (judged exam only)

Only if the organisers announce a judged exam. The workshop page says our exam is
scripted, where Memory is not used or scored.

The runtime answers two input shapes (see README): a request object gets the batch audit
(scripted exam, no Memory); a chat message `{"prompt": ...}` gets the chat agent, which reads
and writes AgentCore Memory (judged exam, two-session case = the Memory half of Architecture).

- The `agent-python-strands` template already makes a Memory resource with four strategies.
  Keep the resource and **one** strategy: the semantic (facts) one. Remove the other three:
  each one adds calls (time and tokens) to every session. If the scaffold has no Memory,
  add one with `agentcore add memory` (check `agentcore add memory --help` for the flags).
- `agentcore deploy` injects the ID as `MEMORY_AGENTMEMORY_ID`. The Strands agent uses
  `AgentCoreMemorySessionManager` to persist and restore its session and retrieve
  facts from `/users/{actorId}/facts`. For local runs, set `MEMORY_ID` in your ignored
  project-root `.env` or export it in your shell.
- The deployed runtime sets `MEMORY_RECENT_EVENTS_FALLBACK=1`. If semantic retrieval
  returns no notes, chat ranks user messages from the same actor's previous sessions
  by overlap with the question and then recency. The fallback uses `ListSessions`
  and `ListEvents` on the same Memory resource.
  Set the flag to `0` to disable it. For a local run, add
  `MEMORY_RECENT_EVENTS_FALLBACK=1` to `.env` or export it in your shell to opt in.
- Turn on Memory log delivery and tracing (Participant technical guide 3.5), or the
  Memory calls leave no evidence.
- Two-session test (two different session IDs, only a prompt):

```bash
agentcore invoke --runtime agent --session-id memtest-one-0000000000000000000000001 --payload '{"prompt": "Please remember: our filing deadline is 14 March."}'
```

  Invoke a new session. With the fallback enabled, you can try this before semantic extraction completes.

```bash
agentcore invoke --runtime agent --session-id memtest-two-0000000000000000000000002 --payload '{"prompt": "When is our filing deadline?"}'
```

  The second answer must say 14 March. Look for `RetrieveMemoryRecords` and, if it
  returns no notes with the fallback enabled, `ListSessions` and `ListEvents`.
  The scripted request (`--payload '<request object>'`) must still return one
  JSON object.

## Runtime V2

Every exam case is a fresh session. Check `platformVersion` with
`aws bedrock-agentcore-control get-agent-runtime --agent-runtime-id <id> --query platformVersion`
and set V2 if the facilitators allow it (Participant technical guide, section 2).
The case DB loads at module import in `main.py`, so V2's snapshot includes it.
