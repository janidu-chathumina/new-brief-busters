"""Print (and save) the overrule map the agent computes from cases.jsonl, to eyeball on Day 1.

How to run:

    python -m tools.build_overrule_map --cases app/agent/data/cases.jsonl

Optional flag: --out (default runs/overrule_map.json).

What it does:
- Loads the case database with the agent's own code (CaseDB). While loading, the agent
  scans every ruling for overruling sentences ("... is overruled") and builds the
  "overrule map": old case -> the later rulings that overrule it.
- Prints one line per edge from db.overrule_report(), sorted by date: overruling date, old
  case and citations <- overruling case, then the sentence (160 characters). "WEAK" marks
  vague wording (a hint only); "[OTHER GROUNDS]" marks rulings overruled only on other
  grounds (the holding is still good law).
- Prints how many overrulings were found and the first few parse problems.
- Saves the full map as JSON.

Why it exists:
- The OVERRULED check depends on this map. On Day 1 a person reads the list against the
  real data to catch missed or wrong overrulings (for example new wording), before the
  agent is trusted.
"""
import argparse
import json
import sys
from pathlib import Path

# Make the agent package (app/agent/brief_auditor) importable from the repo root.
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app" / "agent"))

from brief_auditor.casedb import CaseDB, load_records  # noqa: E402


def main():
    """Command-line entry point: build the overrule map, print it and save it to --out."""
    ap = argparse.ArgumentParser()
    # --cases: the database to check (default: the copy bundled with the agent).
    ap.add_argument("--cases", default=str(ROOT / "app" / "agent" / "data" / "cases.jsonl"))
    ap.add_argument("--out", default=str(ROOT / "runs" / "overrule_map.json"))
    a = ap.parse_args()
    # Building CaseDB also builds the sorted overruled index (db.overruled_index).
    db = CaseDB(load_records(a.cases))
    rows = db.overrule_report()
    # One block per edge, oldest overruling first. WEAK = vague wording (only a hint for the
    # judge); [OTHER GROUNDS] = overruled on other grounds (the holding may be good law).
    for r in rows:
        tag = ("  WEAK" if r["tier"] == "weak" else "") + ("  [OTHER GROUNDS]" if r["other_grounds"] else "") \
            + ("  [PARTIAL]" if r.get("partial") else "")
        print(f"{r['date']}  {r['overruled_name']} ({', '.join(r['overruled_citations'])}) "
              f"<- {r['by_name']} [{r['by_case_id']}]{tag}\n    {r['sentence']}\n")
    weak = sum(r["tier"] == "weak" for r in rows)
    print(f"{len(rows)} overrulings found ({weak} weak) in {len(db.records)} records. "
          f"Parse problems: {db.problems[:5]}")
    Path(a.out).parent.mkdir(exist_ok=True)
    Path(a.out).write_text(json.dumps(db.overruled_index, indent=1))


if __name__ == "__main__":
    main()
