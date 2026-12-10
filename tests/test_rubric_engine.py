"""Tests for the rubric engine itself (tools/eval/rubric/engine.py and report.py).

The rubric is a measuring tool, so the tool must be trusted before its numbers are.
These tests feed the engine deliberately broken fakes (a finder that drops an item, a
lookup that confuses two rulings, a checker that raises a false alarm) and check that
every mistake is counted as exactly the right kind of error, and nothing else.
"""
from brief_auditor.datatypes import CitationItem, CitationUse, Finding
from tools.eval.rubric.engine import rubric_db, run_scenario
from tools.eval.rubric.model import ExpectedItem, Scenario
from tools.eval.rubric.report import summarize

HARLOW = "412 Dun. Rep. 3d 218"
VANCE = "440 Dun. Rep. 3d 3"


def _item(key: str, case_id: str | None) -> CitationItem:
    """Build a found item by hand: a citation and the ruling it (supposedly) resolved to."""
    rec = rubric_db().by_id[case_id] if case_id else None
    vol, rest = key.split(" ", 1)
    rep, page = rest.rsplit(" ", 1)
    use = CitationUse(key=key, volume=int(vol), reporter=rep, first_page=int(page), pins=[], start=0,
                      end=len(key), brief_case_name=None, quote=None, context=key)
    return CitationItem(key=key, uses=[use], record=rec)


def _scenario(items, brief="x", **kw) -> Scenario:
    """A scenario with the given expected items (the brief text is unused by the fakes)."""
    return Scenario(id="t", category="A", description="engine test", brief=brief, items=items, **kw)


def _kinds(result, stage=None):
    """List of (stage, kind, severity) for the non-trivial checks of a result."""
    return [(c.stage, c.kind, c.severity) for c in result.checks if stage in (None, c.stage)]


def test_real_finder_passes_a_correct_scenario():
    """A correct citation, read by the real code, is all true positives and the scenario passes."""
    sc = _scenario([ExpectedItem(HARLOW, record="harlow", codes_include=("NAME_MATCH",),
                                 name="Harlow v. Benning", pins=[219])],
                   brief="See Harlow v. Benning, 412 Dun. Rep. 3d 218, 219 (2019).")
    r = run_scenario(sc)
    assert r.status == "pass" and not r.failures


def test_one_missed_and_one_extra_item_count_as_one_fn_and_one_fp():
    """A finder that drops one expected item and invents another gives exactly 1 FN + 1 FP.

    This is the core of precision and recall: if the engine miscounted here, every number
    in the report would be wrong.
    """
    sc = _scenario([ExpectedItem(HARLOW, record="harlow"), ExpectedItem(VANCE, record="vance")])
    fake = lambda doc, db: [_item(HARLOW, "harlow"), _item("999 Dun. Rep. 3d 1", None)]
    r = run_scenario(sc, find=fake)
    ext = [k for k in _kinds(r, "extract") if k[1] != "TP"]
    assert sorted(ext) == [("extract", "FN", "missed_item"), ("extract", "FP", "extra_item")]
    assert r.status == "fail"


def test_real_case_called_fabricated_is_the_worst_lookup_error():
    """A real ruling reported as "not found" is a false FABRICATED (real_called_fake)."""
    sc = _scenario([ExpectedItem(HARLOW, record="harlow")])
    r = run_scenario(sc, find=lambda doc, db: [_item(HARLOW, None)])
    assert ("lookup", "FP", "real_called_fake") in _kinds(r)


def test_fabricated_case_matched_to_a_real_ruling():
    """A citation with no ruling that resolves to some real ruling is fake_matched_real."""
    sc = _scenario([ExpectedItem("358 Dun. 42", record=None)])
    r = run_scenario(sc, find=lambda doc, db: [_item("358 Dun. 42", "vance")])
    assert ("lookup", "FP", "fake_matched_real") in _kinds(r)


def test_resolving_to_the_wrong_ruling_is_a_wrong_record():
    """The citation is found but points at another ruling: wrong_record."""
    sc = _scenario([ExpectedItem(HARLOW, record="harlow")])
    r = run_scenario(sc, find=lambda doc, db: [_item(HARLOW, "vance")])
    assert ("lookup", "FP", "wrong_record") in _kinds(r)


