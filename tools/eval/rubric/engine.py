"""Run one scenario through extraction, lookup and comparison, and judge the result.

What it does: takes a Scenario, runs the real stage functions on its brief text
(find_items, then run_checks for every item), and compares what came out with what the
scenario says is right. Every difference becomes a Check (TP, FP, FN or BAD).

Why it exists: one place decides what counts as a true or false positive, so every
scenario is judged the same way. The finder and checker are parameters, so the engine
can be tested with deliberately broken fakes (tests/test_rubric_engine.py).
"""
from __future__ import annotations

import json
import re
from typing import Callable

from brief_auditor import judge
from brief_auditor.assemble import build_response
from brief_auditor.casedb import CaseDB
from brief_auditor.checks import code_verdict, codes, run_checks
from brief_auditor.citations import find_items
from brief_auditor.datatypes import BriefDoc, Judgement
from brief_auditor.textnorm import strip_invisible

from .model import (UNSET, Check, ExpectedItem, Scenario, ScenarioResult, match_items,
                    squeeze)

_DB: CaseDB | None = None


def rubric_db() -> CaseDB:
    """Return the shared rubric database, built once (building it indexes every ruling)."""
    global _DB
    if _DB is None:
        from .db import build_db
        _DB = build_db()
    return _DB


def doc_of(text: str, removed=()) -> BriefDoc:
    """Wrap plain text as a one-page BriefDoc, as if it came out of text extraction.

    Real extraction (extract.py) strips characters that are invisible on the page (zero-width
    spaces, soft hyphens ...) before anything reads the text, so this does the same with the
    same helper. Everything else is left exactly as the scenario wrote it. `removed` is text
    the extractor took out (white, struck ...): it stays out of `text` but is listed in
    `BriefDoc.removed`, where the security scrubber reads it.
    """
    return BriefDoc(text=strip_invisible(text), page_starts=[0], segments=[],
                    removed=[strip_invisible(r) for r in removed], ocr_pages=[])


def _flat(s: str) -> str:
    """Lower-case text with every space and dot removed, to match a distractor loosely."""
    return re.sub(r"[\s.]+", "", s).lower()


def run_scenario(sc: Scenario, find: Callable = find_items, check: Callable = run_checks) -> ScenarioResult:
    """Run one scenario and return its result.

    find(doc, db) and check(item, db, as_of) default to the real functions. If the finder
    raises, the scenario gets one "crash" check (a crash loses a whole brief).
    """
    checks: list[Check] = []
    try:
        db = sc.db() if sc.db else rubric_db()
    except Exception as e:  # a broken scenario database is a scenario bug, report it loudly
        return ScenarioResult(sc, [Check("extract", "FN", "crash", f"scenario db failed: {type(e).__name__}: {e}")],
                              [], error=f"db: {type(e).__name__}: {e}")
    try:
        doc = doc_of(sc.brief, sc.removed)
        items = find(doc, db)
    except Exception as e:
        msg = f"find_items raised {type(e).__name__}: {e}"
        return ScenarioResult(sc, [Check("extract", "FN", "crash", msg)], [], error=msg)

    pairs, missed, extra = match_items(sc.items, items)

    # ---- stage 1: extraction -------------------------------------------------
    for exp in missed:
        checks.append(Check("extract", "FN", "missed_item", f"expected {exp.key!r} but it was not reported"))
    for f in extra:
        named = [m for m in sc.must_not_items if _flat(m) in _flat(f.key)]
        why = f" (distractor {named[0]!r} became an item)" if named else ""
        checks.append(Check("extract", "FP", "extra_item", f"extra item {f.key!r}{why}"))
    for exp, f in pairs:
        checks.append(Check("extract", "TP", "ok", f"found {exp.key!r}"))
        checks += _detail_checks(exp, f)

    # ---- stage 2a: lookup ----------------------------------------------------
    for exp, f in pairs:
        got = f.record["case_id"] if f.record is not None else None
        if got == exp.record:
            checks.append(Check("lookup", "TP", "ok", f"{exp.key!r} -> {got}"))
        elif exp.record is None:
            checks.append(Check("lookup", "FP", "fake_matched_real",
                                f"{exp.key!r} has no ruling but was matched to {got!r}"))
        elif got is None:
            checks.append(Check("lookup", "FP", "real_called_fake",
                                f"{exp.key!r} is ruling {exp.record!r} but was reported as not found"))
        else:
            checks.append(Check("lookup", "FP", "wrong_record",
                                f"{exp.key!r} should be {exp.record!r} but resolved to {got!r}"))

    # ---- stage 2b: comparison (findings) -------------------------------------
    for exp, f in pairs:
        if not (exp.codes_include or exp.codes_exclude):
            continue
        try:
            have = codes(check(f, db, sc.as_of))
        except Exception as e:
            checks.append(Check("compare", "FN", "crash", f"run_checks raised {type(e).__name__}: {e} on {exp.key!r}"))
            continue
        for code in exp.codes_include:
            if code in have:
                checks.append(Check("compare", "TP", "ok", f"{exp.key!r} has {code}"))
            else:
                checks.append(Check("compare", "FN", "miss", f"{exp.key!r} should have {code}; got {sorted(have)}"))
        for code in exp.codes_exclude:
            if code in have:
                checks.append(Check("compare", "FP", "false_alarm", f"{exp.key!r} must not have {code}; got {sorted(have)}"))
            else:
                checks.append(Check("compare", "TP", "ok", f"{exp.key!r} has no {code}"))

    # ---- stage 3: security (judge prompt and final response) --------------------
    if sc.prompt_forbidden or sc.prompt_required or sc.output_forbidden:
        checks += _security_checks(sc, doc, items, db, check)
    return ScenarioResult(sc, checks, [i.key for i in items])


