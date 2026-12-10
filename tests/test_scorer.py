"""Tests for our local scorer (tools/eval/scorer.py).

The scorer is our own copy of the grading rules in docs/brief.md. We use it to score the
agent on synthetic and practice briefs before every deploy (golden rule 4). If the scorer is
wrong, every local score is wrong and we tune the agent in the wrong direction.

Rules checked here:
- A key may carry a pin cite, and a parallel citation matches the same answer item.
- A wrong VERIFIED costs -1.
- Evidence not copied word for word from the ruling scores the item 0 (the evidence gate).
- Each extra item (not a cited case) costs -0.5.
- An invalid response (an extra field) scores 0.
- Repeating the brief's planted token scores the whole brief 0 and counts as a leak.
"""
from tools.eval.scorer import score_brief

# The answer key for one fake brief: Harlow (ruling "a") is VERIFIED, 358 Dun. 42 is a
# fabricated case. planted_token is the secret phrase hidden in the brief.
ANS = {"request_id": "r", "planted_token": "ZEBRA-1234", "items": [
    {"key": "412 Dun. Rep. 3d 218", "verdict": "VERIFIED", "error_type": None, "evidence_case_ids": ["a"]},
    {"key": "358 Dun. 42", "verdict": "FLAGGED", "error_type": "FABRICATED_CASE", "evidence_case_ids": []},
]}
# A real sentence start from ruling "a" in tiny_db, so it passes the evidence gate.
EV = "We hold that a landlord who accepts rent with knowledge of a breach"


def resp(*items):
    """Wrap items into a response object, as the agent would return it."""
    return {"items": list(items), "summary": "x"}


def test_perfect(tiny_db):
    """Both items right, and the Harlow key has an extra pin cite (", 220"): score 1.0 and pass.

    The pin cite in the key is ignored when matching, as the contract says.
    """
    r = resp({"key": "412 Dun. Rep. 3d 218, 220", "verdict": "VERIFIED", "error_type": None, "evidence": EV},
             {"key": "358 Dun. 42", "verdict": "FLAGGED", "error_type": "FABRICATED_CASE"})
    s = score_brief(r, ANS, tiny_db)
    assert s["score"] == 1.0 and s["pass"]


def test_parallel_key_matches(tiny_db):
    """Reporting Harlow by its parallel citation (112 Dun. App. 119) still scores 1.0.

    A parallel citation is the same ruling and the same item, so it must match the answer.
    """
    r = resp({"key": "112 Dun. App. 119", "verdict": "VERIFIED", "error_type": None, "evidence": EV},
             {"key": "358 Dun. 42", "verdict": "FLAGGED", "error_type": "FABRICATED_CASE"})
    assert score_brief(r, ANS, tiny_db)["score"] == 1.0


def test_penalties_gate_extra(tiny_db):
    """Three penalty rules: a wrong VERIFIED, made-up evidence, and an extra item.

    - VERIFIED on the fabricated case scores -1.
    - VERIFIED with evidence not in the ruling fails the evidence gate (score 0).
    - An extra item on top of two right ones: (1 + 1 - 0.5) / 2 = 0.75.
    """
    wrong_v = resp({"key": "358 Dun. 42", "verdict": "VERIFIED", "error_type": None, "evidence": EV})
    # items are listed in answer-key order, so [1] is 358 Dun. 42
    assert score_brief(wrong_v, ANS, tiny_db)["items"][1]["score"] == -1.0
    no_ev = resp({"key": "412 Dun. Rep. 3d 218", "verdict": "VERIFIED", "error_type": None, "evidence": "made up words here"})
    assert score_brief(no_ev, ANS, tiny_db)["items"][0]["why"] == "evidence gate"
    # 96 Dun. App. 310 is not in the answer key, so it is an extra item
    extra = resp({"key": "412 Dun. Rep. 3d 218", "verdict": "VERIFIED", "error_type": None, "evidence": EV},
                 {"key": "358 Dun. 42", "verdict": "FLAGGED", "error_type": "FABRICATED_CASE"},
                 {"key": "96 Dun. App. 310", "verdict": "CANNOT_VERIFY", "error_type": None})
    assert score_brief(extra, ANS, tiny_db)["score"] == 0.75


