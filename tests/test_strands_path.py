"""The real judge code path through Strands, with a fake Bedrock client (no AWS).

test_judge.py replaces the whole model call. This file goes one level deeper: it runs the
real Strands Agent and BedrockModel code in judge.py, and only swaps the low-level Bedrock
client for a fake one that streams back a ready-made plain-JSON answer.

Why these tests matter:
- They prove that the JSON answer (verdict, error_type, support_quote, confidence,
  reason) comes back through Strands into our Judgement, with no tool offered to the model, so a Strands version change or a
  wrong field name shows up before Day 1, not in the exam.
- They check what we send to Bedrock: the right model ID (Haiku) and temperature 0, so
  answers are stable and cheap.
- They check token counting (for Cost) and the optional escalation: when the first answer
  is unsure, ask a stronger model once.

Skipped if the `strands` package is not installed.
"""
import json
import time

import pytest

pytest.importorskip("strands")
from brief_auditor import config, judge  # noqa: E402
from brief_auditor.checks import run_checks  # noqa: E402
from brief_auditor.citations import find_items  # noqa: E402
from conftest import doc_of  # noqa: E402


@pytest.fixture(autouse=True)
def _judge_every_item(monkeypatch):
    """These tests drive the model path with items code has already proved (a flipped key
    word): send them anyway (the skip itself is tested in test_judge.py)."""
    monkeypatch.setattr(config, "SKIP_CODE_DECIDED", False)


def fake_client(args, calls):
    """Build a fake Bedrock client whose converse_stream returns one plain-text JSON answer.

    `args` is the JSON the "model" writes as its reply. Every request is saved in `calls`,
    so tests can check the model ID and settings we sent. The judge must offer NO tools:
    a tool call outside the Gateway lowers the Architecture score.
    """
    class C:
        def converse_stream(self, **req):
            calls.append(req)
            assert "toolConfig" not in req, "the judge must not offer the model a tool"
            # the same stream events Bedrock sends: start, text, stop, then token usage
            ev = [{"messageStart": {"role": "assistant"}},
                  {"contentBlockDelta": {"delta": {"text": json.dumps(args)}}},
                  {"contentBlockStop": {}}, {"messageStop": {"stopReason": "end_turn"}},
                  {"metadata": {"usage": {"inputTokens": 900, "outputTokens": 40, "totalTokens": 940},
                                "metrics": {"latencyMs": 3}}}]
            return {"stream": iter(ev)}
    return C()


@pytest.fixture()
def patched(monkeypatch):
    """Put the judge in "real" mode, but give every new Strands agent a fake Bedrock client.

    Returns (calls, answers): tests push the fake model answers into `answers` (one per
    call, in order) and read the requests sent to Bedrock from `calls`.
    """
    # dummy keys so the AWS SDK does not look for real credentials; nothing reaches AWS
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test")
    monkeypatch.setattr(config, "JUDGE_MODE", "real")
    calls, answers = [], []
    orig = judge._new_agent

    def new_agent(sp, model_id=None):
        # build the real agent, then swap only its Bedrock client for the fake one
        a = orig(sp, model_id)
        a.model.client = fake_client(answers.pop(0), calls)
        return a
    monkeypatch.setattr(judge, "_new_agent", new_agent)
    return calls, answers


# A misquote of Harlow ("void" instead of "voidable, not void"), so code cannot decide alone
# and the judge is called.
BRIEF = "“A contract signed under economic duress is void.” Harlow v. Benning, 412 Dun. Rep. 3d 218, 221."


def test_structured_judgement_and_usage(tiny_db, patched):
    """The fake model's MISQUOTE answer comes back through Strands as our Judgement.

    Stats count one call with 900 input and 40 output tokens, and the request to Bedrock used
    config.MODEL_ID with temperature 0.
    """
    calls, answers = patched
    answers.append({"verdict": "FLAGGED", "error_type": "MISQUOTE", "support_quote": "economic duress is voidable",
                    "confidence": 0.9, "reason": "void vs voidable"})
    items = find_items(doc_of(BRIEF), tiny_db)
    f = {i.key: run_checks(i, tiny_db, "2020-01-01") for i in items}
    stats = {}
    res = judge.judge_items(items, f, tiny_db, "2020-01-01", time.monotonic() + 30, stats)
    j = res["412 Dun. Rep. 3d 218"]
    assert (j.verdict, j.error_type) == ("FLAGGED", "MISQUOTE")
    # The decision trail (log-only): the first answer and the judge's result, labels only.
    steps = stats.pop("trail")["412 Dun. Rep. 3d 218"]
    assert steps[0][:4] == ["first", "base", "FLAGGED", "MISQUOTE"]
    assert steps[-1][:3] == ["judge_result", "FLAGGED", "MISQUOTE"]
    assert stats == {"llm_calls": 1, "input_tokens": 900, "output_tokens": 40, "max_prompt_bytes": stats["max_prompt_bytes"],
                     "tokens_by_model": {config.MODEL_ID: {"input": 900, "output": 40, "cache_read": 0, "cache_write": 0}}}
    assert calls[0]["modelId"] == config.MODEL_ID and calls[0]["inferenceConfig"]["temperature"] == 0


def test_escalation_when_unsure(tiny_db, patched, monkeypatch):
    """An unsure first answer (confidence 0.4) is asked again once, to the stronger model.

    The second answer (0.85) is used. Stats show one escalation, and the two Bedrock calls
    went first to config.MODEL_ID, then to "strong-model".
    """
    calls, answers = patched
    monkeypatch.setattr(config, "ESCALATE_MODEL_ID", "strong-model")
    # first answer: unsure (below ESCALATE_BELOW); second answer: from the stronger model
    answers.append({"verdict": "CANNOT_VERIFY", "error_type": None, "support_quote": None, "confidence": 0.4, "reason": "unsure"})
    answers.append({"verdict": "FLAGGED", "error_type": "MISQUOTE", "support_quote": None, "confidence": 0.85, "reason": "sure"})
    items = find_items(doc_of(BRIEF), tiny_db)
    f = {i.key: run_checks(i, tiny_db, "2020-01-01") for i in items}
    stats = {}
    # a 60 s deadline leaves enough time for the escalation call (it needs JUDGE_TIMEOUT + 5 s)
    res = judge.judge_items(items, f, tiny_db, "2020-01-01", time.monotonic() + 60, stats)
    assert res["412 Dun. Rep. 3d 218"].confidence == 0.85
    assert stats["escalations"] == 1 and [c["modelId"] for c in calls] == [config.MODEL_ID, "strong-model"]
