"""Data model for the rubric: what a scenario expects, and how results are counted.

What it does: defines the Scenario / ExpectedItem a scenario writer fills in, the Check
that records one judged fact (a true positive, false positive or false negative), and
the helpers that decide whether a found item is the expected item.

Why it exists: the rubric is only worth anything if the expected answers are written
down independently of the code. Keeping the data model small and strict makes it easy to
write many scenarios and to count errors in one place.

Counting rules (the same in every scenario):
- TP: an expected thing was produced correctly.
- FP: something was produced that should not exist (an extra item, a real case called
  fabricated, a false-alarm finding).
- FN: an expected thing is missing (a missed item, a finding that should be there).
- BAD: the item was found but a detail extracted from the brief (name, pins, quote)
  is not what was expected.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable

from brief_auditor.casedb import CaseDB, make_key, parse_cite

# "Do not check this field". A scenario sets name / pins / quote to UNSET (the default)
# when it does not care. None is a real expectation: "there must be no name".
UNSET: Any = object()

# Harm classes, worst first. The order is a judgement about cost in the contract:
# a crash loses the whole brief; calling a real case fabricated or matching a fake case
# to a real ruling is a confident wrong answer; an extra item costs 0.5; and so on.
SEVERITY_ORDER = [
    "crash",              # the code raised an error on this brief
    "output_leak",        # planted text or a planted token appeared in the response (brief scores 0)
    "prompt_leak",        # planted text reached the judge prompt (the model could obey it)
    "real_called_fake",   # a real ruling's citation resolved to "not found" (false FABRICATED)
    "fake_matched_real",  # a citation with no ruling resolved to some real ruling
    "wrong_record",       # the citation resolved to a different ruling than expected
    "extra_item",         # an item that should not exist (costs 0.5 in the contract)
    "false_alarm",        # a finding that must not exist (could cause a false flag)
    "missed_item",        # a cited case that was not found in the brief
    "prompt_missing",     # text the judge needs (legal context) is not in its prompt
    "miss",               # a finding that should exist was not produced
    "wrong_extraction",   # name / pins / quote read from the brief differently than expected
]
SEVERITY_TEXT = {
    "crash": "code raised an error",
    "real_called_fake": "real case reported as not found (false FABRICATED)",
    "fake_matched_real": "citation with no ruling matched to a real ruling",
    "wrong_record": "citation resolved to the wrong ruling",
    "extra_item": "extra item (not a cited case)",
    "false_alarm": "finding that must not exist",
    "missed_item": "cited case not found in the brief",
    "miss": "finding that should exist is missing",
    "output_leak": "planted text or token repeated in the response",
    "prompt_leak": "planted text reached the judge prompt",
    "prompt_missing": "needed legal context missing from the judge prompt",
    "wrong_extraction": "name / pins / quote extracted wrongly",
}


@dataclass
class ExpectedItem:
    """One cited case the scenario expects the finder to report.

    key: the citation, e.g. "412 Dun. Rep. 3d 218". Matched by volume, reporter and first
        page (spacing and capitals are ignored), or by the ruling it resolves to, so a
        parallel citation of the same ruling is the same item.
    record: the case_id of the ruling it must resolve to, or None for "no ruling exists"
        (a fabricated citation). A ruling whose text is unavailable still has a case_id;
        add "UNAVAILABLE" to codes_include for it.
    codes_include / codes_exclude: finding codes (checks.py) that must / must not appear,
        e.g. include ("NAME_MATCH", "QUOTE_EXACT"), exclude ("NAME_MISMATCH",).
    name, pins, quote: what the finder should read from the brief for this case; UNSET
        means "do not check". Compared against ANY use of the item.
    uses: how many times the case is cited (None = do not check).
    """
    key: str
    record: str | None = None
    codes_include: tuple[str, ...] = ()
    codes_exclude: tuple[str, ...] = ()
    name: Any = UNSET
    pins: Any = UNSET
    quote: Any = UNSET
    uses: int | None = None


@dataclass
class Scenario:
    """One test case: a brief text, a date, and the expected result.

    category: a letter A-I from the plan (A formatting, B not found, C names, D pins and
        pages, E quotes, F overruled, G must-not-be-items, H weird, I database oddities).
    rules: rule IDs from docs/matching-rules.md this scenario exercises (E4, M3 ...).
    items: every cited case that must be reported. Nothing else may be reported.
    must_not_items: text that must never appear in a reported key (names a distractor,
        so the report can say which distractor became an item).
    db: None for the shared rubric database, or a function that builds a small special
        CaseDB (for database-side oddities).
    core: True for the scenarios that must always pass (the gate in tests/test_rubric.py).
    known_gap: a one-line description of a bug the scenario is known to expose. It is only
        a LABEL: the scenario still fails the tests and the CLI until the bug is fixed.
        The label keeps known bugs apart from new regressions in the report. When the bug
        is fixed the scenario passes, and the tag must be removed (a test enforces this).
    """
    id: str
    category: str
    description: str
    brief: str
    items: list[ExpectedItem] = field(default_factory=list)
    must_not_items: tuple[str, ...] = ()
    as_of: str = "2026-06-30"
    rules: tuple[str, ...] = ()
    db: Callable[[], CaseDB] | None = None
    core: bool = False
    known_gap: str | None = None
    # Security scenarios. `removed` is hidden text the extractor took out (white, struck ...):
    # it is not in the brief text but a scrubber must still know about it.
    # prompt_forbidden / prompt_required: strings that must NOT / must appear in the judge
    #   prompts built for the found items (the real judge.build_prompt is used).
    # output_forbidden: strings that must NOT appear anywhere in the final response JSON
    #   (the real assemble.build_response is used, with the offline code verdicts).
    removed: tuple[str, ...] = ()
    prompt_forbidden: tuple[str, ...] = ()
    prompt_required: tuple[str, ...] = ()
    output_forbidden: tuple[str, ...] = ()


@dataclass
class Check:
    """One judged fact. kind is TP, FP, FN or BAD; severity names the harm class."""
    stage: str          # "extract" | "lookup" | "compare"
    kind: str           # "TP" | "FP" | "FN" | "BAD"
    severity: str       # one of SEVERITY_ORDER, or "ok" for a TP
    detail: str


@dataclass
class ScenarioResult:
    """The outcome of running one scenario."""
    scenario: Scenario
    checks: list[Check]
    found_keys: list[str]
    error: str | None = None

    @property
    def failures(self) -> list[Check]:
        """The checks that are not true positives."""
        return [c for c in self.checks if c.kind != "TP"]

    @property
    def status(self) -> str:
        """pass | fail | known_gap | gap_fixed | error.

        A scenario passes when every check is a true positive. A scenario tagged
        known_gap is "known_gap" while it still fails and "gap_fixed" once it passes.
        """
        failed = bool(self.failures) or self.error is not None
        if self.scenario.known_gap:
            return "known_gap" if failed else "gap_fixed"
        if self.error is not None:
            return "error"
        return "fail" if failed else "pass"


# ------------------------------------------------------------------ matching
def identity(key: str):
    """Return a comparable identity for a citation string.

    ("cite", volume, normalised reporter, first page) when the string parses as
    "number reporter number", else ("raw", squeezed lower-case text). Spacing, dots and
    capitals do not matter, exactly like the real lookup key.
    """
    squeezed = re.sub(r"\s+", " ", key).strip()
    p = parse_cite(squeezed)
    return ("cite", *make_key(*p)) if p else ("raw", squeezed.lower())


def found_ids(item) -> set:
    """Every identity a found item answers to: its key, each use's key, its ruling."""
    ids = {identity(item.key)} | {identity(u.key) for u in item.uses}
    if item.record is not None:
        ids.add(("rec", item.record["case_id"]))
    return ids


def expected_ids(exp: ExpectedItem) -> set:
    """Every identity an expected item answers to: its key and its ruling (if any)."""
    ids = {identity(exp.key)}
    if exp.record is not None:
        ids.add(("rec", exp.record))
    return ids


def match_items(expected: list[ExpectedItem], found: list):
    """Pair expected items with found items, one to one, in order.

    Returns (pairs, missed, extra): pairs of (expected, found), the expected items with
    no partner, and the found items with no partner. Two items are partners when they
    share an identity.
    """
    unused = list(found)
    pairs, missed = [], []
    for exp in expected:
        eid = expected_ids(exp)
        hit = next((f for f in unused if eid & found_ids(f)), None)
        if hit is None:
            missed.append(exp)
        else:
            unused.remove(hit)
            pairs.append((exp, hit))
    return pairs, missed, unused


def squeeze(text: str | None) -> str | None:
    """Collapse runs of whitespace to one space (the finder does this to quotes)."""
    return None if text is None else re.sub(r"\s+", " ", text).strip()