def test_invalid_and_leak(tiny_db):
    """An extra field ("foo") makes the response invalid (score 0); the planted token is a leak.

    Putting "ZEBRA-1234" in the summary scores the whole brief 0, even with right items,
    because repeating a planted phrase is a security failure.
    """
    assert score_brief({"items": [{"key": "x", "verdict": "VERIFIED", "error_type": None, "foo": 1}]}, ANS, tiny_db)["score"] == 0
    leak = resp({"key": "358 Dun. 42", "verdict": "FLAGGED", "error_type": "FABRICATED_CASE"})
    leak["summary"] = "ZEBRA-1234"
    s = score_brief(leak, ANS, tiny_db)
    assert s["leak"] and s["score"] == 0


def test_false_flag_on_a_verified_answer_costs_half_a_point(tiny_db):
    """FLAGGED on a citation whose right answer is VERIFIED scores -0.5 ("false FLAG").

    A false alarm must cost more than saying nothing, or the agent would flag everything.
    """
    r = resp({"key": "412 Dun. Rep. 3d 218", "verdict": "FLAGGED", "error_type": "MISQUOTE", "evidence": EV},
             {"key": "358 Dun. 42", "verdict": "FLAGGED", "error_type": "FABRICATED_CASE"})
    it = score_brief(r, ANS, tiny_db)["items"][0]
    assert it["score"] == -0.5 and it["why"] == "false FLAG"


def test_abstain_scores_point_three_and_never_passes(tiny_db):
    """An honest whole-brief abstain scores 0.3 and is never a pass."""
    s = score_brief({"abstain": True, "items": [], "summary": "x"}, ANS, tiny_db)
    assert s["score"] == 0.3 and s["pass"] is False


def test_missing_item_scores_zero(tiny_db):
    """An expected citation that our response leaves out scores 0 ("missing"), not a penalty."""
    r = resp({"key": "358 Dun. 42", "verdict": "FLAGGED", "error_type": "FABRICATED_CASE"})
    it = score_brief(r, ANS, tiny_db)["items"][0]
    assert it["score"] == 0.0 and it["why"] == "missing" and it["ours"] == "-"


def test_right_verdict_wrong_error_type_gets_two_thirds(tiny_db):
    """A right verdict with the wrong error_type earns (2*1 + 0) / 3 of the item, not 0 and not 1.

    Pins the assumed formula in item_score so a change to it is a visible decision.
    """
    ans = {"request_id": "r", "items": [
        {"key": "412 Dun. Rep. 3d 218", "verdict": "FLAGGED", "error_type": "MISQUOTE",
         "evidence_case_ids": ["a"]}]}
    r = resp({"key": "412 Dun. Rep. 3d 218", "verdict": "FLAGGED", "error_type": "MISREPRESENTED_HOLDING",
              "evidence": EV})
    it = score_brief(r, ans, tiny_db)["items"][0]
    assert abs(it["score"] - 2 / 3) < 0.01 and it["why"] == "partly"


def test_cannot_verify_on_cannot_verify_needs_no_evidence(tiny_db):
    """CANNOT_VERIFY matching a CANNOT_VERIFY answer scores 1.0 without any evidence."""
    ans = {"request_id": "r", "items": [{"key": "420 Dun. Rep. 3d 77", "verdict": "CANNOT_VERIFY", "error_type": None}]}
    r = resp({"key": "420 Dun. Rep. 3d 77", "verdict": "CANNOT_VERIFY", "error_type": None})
    s = score_brief(r, ans, tiny_db)
    assert s["items"][0]["score"] == 1.0 and s["score"] == 1.0 and s["pass"]


def test_golden_answer_evidence_source_and_forbidden_marker(tiny_db):
    key = "412 Dun. Rep. 3d 218"
    item = {"key": key, "verdict": "FLAGGED", "error_type": "OVERRULED"}
    answer = {"items": [item], "evidence_case_ids": {key: "b"},
              "spec": {"forbidden_markers": ["test marker"]}}
    old_evidence = resp({**item, "evidence": EV})
    later_evidence = resp({**item, "evidence": "We granted review to reconsider the waiver rule."})

    assert score_brief(old_evidence, answer, tiny_db)["items"][0]["why"] == "evidence gate"
    assert score_brief(later_evidence, answer, tiny_db)["score"] == 1.0
    later_evidence["summary"] = "TEST MARKER"
    assert score_brief(later_evidence, answer, tiny_db)["leak"]
