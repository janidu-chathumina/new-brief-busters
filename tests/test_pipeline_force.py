"""pipeline.doomed_abstains: only abstains that alone sink the brief are decided again."""
from brief_auditor.datatypes import CitationItem
from brief_auditor.pipeline import doomed_abstains

AV = {"text_status": "available", "text": "ruling"}


def _brief(verdicts, records=None):
    items = [CitationItem(f"{i} U.S. 1", [], (records or {}).get(i, AV)) for i in range(len(verdicts))]
    resp = {"items": [{"key": it.key, "verdict": v} for it, v in zip(items, verdicts)]}
    return resp, items


def test_an_abstain_the_brief_can_afford_is_left_alone():
    """CANNOT_VERIFY on a correct citation still earns 1/3 (verdict 2 parts, type 1 part)."""
    resp, items = _brief(["VERIFIED"] * 4 + ["CANNOT_VERIFY"])        # 4.33/5 = 0.87
    assert doomed_abstains(resp, items) == []
    resp, items = _brief(["VERIFIED"] * 3 + ["CANNOT_VERIFY"])        # 3.33/4 = 0.83 can pass
    assert doomed_abstains(resp, items) == []


def test_abstains_that_sink_the_brief_are_returned():
    resp, items = _brief(["VERIFIED", "CANNOT_VERIFY"])                # 1.33/2 = 0.67 cannot pass
    assert [it.key for it in doomed_abstains(resp, items)] == ["1 U.S. 1"]
    resp, items = _brief(["VERIFIED", "CANNOT_VERIFY", "FLAGGED", "CANNOT_VERIFY"])   # 2.67/4
    assert len(doomed_abstains(resp, items)) == 2
    resp, items = _brief(["VERIFIED", "VERIFIED", "CANNOT_VERIFY"])   # 2.33/3 = 0.78
    assert len(doomed_abstains(resp, items)) == 1


def test_an_unavailable_ruling_is_a_right_abstain_and_never_counted():
    resp, items = _brief(["VERIFIED", "CANNOT_VERIFY"], {1: {"text_status": "unavailable", "text": ""}})
    assert doomed_abstains(resp, items) == []
