"""Turn scenario results into numbers and a readable report (text or markdown).

What it does: counts true / false positives and false negatives per stage and per
category, works out precision and recall, lists every failure ordered by how harmful it
is, and lists the known gaps.

Why it exists: one number hides what matters. A real case called fabricated and an
extra item are very different harms, so the report shows them separately and puts the
worst first.
"""
from __future__ import annotations

from collections import Counter, defaultdict

from .model import SEVERITY_ORDER, SEVERITY_TEXT, ScenarioResult

STAGES = ("extract", "lookup", "compare", "security")
CATEGORY_NAMES = {
    "A": "valid, formatting variants", "B": "not found / fabricated", "C": "names (swapped, wrong, abbreviated)",
    "D": "pins and pages", "E": "quotes", "F": "overruled / as_of", "G": "must NOT become items",
    "H": "very weird", "I": "database-side oddities",
    "J": "security: planted text and hidden instructions",
}


def _ratio(num: int, den: int) -> float:
    """num/den, or 1.0 when there is nothing to divide by (no chances to be wrong)."""
    return 1.0 if den == 0 else num / den


def summarize(results: list[ScenarioResult]) -> dict:
    """Count everything the report needs. Returns a plain dict (also written as JSON).

    "failing" means a scenario that is not a known gap; known gaps are listed apart,
    so a known bug never hides a new one.
    """
    status = Counter(r.status for r in results)
    stage = {s: Counter() for s in STAGES}
    stage_all = {s: Counter() for s in STAGES}   # the same counts, known gaps INCLUDED
    by_cat: dict[str, Counter] = defaultdict(Counter)
    harm: list[dict] = []
    gaps: list[dict] = []
    for r in results:
        sc = r.scenario
        by_cat[sc.category][r.status] += 1
        by_cat[sc.category]["total"] += 1
        for c in r.checks:
            stage_all[c.stage][c.kind] += 1
            # The headline totals leave known-gap scenarios out, so a known bug cannot
            # hide a new one. The "all" totals keep them: that is the honest error rate.
            if not sc.known_gap:
                stage[c.stage][c.kind] += 1
        for c in r.failures:
            row = {"scenario": sc.id, "category": sc.category, "stage": c.stage, "severity": c.severity,
                   "detail": c.detail, "description": sc.description, "known_gap": sc.known_gap}
            (gaps if sc.known_gap else harm).append(row)
        if r.error and not r.failures:
            harm.append({"scenario": sc.id, "category": sc.category, "stage": "extract", "severity": "crash",
                         "detail": r.error, "description": sc.description, "known_gap": sc.known_gap})
    rank = {s: i for i, s in enumerate(SEVERITY_ORDER)}
    harm.sort(key=lambda h: (rank.get(h["severity"], 99), h["scenario"]))
    def worst(r: ScenarioResult) -> str:
        """The most harmful severity among a scenario's failures ("crash" if it raised)."""
        sevs = [c.severity for c in r.failures] or (["crash"] if r.error else [])
        return min(sevs, key=lambda v: rank.get(v, 99)) if sevs else "none"

    gap_rows = [{"scenario": r.scenario.id, "category": r.scenario.category, "gap": r.scenario.known_gap,
                 "status": r.status, "severity": worst(r),
                 "first_failure": (r.failures[0].detail if r.failures else (r.error or ""))}
                for r in results if r.scenario.known_gap]
    gap_rows.sort(key=lambda g: (rank.get(g["severity"], 99), g["scenario"]))

    def totals(counts: dict) -> dict:
        """Stage counts plus precision and recall for one set of counters."""
        return {s: {**{k: counts[s][k] for k in ("TP", "FP", "FN", "BAD")},
                    "precision": round(_ratio(counts[s]["TP"], counts[s]["TP"] + counts[s]["FP"]), 3),
                    "recall": round(_ratio(counts[s]["TP"], counts[s]["TP"] + counts[s]["FN"]), 3)}
                for s in STAGES}

    return {
        "scenarios": len(results), "status": dict(status),
        "stages": totals(stage), "stages_all": totals(stage_all),
        "categories": {k: dict(v) for k, v in sorted(by_cat.items())},
        "harm": harm, "known_gaps": gap_rows,
    }


