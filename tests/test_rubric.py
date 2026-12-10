"""The gate for the citation rubric (tools/eval/rubric): every scenario is its own test.

What it checks: each of the 200+ scenarios passes (a wrong answer FAILS its test), the
scenarios are well formed, the core scenarios pass, and the worst harms (a real case
called fabricated, a fake case matched to a real ruling, the wrong ruling) never happen.

A bug must be red. A scenario tagged known_gap is a known bug: it still fails here, and
the failure message says "KNOWN BUG: <symptom>". The tag only separates known bugs from
new regressions in the report. When a bug is fixed its scenario passes, and a test below
then demands that the tag be removed, so the tags never go stale.

To SEE every result (each test and scenario with PASS/FAIL and the reason under every
failure), run the one command:   python -m tools.check
(Plain `python -m pytest` also runs these tests, but only prints the failures.)
"""
import time

import pytest

from tools.eval.rubric.__main__ import load_scenarios
from tools.eval.rubric.engine import run_scenario
from tools.eval.rubric.report import CATEGORY_NAMES, summarize

SCENARIOS = load_scenarios()

# The harm classes that mean a CONFIDENT WRONG ANSWER about which ruling a citation is.
# These must be zero, even for scenarios that are tagged as known bugs.
WORST_HARMS = {"real_called_fake", "fake_matched_real", "wrong_record"}


@pytest.mark.parametrize("scenario", [pytest.param(s, id=s.id) for s in SCENARIOS])
def test_scenario(scenario):
    """One scenario: the code must give the right answer (extraction, lookup, comparison).

    On a failure the message lists every wrong fact, worst first. A scenario tagged
    known_gap fails with "KNOWN BUG" and the symptom; an untagged failure is a NEW
    regression and says so.
    """
    r = run_scenario(scenario)
    if not (r.failures or r.error):
        return
    lines = [f"[{c.severity}] {c.detail}" for c in r.failures] or [r.error]
    head = (f"KNOWN BUG: {scenario.known_gap}" if scenario.known_gap
            else "NEW FAILURE (not a known bug)")
    pytest.fail(f"{head}\n  {scenario.description}\n  " + "\n  ".join(lines), pytrace=False)


@pytest.fixture(scope="module")
def run():
    """Run every scenario once for the module-level checks below; also time the run."""
    t0 = time.monotonic()
    results = [run_scenario(s) for s in SCENARIOS]
    return results, time.monotonic() - t0


def test_scenarios_are_well_formed():
    """Ids are unique, every category is known, and each category has real coverage."""
    ids = [s.id for s in SCENARIOS]
    assert len(ids) == len(set(ids)), "duplicate scenario ids"
    assert len(SCENARIOS) >= 190, f"only {len(SCENARIOS)} scenarios"
    by_cat = {}
    for s in SCENARIOS:
        assert s.category in CATEGORY_NAMES, f"{s.id}: unknown category {s.category!r}"
        assert s.description.strip(), f"{s.id}: no description"
        by_cat[s.category] = by_cat.get(s.category, 0) + 1
    assert set(by_cat) == set(CATEGORY_NAMES), f"missing categories: {set(CATEGORY_NAMES) - set(by_cat)}"
    assert all(n >= 10 for n in by_cat.values()), by_cat


def test_core_scenarios_carry_no_bug_tag():
    """The core scenarios are the contract's basics: none may be excused as a known bug."""
    core = [s for s in SCENARIOS if s.core]
    assert len(core) >= 25, f"only {len(core)} core scenarios"
    assert not [s.id for s in core if s.known_gap], "a core scenario is tagged as a known bug"


def test_known_bugs_state_the_problem():
    """A known-bug tag needs a real description of the symptom (and the input that shows it)."""
    thin = [s.id for s in SCENARIOS if s.known_gap and len(s.known_gap.strip()) < 25]
    assert not thin, f"known_gap needs a clear one-line symptom: {thin}"


def test_a_fixed_bug_must_be_untagged(run):
    """When a bug is fixed its scenario passes: remove the known_gap tag so it guards for good."""
    results, _ = run
    fixed = [r.scenario.id for r in results if r.status == "gap_fixed"]
    assert not fixed, f"these bugs are fixed, remove their known_gap tag: {fixed}"


def test_no_confident_wrong_ruling_anywhere(run):
    """A citation never resolves to the wrong ruling, and a real case is never called fabricated.

    These are the costliest errors (a confident wrong answer). The rubric finds none today,
    known bugs included; this keeps it that way.
    """
    results, _ = run
    worst = [(r.scenario.id, c.detail) for r in results for c in r.failures if c.severity in WORST_HARMS]
    assert not worst, worst


def test_report_totals_add_up(run):
    """The summary counts every scenario once, and the 'all' totals include the known bugs."""
    results, _ = run
    sm = summarize(results)
    assert sum(sm["status"].values()) == len(SCENARIOS)
    assert sum(v["total"] for v in sm["categories"].values()) == len(SCENARIOS)
    for stage in ("extract", "lookup", "compare"):
        assert sm["stages_all"][stage]["TP"] >= sm["stages"][stage]["TP"]
    assert len(sm["known_gaps"]) == sum(1 for s in SCENARIOS if s.known_gap)


def test_the_whole_rubric_is_fast(run):
    """All scenarios run in a few seconds. A slow run means a regex that backtracks badly."""
    _, elapsed = run
    assert elapsed < 20, f"rubric took {elapsed:.1f}s"
