"""Download the logged requests and responses of the deployed runtime and summarise them.

    python -m tools.exam_logs                 # last 3 hours
    python -m tools.exam_logs --hours 12      # a longer window
    python -m tools.exam_logs --show REQUEST_ID   # print one full request and response
    python -m tools.exam_logs --file ~/Downloads/logs-insights-results.json   # a console export

What it does: the pipeline logs one "exchange_request" and one "exchange_response" JSON
line per request (brief_auditor/pipeline.py, audit()). This reads them from the runtime's
CloudWatch log group, saves every line to runs/exam-logs-<time>.jsonl (git-ignored) and
prints one row per request: time, request_id, as_of, brief file, item count, verdicts,
abstain, Gateway status, LLM calls, seconds and any error.
Why: the leaderboard shows only totals. This shows what the exam sent and what we
answered for each case, so failing patterns (abstains, Gateway errors, slow briefs, many
CANNOT_VERIFY) can be found.
Needs AWS credentials (the same terminal as agentcore deploy), or --file: a CloudWatch Logs
Insights export from the AWS console (JSON or CSV with the @timestamp and @message columns). Exam requests have
opaque request IDs; our own --remote runs use "practice-brief-NN".
"""
import argparse
import json
import os
import time
from collections import Counter
from pathlib import Path

import boto3

ROOT = Path(__file__).resolve().parents[1]
PREFIX = "/aws/bedrock-agentcore/runtimes/"


def parse(message: str) -> dict | None:
    """Return the exchange JSON inside one log message, or None.

    The line may be plain ("INFO:brief_auditor:{...}") or wrapped by OpenTelemetry as a
    JSON record whose "body" holds our line, so both shapes are tried.
    """
    for _ in range(2):
        k = message.find("{")
        if k < 0:
            return None
        try:
            obj = json.loads(message[k:])
        except json.JSONDecodeError:
            return None
        if isinstance(obj, dict) and str(obj.get("event", "")).startswith("exchange_"):
            return obj
        body = obj.get("body") if isinstance(obj, dict) else None
        if not isinstance(body, str):
            return None
        message = body
    return None


def fetch(region: str, hours: float, group: str | None) -> list[dict]:
    """All exchange lines in the window, oldest first, each with its timestamp ("ts", ms)."""
    logs = boto3.client("logs", region_name=region)
    if group:
        groups = [group]
    else:
        groups = [g["logGroupName"] for page in logs.get_paginator("describe_log_groups").paginate(
            logGroupNamePrefix=PREFIX) for g in page["logGroups"]]
    if not groups:
        raise SystemExit(f"no log group under {PREFIX} in {region}: is the runtime deployed here?")
    start = int((time.time() - hours * 3600) * 1000)
    out, seen = [], set()
    for g in groups:
        pages = logs.get_paginator("filter_log_events").paginate(
            logGroupName=g, startTime=start, filterPattern='"exchange_"')
        for page in pages:
            for e in page["events"]:
                if e["eventId"] in seen:
                    continue
                seen.add(e["eventId"])
                obj = parse(e["message"])
                # The runtime prints each line twice (two log handlers): keep one per
                # (event, request_id).
                k = (obj or {}).get("event"), (obj or {}).get("request_id")
                if obj and k not in seen:
                    seen.add(k)
                    out.append({"ts": e["timestamp"], "log_group": g, **obj})
    return sorted(out, key=lambda x: x["ts"])


