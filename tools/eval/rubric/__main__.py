"""Command line for the rubric: python -m tools.eval.rubric [options].

Options:
  --only A,C | text   run only these categories (letters) or scenarios whose id contains text
  --verbose           show the detail of every failure
  --json FILE         also write the summary as JSON
  --md FILE           also write the markdown report (for docs/rubric-report.md)

Exit code 1 if any scenario fails. Known bugs (tagged known_gap) count as failures too: a
bug must stay red until it is fixed. The report still lists them apart from new failures.
"""
from __future__ import annotations

import argparse
import importlib
import json
import sys

from .engine import run_scenario
from .report import render_markdown, render_text, summarize

# One module per group of scenarios. A missing module is skipped, so the rubric runs
# while the groups are still being written.
CASE_MODULES = ["cases_extract", "cases_lookup", "cases_quotes", "cases_weird", "cases_security"]


def load_scenarios() -> list:
    """Import every scenario module and return all scenarios, checking ids are unique."""
    out = []
    for name in CASE_MODULES:
        full = f"tools.eval.rubric.{name}"
        try:
            mod = importlib.import_module(full)
        except ModuleNotFoundError as e:
            if e.name == full:
                continue  # this group is not written yet
            raise
        out += list(mod.SCENARIOS)
    seen: set[str] = set()
    for sc in out:
        if sc.id in seen:
            raise SystemExit(f"duplicate scenario id: {sc.id}")
        seen.add(sc.id)
    return out


def main(argv=None) -> int:
    """Run the selected scenarios, print the report, return the exit code."""
    ap = argparse.ArgumentParser(prog="python -m tools.eval.rubric")
    ap.add_argument("--only", default="", help="categories (A,C) or text in the scenario id")
    ap.add_argument("--verbose", action="store_true")
    ap.add_argument("--json")
    ap.add_argument("--md")
    a = ap.parse_args(argv)

    scenarios = load_scenarios()
    if a.only:
        wanted = [w.strip() for w in a.only.split(",") if w.strip()]
        scenarios = [s for s in scenarios if s.category in wanted or any(w in s.id for w in wanted)]
    results = [run_scenario(s) for s in scenarios]
    sm = summarize(results)
    print(render_text(sm, a.verbose))
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump(sm, f, indent=2)
    if a.md:
        with open(a.md, "w", encoding="utf-8") as f:
            f.write(render_markdown(sm))
    st = sm["status"]
    # A known bug is still a failing scenario, so it also gives exit code 1.
    return 1 if (st.get("fail", 0) or st.get("error", 0) or st.get("known_gap", 0)) else 0


if __name__ == "__main__":
    sys.exit(main())
