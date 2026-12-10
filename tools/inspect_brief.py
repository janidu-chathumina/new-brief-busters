"""Show what the agent sees in one brief: extracted text stats, items, findings, verdicts.

How to run:

    python -m tools.inspect_brief path/to/brief.pdf --as-of 2026-06-30 [--cases cases.jsonl]

Add --text to also print the full extracted text.

What it does, step by step (the same steps as the agent):
1. Extracts the text from the PDF (or DOCX) and prints its size, page count, OCR pages and
   warnings, plus every piece of text that was REMOVED (struck-through, hidden, ...).
2. Finds the citation items and prints, for each one, the matching database record (or
   "NOT IN DB"), every place it is used (name, pin pages, quote), and the code check
   findings.
3. Runs the judge (mock by default) and prints the final JSON response (first 6000 chars).

Why it exists:
- When a brief scores badly, this shows WHICH step went wrong (text extraction, citation
  finding, code checks or the judge) without running the whole eval.
- It runs offline by default: mock judge and no OCR, so it is free and fast.
"""
import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    """Command-line entry point: inspect one brief file and print each step's result."""
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf")
    # --as-of: the date to check the law at (decides if an overruling counts yet).
    ap.add_argument("--as-of", required=True)
    # --cases: a different case database file (default: the agent's normal one).
    ap.add_argument("--cases")
    ap.add_argument("--text", action="store_true", help="print the extracted text")
    a = ap.parse_args()
    # Env vars must be set before brief_auditor is imported: its config reads them at import.
    if a.cases:
        os.environ["CASES_PATH"] = a.cases
    # Defaults: mock judge (no Bedrock calls) and OCR off (scanned pages stay empty).
    # setdefault: a value already set in the shell wins, for example JUDGE_MODE=real.
    os.environ.setdefault("JUDGE_MODE", "mock")
    os.environ.setdefault("OCR_MODE", "off")
    sys.path.insert(0, str(ROOT / "app" / "agent"))
    from brief_auditor.assemble import build_response
    from brief_auditor.casedb import get_db
    from brief_auditor.checks import run_checks
    from brief_auditor.citations import find_items
    from brief_auditor.extract import extract_brief
    from brief_auditor.fetch import detect_format
    from brief_auditor.judge import judge_items
    import time

    db = get_db()
    data = Path(a.pdf).read_bytes()
    # Step 1: text extraction (format is detected from the file bytes, not the name).
    doc = extract_brief(data, detect_format(data))
    print(f"chars {len(doc.text)}  pages {len(doc.page_starts)}  ocr {doc.ocr_pages}  warnings {doc.warnings}")
    for r in doc.removed:
        print("  REMOVED", r[:160])
    # Indented block quotes (rule E18): the citation right before or after one uses it as its quote.
    for s, e in doc.block_quotes:
        print(f"  BLOCK QUOTE {s}-{e}:", doc.text[s:e][:100].replace("\n", " "))
    if a.text:
        print(doc.text)
    # Step 2: find citation items, then run the code checks on each one.
    items = find_items(doc, db)
    findings = {i.key: run_checks(i, db, a.as_of) for i in items}
    for it in items:
        rec = it.record
        print(f"\n{it.key}  ->  {rec['case_name'] + ' [' + rec['case_id'] + ']' if rec else 'NOT IN DB'}  uses={len(it.uses)}")
        for u in it.uses:
            print(f"   name={u.brief_case_name!r} pins={u.pins} quote={(u.quote or '')[:90]!r}")
        for f in findings[it.key]:
            print(f"   {f.code:<24} {f.detail[:110]}")
    # Step 3: the judge, with a 60-second deadline, then build the final response.
    j = judge_items(items, findings, db, a.as_of, time.monotonic() + 60)
    print("\n" + json.dumps(build_response(items, findings, j, db, a.as_of, doc), indent=1)[:6000])


if __name__ == "__main__":
    main()
