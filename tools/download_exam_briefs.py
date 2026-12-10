"""Download the exam briefs that the scored runs sent to the deployed runtime.

    python -m tools.download_exam_briefs                # last 1.5 hours
    python -m tools.download_exam_briefs --hours 3

What it does: reads the runtime's APPLICATION_LOGS group (the vended log group, where each
InvokeAgentRuntime record holds the request payload), takes every brief_url, downloads the
PDF to runs/exam-briefs/ and writes runs/exam-briefs/index.jsonl (request_id, as_of, brief
file name, saved path). The request_id is the same one tools.exam_logs prints, so a brief
can be joined with our answer for it.
Why: the leaderboard shows only totals; with the PDFs we can run the pipeline on the exact
exam briefs and see which citations fail.
Links are presigned S3 links that expire about 1 hour after the request, so run this soon
after a scored run. The links hold temporary AWS credentials: they are never printed.
Needs AWS credentials (the same terminal as agentcore deploy). runs/ is git-ignored.
"""
import argparse
import json
import os
import re
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

import boto3

ROOT = Path(__file__).resolve().parents[1]
GROUP = "/aws/vendedlogs/bedrock-agentcore/runtime/APPLICATION_LOGS/BriefAuditor_default_agent-yqyG3k4D7Y"


def payload_of(message: str) -> dict | None:
    k = message.find("{")
    if k < 0:
        return None
    try:
        rec = json.loads(message[k:])
    except json.JSONDecodeError:
        return None
    body = rec.get("body") if isinstance(rec, dict) else None
    p = body.get("request_payload") if isinstance(body, dict) else None
    return p if isinstance(p, dict) and p.get("brief_url") else None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=float, default=1.5)
    ap.add_argument("--region", default=os.environ.get("AWS_REGION", "us-east-1"))
    ap.add_argument("--group", default=GROUP)
    a = ap.parse_args()

    logs = boto3.client("logs", region_name=a.region)
    start = int((time.time() - a.hours * 3600) * 1000)
    out_dir = ROOT / "runs" / "exam-briefs"
    out_dir.mkdir(parents=True, exist_ok=True)
    pages = logs.get_paginator("filter_log_events").paginate(
        logGroupName=a.group, startTime=start, filterPattern='"brief_url"')
    found = {}
    for page in pages:
        for e in page["events"]:
            p = payload_of(e["message"])
            if p and p.get("request_id") not in found:
                found[p["request_id"]] = (e["timestamp"], p)
    print(f"{len(found)} requests with a brief_url in the last {a.hours:g} h")

    index, ok = [], 0
    for rid, (ts, p) in sorted(found.items(), key=lambda kv: kv[1][0]):
        name = re.sub(r"[^A-Za-z0-9._-]", "_", Path(urlparse(p["brief_url"]).path).name) or "brief.pdf"
        dest = out_dir / f"{time.strftime('%H%M%S', time.localtime(ts / 1000))}__{rid[:8]}__{name}"
        err = None
        try:
            with urllib.request.urlopen(p["brief_url"], timeout=60) as r:
                dest.write_bytes(r.read())
            ok += 1
        except Exception as ex:  # the message of an HTTPError never holds the link
            err = f"{type(ex).__name__}: {str(ex)[:80]}"
        print(f"  {dest.name:<60} {'saved' if not err else 'FAILED ' + err}")
        index.append({"request_id": rid, "as_of": p.get("as_of"), "brief": name, "time_ms": ts,
                      "file": dest.name if not err else None, "error": err})
    (out_dir / "index.jsonl").write_text("".join(json.dumps(x) + "\n" for x in index))
    print(f"\n{ok}/{len(index)} downloaded -> {out_dir.relative_to(ROOT)}/ (index.jsonl lists them)")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
