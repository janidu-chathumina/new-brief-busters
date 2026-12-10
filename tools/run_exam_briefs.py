"""Run the full pipeline over every downloaded exam brief and show the verdicts.

    python -m tools.run_exam_briefs                      # real judge, OCR on (needs AWS)
    python -m tools.run_exam_briefs --judge mock         # offline: code findings only
    python -m tools.run_exam_briefs --compare runs/exam-logs-20261210-204929.jsonl

What it does: reads the briefs saved by tools.download_exam_briefs (runs/exam-briefs/ plus
index.jsonl) and runs the same steps the runtime runs -- extract, find citations, look up,
code checks, judge, assemble -- printing one line per citation and one summary line per
brief. The whole answer of each brief is written to runs/exam-replay-<time>.json.

With --compare it also reads a tools.exam_logs dump and marks every citation whose verdict
or error type CHANGED from what the deployed runtime answered, so the effect of a code
change on the real exam briefs can be seen before deploying.

Why: the leaderboard scores once an hour and only gives totals. These are the actual exam
briefs, so this shows which citation a change fixes or breaks, in about two minutes.
Needs AWS credentials for --judge real (Bedrock) and for OCR of the scanned briefs.
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BRIEFS = ROOT / "runs" / "exam-briefs"
# The exam's citations resolve against the practice database, so it is the default.
DEFAULT_CASES = ROOT / "practice/brief-auditor/case-database/cases.jsonl"


def logged_answers(path: str) -> dict[str, dict]:
    """Verdicts the deployed runtime gave, as {brief name: {key: "VERDICT/ERROR_TYPE"}}.

    Takes a tools.exam_logs dump. The exam sends the same briefs in the same order every
    hour with a fresh request ID each time, so the responses of the LAST complete run are
    matched to brief-11..34 by their order in time.
    """
    rows = [json.loads(line) for line in Path(path).open()]
    resp = {r["request_id"]: r for r in rows if r.get("event") == "exchange_response"}
    # The runtime prints each line twice (two log handlers), so keep one row per request
    # ID: counted twice, an hour of 24 briefs looks like 48 and the order shifts.
    starts = {r["request_id"]: r["ts"] for r in rows
              if r.get("event") == "exchange_request" and len(r["request_id"]) == 32}
    req = sorted((ts, rid) for rid, ts in starts.items())
    runs: dict[str, list[str]] = {}
    for ts, rid in req:
        runs.setdefault(time.strftime("%Y%m%d-%H", time.localtime(ts / 1000)), []).append(rid)
    full = [v for v in runs.values() if len(v) >= 24]
    if not full:
        return {}
    out = {}
    for i, rid in enumerate(full[-1]):
        items = resp.get(rid, {}).get("response", {}).get("items", [])
        out[f"brief-{11 + i}"] = {it["key"]: f"{it['verdict']}/{it.get('error_type') or '-'}"
                                  for it in items}
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--judge", default="real", choices=["real", "mock"])
    ap.add_argument("--ocr", default="textract", choices=["textract", "vision", "off"])
    ap.add_argument("--cases", default=str(DEFAULT_CASES))
    ap.add_argument("--compare", help="a tools.exam_logs dump to diff our verdicts against")
    ap.add_argument("--only", help="run one brief, e.g. brief-31")
    a = ap.parse_args()

    # config reads the environment at import, so these must be set before brief_auditor.
    os.environ["CASES_PATH"] = a.cases
    os.environ["JUDGE_MODE"] = a.judge
    os.environ["OCR_MODE"] = a.ocr
    sys.path.insert(0, str(ROOT / "app" / "agent"))
    from brief_auditor.assemble import build_response
    from brief_auditor.casedb import get_db
    from brief_auditor.checks import run_checks
    from brief_auditor.citations import find_items
    from brief_auditor.extract import extract_brief
    from brief_auditor.judge import judge_items

    index = [json.loads(line) for line in (BRIEFS / "index.jsonl").open()]
    briefs = [r for r in index if r.get("file") and r["brief"].startswith("brief-")]
    if a.only:
        briefs = [r for r in briefs if r["brief"].startswith(a.only)]
    if not briefs:
        raise SystemExit(f"no briefs in {BRIEFS}: run tools.download_exam_briefs first")
    was = logged_answers(a.compare) if a.compare else {}
    db = get_db()
    out, changed, undecided = {}, 0, 0

    for r in briefs:
        name = r["brief"].replace(".pdf", "")
        t0 = time.monotonic()
        try:
            doc = extract_brief((BRIEFS / r["file"]).read_bytes(), "pdf")
            items = find_items(doc, db)
            findings = {it.key: run_checks(it, db, r["as_of"]) for it in items}
            j = judge_items(items, findings, db, r["as_of"], time.monotonic() + 60)
            resp = build_response(items, findings, j, db, r["as_of"], doc)
        except Exception as e:                      # one bad brief must not stop the sweep
            print(f"{name:9} FAILED {type(e).__name__}: {e}")
            out[name] = {"error": f"{type(e).__name__}: {e}"}
            continue
        out[name] = resp
        secs = time.monotonic() - t0
        got = resp.get("items", [])
        n_cv = sum(1 for it in got if it["verdict"] == "CANNOT_VERIFY")
        undecided += n_cv
        print(f"\n{name}  ({len(got)} items, {n_cv} CANNOT_VERIFY, {secs:.1f}s"
              + (f", ABSTAIN: {resp.get('abstain_reason')}" if resp.get("abstain") else "") + ")")
        for it in got:
            now = f"{it['verdict']}/{it.get('error_type') or '-'}"
            before = was.get(name, {}).get(it["key"])
            mark = ""
            if before and before != now:
                mark = f"   <-- was {before}"
                changed += 1
            ev = (it.get("evidence") or "")[:46].replace("\n", " ")
            print(f"    {it['key']:22} {now:34} {ev!r}{mark}")
        for key in set(was.get(name, {})) - {it["key"] for it in got}:
            print(f"    {key:22} {'(not found now)':34}   <-- was {was[name][key]}")
            changed += 1

    dest = ROOT / "runs" / f"exam-replay-{time.strftime('%Y%m%d-%H%M%S')}.json"
    dest.write_text(json.dumps(out, indent=1, ensure_ascii=False))
    total = sum(len(v.get("items", [])) for v in out.values())
    print(f"\n{len(out)} briefs, {total} citations, {undecided} CANNOT_VERIFY "
          f"({undecided / total:.0%})" if total else "\nno citations")
    if was:
        print(f"{changed} citations changed from the deployed run")
    print(f"full answers -> {dest.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
