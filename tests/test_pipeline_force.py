"""pipeline.doomed_abstains: only abstains that alone sink the brief are decided again."""
from brief_auditor.datatypes import CitationItem
from brief_auditor.pipeline import doomed_abstains

AV = {"text_status": "available", "text": "ruling"}


def _brief(verdicts, records=None):
    items = [CitationItem(f"{i} U.S. 1", [], (records or {}).get(i, AV)) for i in range(len(verdicts))]
    resp = {"items": [{"key": it.key, "verdict": v} for it, v in zip(items, verdicts)]}
    return resp, items


def test_an_abstain_the_brief_can_afford_is_left_alone():
    resp, items = _brief(["VERIFIED"] * 4 + ["CANNOT_VERIFY"])        # 4/5 = 0.8 passes
    assert doomed_abstains(resp, items) == []


def test_a_four_item_brief_with_one_abstain_is_decided(monkeypatch):
    """Abstains count 0 (config.ABSTAIN_BEST_CREDIT): 3/4 is decided (exam brief 31). With
    the 1/3 credit an abstain can earn, 3.33/4 = 0.83 would be left alone."""
    from brief_auditor import config
    resp, items = _brief(["VERIFIED"] * 3 + ["CANNOT_VERIFY"])
    assert len(doomed_abstains(resp, items)) == 1
    monkeypatch.setattr(config, "ABSTAIN_BEST_CREDIT", 1 / 3)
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
