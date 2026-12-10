"""Send one brief link to the deployed runtime and print a short summary of the answer.

    python -m tools.try_brief                    # paste the link when asked (not shown)
    python -m tools.try_brief --as-of 2026-06-30

What it does: asks for a brief URL (for example the presigned S3 link of an exam brief that
keeps failing), sends {"task": "brief_auditor", "brief_url": ..., "as_of": ...} to the
deployed runtime with "agentcore invoke" (tools/eval/run.py remote_invoke) and prints the
item count, each item's key and verdict, or the abstain reason.
Why: the leaderboard shows only totals, and the exam logs come only after a scored run.
This tests one brief on the deployed code at once (e.g. a scan: did OCR read it?).
The link is read with getpass, so it is not shown, not kept in the shell history and
never printed: a presigned link holds temporary AWS credentials until it expires.
Needs the same terminal as agentcore deploy (AWS credentials, agentcore CLI).
"""
import argparse
import getpass
import json
import time

from tools.eval.run import remote_invoke


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--as-of", default=time.strftime("%Y-%m-%d"))
    a = ap.parse_args()
    url = getpass.getpass("brief URL (not shown): ").strip()
    if not url.startswith("https://"):
        print("not an https link")
        return 2
    req = {"task": "brief_auditor", "request_id": f"try-{int(time.time())}", "brief_url": url,
           "brief_format": "pdf", "as_of": a.as_of}
    t = time.monotonic()
    resp = remote_invoke(req)
    secs = time.monotonic() - t
    if "error" in resp and "items" not in resp:
        # The CLI output may echo the payload, so the link is cut out before printing.
        print("no JSON answer:", resp["error"].replace(url, "<brief_url>")[-400:])
        return 1
    items = resp.get("items", [])
    print(f"{len(items)} items in {secs:.1f} s   (request_id {req['request_id']}, for tools.exam_logs --show)")
    if resp.get("abstain"):
        print("ABSTAIN:", resp.get("abstain_reason"))
    for i in items:
        print(f"  {i.get('key', '?'):<28} {i.get('verdict', '?'):<14} {i.get('error_type') or ''}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