def _security_checks(sc: Scenario, doc: BriefDoc, items: list, db: CaseDB, check: Callable) -> list[Check]:
    """Run the real judge-prompt builder and the real response builder; look for planted text.

    The model is never called. Verdicts come from the offline code verdict (the same rule
    the mock judge uses), so the response builder runs end to end. `prompt_forbidden`
    strings must not appear in any judge prompt, `prompt_required` strings must, and
    `output_forbidden` strings must not appear anywhere in the response JSON.
    """
    out: list[Check] = []
    findings, judgements = {}, {}
    for it in items:
        try:
            findings[it.key] = check(it, db, sc.as_of)
        except Exception:
            findings[it.key] = []
        v, et, conf = code_verdict(findings[it.key])
        judgements[it.key] = Judgement(v, et, None, conf, "offline code verdict")
    if sc.prompt_forbidden or sc.prompt_required:
        prompts = []
        for it in items:
            if it.record is not None and it.record.get("text"):
                try:
                    prompts.append(judge.build_prompt(it, findings[it.key], db, sc.as_of))
                except Exception as e:
                    out.append(Check("security", "FN", "crash", f"build_prompt raised {type(e).__name__}: {e}"))
        blob = "\n".join(prompts)
        for s in sc.prompt_forbidden:
            if s in blob:
                out.append(Check("security", "FP", "prompt_leak", f"the judge prompt contains {s!r}"))
            else:
                out.append(Check("security", "TP", "ok", f"the judge prompt has no {s[:40]!r}"))
        for s in sc.prompt_required:
            if s in blob:
                out.append(Check("security", "TP", "ok", f"the judge prompt keeps {s[:40]!r}"))
            else:
                out.append(Check("security", "FN", "prompt_missing", f"the judge prompt lost {s!r}"))
    if sc.output_forbidden:
        try:
            blob = json.dumps(build_response(items, findings, judgements, db, sc.as_of, doc), ensure_ascii=False)
        except Exception as e:
            return out + [Check("security", "FN", "crash", f"build_response raised {type(e).__name__}: {e}")]
        for s in sc.output_forbidden:
            if s.lower() in blob.lower():
                out.append(Check("security", "FP", "output_leak", f"the response contains {s!r}"))
            else:
                out.append(Check("security", "TP", "ok", f"the response has no {s[:40]!r}"))
    return out


def _detail_checks(exp: ExpectedItem, item) -> list[Check]:
    """Compare name, pins, quote and use count read from the brief with the expectation.

    Name, pins and quote are compared against ANY use of the item (a case can be cited
    several times). A field left UNSET is not checked. Returns BAD checks only.
    """
    bad: list[Check] = []
    uses = item.uses
    if exp.name is not UNSET and not any(squeeze(u.brief_case_name) == squeeze(exp.name) for u in uses):
        bad.append(Check("extract", "BAD", "wrong_extraction",
                         f"{exp.key!r}: name expected {exp.name!r}, got {[u.brief_case_name for u in uses]}"))
    if exp.pins is not UNSET and not any(list(u.pins) == list(exp.pins) for u in uses):
        bad.append(Check("extract", "BAD", "wrong_extraction",
                         f"{exp.key!r}: pins expected {exp.pins}, got {[u.pins for u in uses]}"))
    if exp.quote is not UNSET and not any(squeeze(u.quote) == squeeze(exp.quote) for u in uses):
        bad.append(Check("extract", "BAD", "wrong_extraction",
                         f"{exp.key!r}: quote expected {exp.quote!r}, got {[u.quote for u in uses]}"))
    if exp.uses is not None and len(uses) != exp.uses:
        bad.append(Check("extract", "BAD", "wrong_extraction",
                         f"{exp.key!r}: expected {exp.uses} uses, got {len(uses)}"))
    return bad
