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
from brief_auditor.overruling import export_index  # noqa: E402


def main():
    """Command-line entry point: build the overrule map, print it and save it to --out."""
    ap = argparse.ArgumentParser()
    # --cases: the database to check (default: the copy bundled with the agent).
    ap.add_argument("--cases", default=str(ROOT / "app" / "agent" / "data" / "cases.jsonl"))
    ap.add_argument("--out", default=str(ROOT / "runs" / "overrule_map.json"))
    ap.add_argument("--scope-out", help="separate index loaded by the runtime",
                    default=str(ROOT / "runs" / "overrule_index.json"))
    a = ap.parse_args()
    # Building CaseDB also builds the sorted overruled index (db.overruled_index).
    cases_path = Path(a.cases)
    db = CaseDB(load_records(cases_path))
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
    out, scoped = Path(a.out), Path(a.scope_out)
    if out.resolve() == scoped.resolve():
        ap.error("--out and --scope-out must be different paths")
    out.parent.mkdir(parents=True, exist_ok=True)
    scoped.parent.mkdir(parents=True, exist_ok=True)
    legacy = ("by_case_id", "by_date", "sentence_start", "sentence_end", "phrase", "other_grounds", "partial", "weak")
    out.write_text(json.dumps({cid: [{k: edge[k] for k in legacy} for edge in edges]
                               for cid, edges in db.overruled_index.items()}, indent=1))
    scoped.write_text(json.dumps(export_index(db, cases_path), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