def read_export(path: str) -> list[dict]:
    """Exchange lines from a CloudWatch Logs Insights export (JSON or CSV), oldest first.

    Console: Logs Insights, query the runtime's log group for "exchange_", then
    "Export results" -> "Download table (JSON)" (or CSV). Each row has @timestamp and
    @message. Why: lets the logs be read without AWS credentials in this terminal.
    """
    import csv
    from datetime import datetime, timezone
    text = Path(path).expanduser().read_text(encoding="utf-8-sig")
    try:
        rows = json.loads(text)
        if isinstance(rows, dict):
            rows = rows.get("results") or rows.get("events") or []
    except json.JSONDecodeError:
        rows = list(csv.DictReader(text.splitlines(keepends=True)))
    out, seen = [], set()
    for r in rows:
        if isinstance(r, list):  # the API shape: [{"field": ..., "value": ...}, ...]
            r = {f.get("field"): f.get("value") for f in r}
        msg = r.get("@message") or r.get("message") or ""
        if isinstance(msg, dict):  # the JSON export keeps an OpenTelemetry record as an object
            msg = json.dumps(msg)
        obj = parse(msg)
        if not obj:
            continue
        k = obj.get("event"), obj.get("request_id")
        if k in seen:
            continue
        seen.add(k)
        ts = r.get("@timestamp") or r.get("timestamp") or ""
        try:
            ms = int(ts) if str(ts).isdigit() else int(datetime.strptime(str(ts)[:23], "%Y-%m-%d %H:%M:%S.%f")
                                                       .replace(tzinfo=timezone.utc).timestamp() * 1000)
        except ValueError:
            ms = 0
        out.append({"ts": ms, "log_group": "export", **obj})
    return sorted(out, key=lambda x: x["ts"])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=float, default=3)
    ap.add_argument("--region", default=os.environ.get("AWS_REGION", "us-east-1"))
    ap.add_argument("--group", help="log group name (default: every AgentCore runtime group)")
    ap.add_argument("--show", help="print the full request and response of one request_id")
    ap.add_argument("--file", help="read a CloudWatch Logs Insights export (JSON/CSV) instead of AWS")
    ap.add_argument("--trail", action="store_true",
                    help="print every item's decision trail (default: only CANNOT_VERIFY items)")
    a = ap.parse_args()
    show_trail = a.trail

    lines = read_export(a.file) if a.file else fetch(a.region, a.hours, a.group)
    out = ROOT / "runs" / f"exam-logs-{time.strftime('%Y%m%d-%H%M%S')}.jsonl"
    out.parent.mkdir(exist_ok=True)
    out.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in lines))

    reqs = {x.get("request_id"): x for x in lines if x["event"] == "exchange_request"}
    resps = [x for x in lines if x["event"] == "exchange_response"]
    if a.show:
        for x in lines:
            if x.get("request_id") == a.show:
                print(json.dumps(x, indent=1, ensure_ascii=False))
        return 0

    where = f"in {a.file}" if a.file else f"in the last {a.hours:g} h"
    print(f"{len(reqs)} requests, {len(resps)} responses {where} -> {out.relative_to(ROOT)}\n")
    print(f"{'time':<8} {'request_id':<34} {'as_of':<10} {'brief':<26} {'n':>2}  {'verdicts':<26} "
          f"{'gateway':<14} {'llm':>3} {'secs':>5}  note")
    totals, gw = Counter(), Counter()
    for r in resps:
        rid = r.get("request_id") or "?"
        q = reqs.get(rid, {})
        resp, st = r.get("response") or {}, r.get("stats") or {}
        items = resp.get("items", []) if isinstance(resp, dict) else []
        v = Counter((i.get("verdict", "?")[:4] + ("/" + i["error_type"][:6] if i.get("error_type") else ""))
                    for i in items)
        totals.update(i.get("verdict") for i in items)
        gw[str(st.get("gateway"))] += 1
        note = f"gateway: {st['gateway_error']}  " if st.get("gateway_error") else ""
        # Pages with almost no text-layer words that OCR did not read: citations there were
        # missed (hint 1: scans and citations inside images).
        pw, ocr = st.get("page_words") or [], set(st.get("ocr_pages") or [])
        unread = [i + 1 for i, w in enumerate(pw) if w < 30 and i + 1 not in ocr]
        if ocr:
            note += f"ocr {sorted(ocr)}  "
        if unread:
            note += f"UNREAD pages {unread}  "
        if resp.get("abstain"):
            note += f"ABSTAIN: {resp.get('abstain_reason')}"
        elif st.get("error"):
            note += f"error: {st['error']}"
        elif st.get("warnings"):
            note += f"warnings: {st['warnings'][:2]}"
        gwcol = str(st.get("gateway")) + (f" x{st['gateway_calls']}" if st.get("gateway_calls") else "")
        brief = (q.get("brief_url") or "").rsplit("/", 1)[-1][:26]
        print(f"{time.strftime('%H:%M:%S', time.localtime(r['ts'] / 1000)):<8} {rid[:34]:<34} "
              f"{str(q.get('as_of', '')):<10} {brief:<26} {len(items):>2}  "
              f"{', '.join(f'{k} {n}' for k, n in sorted(v.items()))[:26]:<26} "
              f"{gwcol[:14]:<14} {st.get('llm_calls', 0) or 0:>3} {st.get('total') or 0:>5.1f}  {note}")
        # Why each CANNOT_VERIFY item ended there (pipeline logs code codes + judge verdict),
        # and the decision trail: every model answer and step (judge._note).
        diag = st.get("diag") or {}
        for i in items:
            d = diag.get(i.get("key"))
            if d and (show_trail or i.get("verdict") == "CANNOT_VERIFY"):
                v = i.get("verdict") + (f"/{i['error_type']}" if i.get("error_type") else "")
                print(f"{'':10}{v:<28} {i['key'][:30]:<30} codes {','.join(d.get('codes') or [])}  judge {d.get('judge')}")
                for step in d.get("trail") or []:
                    print(f"{'':14}- " + " ".join(str(x) for x in step))
    print(f"\nverdicts: {dict(totals)}")
    print(f"gateway:  {dict(gw)}   (\"ok\" = the Gateway tool call worked; Architecture counts these)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
