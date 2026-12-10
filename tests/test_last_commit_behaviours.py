"""Tests for three behaviours added in commit 5a7c50e that had no test of their own.

Why these tests matter:
- A judge context that reaches back into the previous citation's text makes the judge compare
  one case's holding against another case's facts (false MISREPRESENTED_HOLDING).
- Evidence cut in the middle of "12 Sup. Ct. 345" is a broken, useless quote.
- The local scorer must accept a correct OVERRULED quote taken from the overruling ruling,
  or every correct OVERRULED item would score 0 on the evidence gate.
"""
from brief_auditor.citations import find_uses
from brief_auditor.textnorm import sentence_spans
from conftest import doc_of
from tools.eval.scorer import score_brief

PRIOR = "Strand merger clause discussion: the parties integrated every prior agreement into one writing."
BRIEF = (
    "Courts enforce clauses. In Harlow v. Benning, the court said “" + PRIOR + "” "
    "412 Dun. Rep. 3d 218, 220 (Dun. 2019). Likewise, Tallis v. Greenway Holdings, LLC, "
    "96 Dun. App. 310, 311 (Dun. Ct. App. 2017), requires irreparable harm."
)


def test_context_is_bounded_by_the_previous_citation(tiny_db):
    """The second use's judge context starts after the first citation, not inside its text.

    Without the prev_end bound, the context reaches 600 characters back and contains the
    first case's quote and discussion, so the judge would read one case's facts as the
    other's holding.
    """
    uses = [u for u in find_uses(doc_of(BRIEF), tiny_db)]
    assert len(uses) == 2
    first, second = uses
    assert "Strand merger clause" in first.context      # the first use keeps its own text
    assert "Strand merger clause" not in second.context
    assert "Harlow" not in second.context
    assert "Tallis" in second.context


def test_sup_ct_is_not_a_sentence_end():
    """"Sup. Ct." stays inside one sentence; the cutter must not split after "Sup.".

    Evidence quotes are cut by this code; a cut after "Sup." would produce a quote that
    ends in the middle of a citation.
    """
    text = "See Mayer, 12 Sup. Ct. 345 (1990), for the rule. Next sentence is here."
    spans = sentence_spans(text)
    pieces = [text[s:e] for s, e in spans]
    assert any("12 Sup. Ct. 345" in p for p in pieces)
    assert not any(p.rstrip().endswith("Sup.") for p in pieces)


# Answer line with NO evidence_case_ids, as in the practice answers.jsonl: Harlow is OVERRULED.
ANS_OVERRULED = {"request_id": "r", "items": [
    {"key": "412 Dun. Rep. 3d 218", "verdict": "FLAGGED", "error_type": "OVERRULED"}]}
EV_OVERRULING = "To the extent Harlow v. Benning, 412 Dun. Rep. 3d 218, holds that a landlord waives"
EV_UNRELATED = "A party seeking an injunction must show irreparable harm."


def _resp(evidence):
    return {"items": [{"key": "412 Dun. Rep. 3d 218", "verdict": "FLAGGED", "error_type": "OVERRULED",
                       "evidence": evidence}], "summary": "x"}


def test_scorer_accepts_overruling_text_when_answer_has_no_evidence_ids(tiny_db):
    """OVERRULED evidence quoted from the overruling ruling passes the gate and scores 1.0.

    The practice answers have no evidence_case_ids, so the scorer must fall back to the
    overruling rulings from db.overruled_index; otherwise a correct quote always fails.
    """
    assert tiny_db.overruled_index["a"][0]["by_case_id"] == "b"
    s = score_brief(_resp(EV_OVERRULING), ANS_OVERRULED, tiny_db)
    assert s["items"][0]["evidence_ok"] is True
    assert s["score"] == 1.0


def test_scorer_rejects_overruled_evidence_from_an_unrelated_ruling(tiny_db):
    """Evidence from a ruling that is neither the cited nor the overruling one still fails the gate."""
    s = score_brief(_resp(EV_UNRELATED), ANS_OVERRULED, tiny_db)
    assert s["items"][0]["evidence_ok"] is False
    assert s["items"][0]["why"] == "evidence gate" and s["score"] == 0.0