def test_correct_fabricated_citation_is_a_true_positive():
    """A citation with no ruling that correctly resolves to nothing is a lookup TP."""
    sc = _scenario([ExpectedItem("358 Dun. 42", record=None)])
    r = run_scenario(sc, find=lambda doc, db: [_item("358 Dun. 42", None)])
    assert r.status == "pass" and ("lookup", "TP", "ok") in _kinds(r)


def test_parallel_citation_is_the_same_item():
    """The expected item is the second citation of a ruling; the finder reports the first.

    Both name the same ruling, so they are one item (the contract: a parallel citation is
    the same case), not a miss plus an extra.
    """
    sc = _scenario([ExpectedItem("112 Dun. App. 119", record="harlow")])
    r = run_scenario(sc, find=lambda doc, db: [_item(HARLOW, "harlow")])
    assert r.status == "pass"


def test_false_alarm_and_missing_finding_are_counted_separately():
    """A checker that says NAME_MISMATCH gives one false alarm and one missing NAME_MATCH."""
    sc = _scenario([ExpectedItem(HARLOW, record="harlow", codes_include=("NAME_MATCH",),
                                 codes_exclude=("NAME_MISMATCH",))])
    r = run_scenario(sc, find=lambda doc, db: [_item(HARLOW, "harlow")],
                     check=lambda item, db, as_of: [Finding("NAME_MISMATCH", "fake")])
    bad = [k for k in _kinds(r, "compare") if k[1] != "TP"]
    assert sorted(bad) == [("compare", "FN", "miss"), ("compare", "FP", "false_alarm")]


def test_wrong_name_read_from_the_brief_is_a_bad_extraction():
    """The item is found, but the case name read from the brief is not the expected one."""
    sc = _scenario([ExpectedItem(HARLOW, record="harlow", name="Somebody v. Else")],
                   brief="See Harlow v. Benning, 412 Dun. Rep. 3d 218.")
    r = run_scenario(sc)
    assert ("extract", "BAD", "wrong_extraction") in _kinds(r) and r.status == "fail"


def test_unset_fields_are_not_checked():
    """A scenario that does not set name / pins / quote never fails on them."""
    sc = _scenario([ExpectedItem(HARLOW, record="harlow")], brief="See 412 Dun. Rep. 3d 218.")
    assert run_scenario(sc).status == "pass"


def test_a_crashing_finder_is_reported_as_an_error():
    """If the code raises on a brief, the scenario is an error with a crash check."""
    def boom(doc, db):
        raise ValueError("boom")
    r = run_scenario(_scenario([ExpectedItem(HARLOW, record="harlow")]), find=boom)
    assert r.status == "error" and ("extract", "FN", "crash") in _kinds(r)


def test_known_gap_status_follows_the_result():
    """A failing known-gap scenario is "known_gap"; a passing one is "gap_fixed"."""
    failing = _scenario([ExpectedItem(HARLOW, record="harlow")], known_gap="finder misses everything")
    assert run_scenario(failing, find=lambda d, b: []).status == "known_gap"
    passing = _scenario([ExpectedItem(HARLOW, record="harlow")], known_gap="was a bug")
    assert run_scenario(passing, find=lambda d, b: [_item(HARLOW, "harlow")]).status == "gap_fixed"


def test_summary_counts_stages_and_orders_harm_worst_first():
    """The summary counts TP/FP/FN per stage and lists the worst harm class first.

    Known-gap scenarios are kept out of the stage totals, so a known bug cannot hide a
    new one.
    """
    a = run_scenario(_scenario([ExpectedItem(HARLOW, record="harlow")]),
                     find=lambda d, b: [_item(HARLOW, None), _item("999 Dun. Rep. 3d 1", None)])
    b = run_scenario(_scenario([ExpectedItem(HARLOW, record="harlow")], known_gap="g"), find=lambda d, b: [])
    sm = summarize([a, b])
    assert sm["stages"]["extract"]["TP"] == 1 and sm["stages"]["extract"]["FP"] == 1
    assert sm["stages"]["extract"]["FN"] == 0          # the known-gap miss is not counted here
    assert [h["severity"] for h in sm["harm"]] == ["real_called_fake", "extra_item"]
    assert len(sm["known_gaps"]) == 1