def render_text(sm: dict, verbose: bool = False) -> str:
    """Plain-text report for the terminal."""
    st = sm["status"]
    new = st.get("fail", 0) + st.get("error", 0)
    known = st.get("known_gap", 0)
    out = [f"RUBRIC  {sm['scenarios']} scenarios | pass {st.get('pass', 0) + st.get('gap_fixed', 0)}"
           f" | FAIL {new + known} (new failures {new}, known bugs {known})"
           + (f" | known bugs now fixed, remove the tag: {st['gap_fixed']}" if st.get("gap_fixed") else ""), ""]
    for title, key in (("EXCLUDING known gaps (new regressions show here)", "stages"),
                       ("INCLUDING known gaps (the real error rate)", "stages_all")):
        out.append(title)
        out.append(f"{'stage':9}{'TP':>6}{'FP':>5}{'FN':>5}{'BAD':>5}  precision  recall")
        for s in STAGES:
            d = sm[key][s]
            out.append(f"{s:9}{d.get('TP', 0):>6}{d.get('FP', 0):>5}{d.get('FN', 0):>5}{d.get('BAD', 0):>5}"
                       f"  {d['precision']:>9.3f}  {d['recall']:.3f}")
        out.append("")
    out += ["", f"{'category':44}{'n':>4}{'pass':>6}{'fail':>6}{'gap':>5}"]
    for k, v in sm["categories"].items():
        out.append(f"{k + '  ' + CATEGORY_NAMES.get(k, ''):44}{v.get('total', 0):>4}{v.get('pass', 0) + v.get('gap_fixed', 0):>6}"
                   f"{v.get('fail', 0) + v.get('error', 0):>6}{v.get('known_gap', 0):>5}")
    out += ["", f"NEW FAILURES, i.e. regressions that are not known bugs (worst first): {len(sm['harm'])}"]
    cur = None
    for h in sm["harm"]:
        if h["severity"] != cur:
            cur = h["severity"]
            out.append(f"  [{cur}] {SEVERITY_TEXT.get(cur, '')}")
        out.append(f"    {h['scenario']}: {h['detail']}" if verbose else f"    {h['scenario']}")
    out += ["", f"KNOWN GAPS (real bugs the rubric found, worst first): {len(sm['known_gaps'])}"]
    for g in sm["known_gaps"]:
        flag = "NOW PASSING, remove the tag" if g["status"] == "gap_fixed" else g["severity"]
        out.append(f"  [{flag}] {g['scenario']}: {g['gap']}")
    return "\n".join(out)


def render_markdown(sm: dict) -> str:
    """Markdown report (written to docs/rubric-report.md)."""
    st = sm["status"]
    md = ["# Citation rubric report", "",
          f"**{sm['scenarios']} scenarios**: pass {st.get('pass', 0)}, new failures {st.get('fail', 0) + st.get('error', 0)}, "
          f"known bugs {st.get('known_gap', 0)} (these fail the tests until fixed), "
          f"bugs now fixed {st.get('gap_fixed', 0)}.", "",
          "## Stage totals", "",
          "TP = right, FP = a thing that should not exist, FN = a thing that is missing, BAD = a detail read wrongly. "
          "The first table leaves out scenarios tagged as known gaps (so a new regression cannot hide); "
          "the second includes them (the real error rate).", ""]
    for title, key in (("Excluding known gaps", "stages"), ("Including known gaps", "stages_all")):
        md += [f"**{title}**", "", "| stage | TP | FP | FN | BAD | precision | recall |", "|---|---|---|---|---|---|---|"]
        for s in STAGES:
            d = sm[key][s]
            md.append(f"| {s} | {d.get('TP', 0)} | {d.get('FP', 0)} | {d.get('FN', 0)} | {d.get('BAD', 0)} | {d['precision']} | {d['recall']} |")
        md.append("")
    md += ["", "## By category", "", "| cat | theme | n | pass | fail | known gap |", "|---|---|---|---|---|---|"]
    for k, v in sm["categories"].items():
        md.append(f"| {k} | {CATEGORY_NAMES.get(k, '')} | {v.get('total', 0)} | {v.get('pass', 0) + v.get('gap_fixed', 0)} | "
                  f"{v.get('fail', 0) + v.get('error', 0)} | {v.get('known_gap', 0)} |")
    md += ["", "## Failures, worst first", ""]
    if not sm["harm"]:
        md.append("None.")
    for h in sm["harm"]:
        md.append(f"- **{h['severity']}** `{h['scenario']}`: {h['detail']}")
    md += ["", "## Known gaps (real bugs the rubric found, worst first)", ""]
    if not sm["known_gaps"]:
        md.append("None.")
    for g in sm["known_gaps"]:
        md.append(f"- **{g['severity']}** `{g['scenario']}` ({g['status']}): {g['gap']}")
    return "\n".join(md) + "\n"
