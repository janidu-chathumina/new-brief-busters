"""Scenario rubric for brief-side extraction and database lookup/comparison (code only).

What it is: many hand-labelled scenarios (valid, invalid, swapped, not found, very weird).
Each scenario says what the RIGHT answer is, written from the contract (docs/brief.md) and
docs/matching-rules.md, never from what the code currently does. The engine runs the real
stage functions and counts true positives, false positives and false negatives.

Run it:  python -m tools.eval.rubric            (all scenarios, a table and a harm list)
         python -m tools.eval.rubric --only C   (one category)
         python -m tools.eval.rubric --verbose  (details of every failing scenario)

It needs no AWS, no model and no files: it drives find_items and run_checks directly.

Rule for what belongs here: a scenario must be something that can happen, either naturally
or because someone writes or crafts a brief that way. A scenario whose expectation is wrong,
or that depends on the case database (which TR fixes and a brief cannot change), is removed.

Removed on review (kept here so the reasoning is not lost):
- D13, D14  a ruling with no page markers gave PIN_OUT_OF_RANGE. Depends on the database;
            the contract says page breaks are marked inline, and a brief cannot create it.
            Day-1 check instead: count rulings in the real cases.jsonl without markers.
- I08, I09  a database record with no case_name (None or ""). The contract's schema
            guarantees a name, and a brief cannot create it.
- H17b      a planted sentence glued to the case name. The name is never output (it is only
            compared, and word containment still matches); the contract only forbids
            repeating planted text in the OUTPUT, which H17/H18 already guard.
Corrected on review:
- B13       "wrong first cite + right parallel" expected ONE item. The right answer is TWO:
            an unknown citation is its own (fabricated) citation, and merging it with a
            real parallel could hide a planted FABRICATED_CASE.
"""
import sys
from pathlib import Path

# Make the agent package (app/agent/brief_auditor) importable, like tools/eval/run.py does.
_AGENT = Path(__file__).resolve().parents[3] / "app" / "agent"
if str(_AGENT) not in sys.path:
    sys.path.insert(0, str(_AGENT))
