"""List exam citations whose answer changed between runs.

    python -m tools.exam_flips runs/exam-logs-*.jsonl
    python -m tools.exam_flips export.json --last 3     # a CloudWatch Logs Insights export

What it does: reads tools.exam_logs dumps (JSON lines) and/or Logs Insights exports (a JSON
list of {"@timestamp", "@message"}), groups the logged answers by brief file and citation, and
prints every citation that got more than one (verdict, error_type) across the runs, with how
often, the latest answer and its code findings. A run is one pass over the exam briefs.
Why: the leaderboard gives only totals. A citation that flips between runs on the same build
is where a brief passes or fails by chance; with mixed builds it shows which change moved it.
"""
import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path


def events(path: Path) -> list[dict]:
    """Every exchange_request / exchange_response record in one file, in file order."""
    text = path.read_text()
    rows = json.loads(text) if text.lstrip().startswith("[") else [json.loads(x) for x in text.splitlines() if x.strip()]
    out = []
    for row in rows:
        msg = row.get("@message", row) if isinstance(row, dict) else None
        if isinstance(msg, dict) and "body" in msg:
            msg = msg["body"]
        if isinstance(msg, str):
            k = msg.find("{")
            try:
                msg = json.loads(msg[k:]) if k >= 0 else None
            except json.JSONDecodeError:
                continue
            if isinstance(msg, dict) and isinstance(msg.get("body"), str):
                try:
                    msg = json.loads(msg["body"])
                except json.JSONDecodeError:
                    continue
        if isinstance(msg, dict) and msg.get("event") in ("exchange_request", "exchange_response"):
            out.append(msg)
    return out


def runs(paths: list[Path]) -> list[dict[str, dict]]:
    """One {brief file: response record} per run; a brief seen again starts the next run."""
    out: list[dict[str, dict]] = []
    for path in paths:
        brief_of, seen = {}, set()
        current: dict[str, dict] = {}
        for e in events(path):
            rid = e.get("request_id")
            if e["event"] == "exchange_request":
                brief_of[rid] = (e.get("brief_url") or "").rsplit("/", 1)[-1]
                continue
            brief = brief_of.get(rid)
            if not brief or brief.startswith("practice") or rid in seen:
                continue
            seen.add(rid)
            if brief in current:
                out.append(current)
                current = {}
            current[brief] = e
        if current:
            out.append(current)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("files", nargs="+", type=Path)
    ap.add_argument("--last", type=int, default=0, help="only the last N runs (0 = all)")
    a = ap.parse_args()
    rs = runs(a.files)
    if a.last:
        rs = rs[-a.last:]
    answers: dict[tuple[str, str], list[tuple[str, str | None]]] = defaultdict(list)
    latest: dict[tuple[str, str], tuple] = {}
    for run in rs:
        for brief, e in run.items():
            diag = (e.get("stats") or {}).get("diag") or {}
            for it in (e.get("response") or {}).get("items", []):
                key = (brief, it["key"])
                answers[key].append((it["verdict"], it["error_type"]))
                latest[key] = (it["verdict"], it["error_type"], it.get("confidence"),
                               (diag.get(it["key"]) or {}).get("codes"))
    flips = {k: Counter(v) for k, v in answers.items() if len(set(v)) > 1}
    print(f"{len(rs)} runs, {len(answers)} citations, {len(flips)} changed answer")
    for (brief, key), c in sorted(flips.items()):
        seen = ", ".join(f"{v}{'/' + t if t else ''} x{n}" for (v, t), n in c.most_common())
        v, t, conf, codes = latest[(brief, key)]
        print(f"{brief:14} {key:22} {seen}\n{'':14} latest: {v}{'/' + t if t else ''} {conf} {codes}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
