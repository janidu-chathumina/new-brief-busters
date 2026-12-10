"""Run a set of briefs through the agent and score them.

How to run:

    python -m tools.eval.run --set synthetic            # offline: mock judge, mock OCR
    python -m tools.eval.run --set synthetic --real     # real Bedrock judge (needs AWS creds)
    python -m tools.eval.run --set practice --real      # Cloud IDE practice briefs (Day 1)
    python -m tools.eval.run --set practice --remote    # the deployed runtime (agentcore invoke)
    python -m tools.eval.run --set synthetic --only 3 -v

Saves runs/<timestamp>-<sha>.json and appends runs/history.csv.

What it does:
- A "set" is a folder with requests.jsonl, answers.jsonl (optional) and the case database.
  "synthetic" and "practice" are short names; any other value is used as a folder path
  (for example runs/synth_real made by synth.py).
- Three ways to run the agent:
  1. In-process (default): calls the pipeline code directly, with a mock (fake) AI judge.
  2. --real: in-process, but with the real Bedrock AI judge (costs money, needs AWS login).
  3. --remote: sends each request to the deployed AgentCore runtime ("agentcore invoke").
- For synthetic sets it serves the brief PDFs on a small local web server, so the agent
  fetches them by URL just like in the exam.
- Scores each brief with scorer.py and prints problems, then the mean score, pass count,
  95th-percentile time (p95) and cost per brief.
- Saves every result to runs/ so we can compare runs over time (one row per run in
  history.csv, tagged with the git commit).

Why it exists:
- The real leaderboard only scores once an hour (and mixes the last few runs). This gives a score in about a minute.
- One command checks the fake set, the practice set and the deployed agent, so every
  change can be tested the same way before deploy.
"""
from __future__ import annotations

import argparse
import csv
import functools
import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# Short names for the known sets. "practice" is where the Cloud IDE puts the practice briefs.
SETS = {"synthetic": Path(__file__).parent / "synthetic",
        "practice": Path.home() / "environment" / "practice" / "brief-auditor",
        # Pramod's 20 golden briefs (tests/golden/README.md); git-ignored, event-use only.
        "golden": ROOT / "tests" / "golden" / "local"}
# The golden set has no database of its own: it uses the practice one.
PRACTICE_DB = ROOT / "practice" / "brief-auditor" / "case-database" / "cases.jsonl"
# USD per 1M tokens (input, output). TODO: fill from the Bedrock pricing page on Day 1.
PRICES = {"global.anthropic.claude-haiku-4-5-20251001-v1:0": (1.0, 5.0)}


def serve(folder: Path, port: int) -> ThreadingHTTPServer:
    """Start a local web server for a folder, in a background thread.

    Takes the folder and the port. Returns the server (call .shutdown() when done).
    Why: requests have a brief_url; this lets the agent download the synthetic briefs
    with a plain GET, the same way it downloads exam briefs.
    """
    class Quiet(SimpleHTTPRequestHandler):
        """A file server that does not print a log line for every request."""

        def log_message(self, *args):
            """Do nothing, so the run output stays readable."""
            pass

    handler = functools.partial(Quiet, directory=str(folder))
    # 127.0.0.1 = only this machine can reach it.
    srv = ThreadingHTTPServer(("127.0.0.1", port), handler)
    # daemon=True: the thread stops by itself when the program ends.
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def remote_invoke(req: dict) -> dict:
    """Send one request to the deployed agent with "agentcore invoke".

    Takes the request dict. Returns the agent's JSON answer, or {"error": <last 500 chars
    of output>} if no JSON was found. Times out after 180 seconds.
    Why: to score the real deployed runtime, not only the local code.
    """
    # agentcore invoke must run inside the scaffold (where agentcore/agentcore.json is).
    # Set AGENTCORE_PROJECT=~/environment/shared/BriefAuditor when running from this repo.
    project = os.environ.get("AGENTCORE_PROJECT") or None
    out = subprocess.run(["agentcore", "invoke", "--runtime", "agent", "--payload", json.dumps(req)],
                         capture_output=True, text=True, timeout=180, cwd=project).stdout
    # The CLI prints other text around the answer; keep only the part from the first "{"
    # to the last "}".
    start = out.find("{")
    end = out.rfind("}")
    return json.loads(out[start:end + 1]) if start >= 0 else {"error": out[-500:]}


def git_sha() -> str:
    """Return the short git commit id of the repo, or "nogit" if git is not available.

    Why: each saved run is tagged with the code version that produced it.
    """
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True,
                              text=True).stdout.strip() or "nogit"
    except Exception:
        return "nogit"


def main() -> int:
    """Command-line entry point: run and score every brief in the chosen set.

    Returns the exit code: 1 if any response was invalid (broke the contract or leaked the
    token), else 0. So a script or CI can stop on invalid output.
    """
    ap = argparse.ArgumentParser()
    # --set: "synthetic", "practice", or a folder path.
    ap.add_argument("--set", default="synthetic")
    # --only N: run just brief number N (counted from 1), for debugging one brief.
    ap.add_argument("--only", type=int)
    ap.add_argument("--real", action="store_true", help="use the real Bedrock judge")
    ap.add_argument("--remote", action="store_true", help="invoke the deployed runtime")
    # --model: try another Bedrock model id for the judge (sets MODEL_ID).
    ap.add_argument("--model")
    # --port: port of the local web server for synthetic briefs (must match synth --base-url).
    ap.add_argument("--port", type=int, default=8765)
    # -v: print every item, not only the ones that are not fully right.
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args()

    folder = SETS.get(a.set, Path(a.set))
    # A set made by synth.py always has ocr_mock.json; the practice set does not.
    synthetic = (folder / "ocr_mock.json").exists()
    # env must be set before brief_auditor is imported (config reads it at import)
    # setdefault: a value already set in the shell wins over these defaults.
    # JUDGE_MODE: "mock" = fake judge (free, offline); "real" = Bedrock.
    os.environ.setdefault("ALLOW_FILE_URLS", "1")  # the runner reads briefs from local files
    os.environ.setdefault("JUDGE_MODE", "real" if (a.real or a.remote) else "mock")
    if synthetic:
        # OCR_MODE=mock: read scanned-page text from ocr_mock.json instead of calling OCR.
        os.environ.setdefault("OCR_MODE", "mock")
        os.environ.setdefault("OCR_MOCK_FILE", str(folder / "ocr_mock.json"))
    # The case database is either next to the briefs (synthetic) or in case-database/
    # (the layout of the practice folder).
    db_path = folder / "cases.jsonl"
    if not db_path.exists():
        db_path = folder / "case-database" / "cases.jsonl"
    if not db_path.exists():
        db_path = PRACTICE_DB
    # CASES_PATH tells the agent which case database to load.
    os.environ.setdefault("CASES_PATH", str(db_path))
    if a.model:
        os.environ["MODEL_ID"] = a.model
    sys.path.insert(0, str(ROOT / "app" / "agent"))

    # Imported only now, after the env vars above are set (see the note above).
    from brief_auditor import config
    from brief_auditor.casedb import get_db
    from brief_auditor.pipeline import audit_with_stats
    from tools.eval.scorer import score_brief

    db = get_db()
    reqs = [json.loads(l) for l in open(folder / "requests.jsonl") if l.strip()]
    # Right answers by request_id. A set without answers.jsonl still runs, but is not scored.
    answers = {}
    if (folder / "answers.jsonl").exists():
        for l in open(folder / "answers.jsonl"):
            if l.strip():
                x = json.loads(l)
                answers[x["request_id"]] = x
    # DASHBOARD_URL: the real leaderboard URL. Practice requests contain the placeholder
    # "https://LEADERBOARD" in brief_url, which is replaced with this below.
    dash = os.environ.get("DASHBOARD_URL", "")
    # Without it every brief fails to download ("internal error: ConnectError", score 0.3),
    # which looks like a broken agent. Stop early with a clear message instead.
    if a.remote and not dash and any("https://LEADERBOARD" in r.get("brief_url", "") for r in reqs):
        print("DASHBOARD_URL is not set: export DASHBOARD_URL=<leaderboard URL> first")
        return 2
    # Serve local PDFs only for synthetic sets run in-process. The deployed runtime cannot
    # reach our localhost, so no server for --remote.
    srv = serve(folder, a.port) if synthetic and not a.remote else None

    results, invalid = [], 0
    for n, req in enumerate(reqs, start=1):
        if a.only and n != a.only:
            continue
        if dash:
            req["brief_url"] = req["brief_url"].replace("https://LEADERBOARD", dash.rstrip("/"))
        # Placeholder hosts (https://LEADERBOARD/..., golden https://GOLDEN_HOST/...): a local
        # run reads the PDF from the set's docs/ folder; the deployed runtime cannot.
        if req["brief_url"].startswith(("https://LEADERBOARD/", "https://GOLDEN_HOST/")):
            local = folder / "docs" / req["brief_url"].rsplit("/", 1)[1]
            if a.remote and "GOLDEN_HOST" in req["brief_url"]:
                print("the golden set runs locally only (the runtime cannot read our files)")
                return 2
            if not a.remote and local.exists():
                req["brief_url"] = "file://" + str(local.resolve())
        t = time.monotonic()
        if a.remote:
            # No token stats come back from the remote runtime.
            resp, stats = remote_invoke(req), {}
        else:
            resp, stats = audit_with_stats(req)
        secs = time.monotonic() - t
        ans = answers.get(req["request_id"])
        sc = score_brief(resp, ans, db) if ans else {"score": None, "pass": None, "items": [], "extra": [], "invalid": [], "leak": False}
        invalid += bool(sc["invalid"])
        # Cost = tokens x price per million tokens (0 if the model is not in PRICES).
        price = PRICES.get(config.MODEL_ID, (0, 0))
        usd = (stats.get("input_tokens", 0) * price[0] + stats.get("output_tokens", 0) * price[1]) / 1e6
        results.append({"n": n, "request_id": req["request_id"], "seconds": round(secs, 2), "usd": round(usd, 5),
                        "stats": stats, "score": sc, "response": resp})
        print(f"\n=== brief {n}  score={sc['score']}  {'PASS' if sc['pass'] else 'FAIL'}  "
              f"{secs:.1f}s  llm_calls={stats.get('llm_calls', 0)}  ${usd:.4f}  ocr={stats.get('ocr_pages')}")
        if sc["invalid"]:
            print("  INVALID:", sc["invalid"][:3])
        for it in sc["items"]:
            if a.verbose or it["why"] != "ok":
                print(f"  {it['key']:<24} expected {it['expected']:<32} ours {it['ours']:<32} "
                      f"ev={'Y' if it['evidence_ok'] else 'n'} {it['score']:>5} {it['why']}")
        for k in sc["extra"]:
            print(f"  EXTRA ITEM: {k}")
    if srv:
        srv.shutdown()

    # Summary only over briefs that had answers.
    scored = [r for r in results if r["score"]["score"] is not None]
    if scored:
        mean = sum(r["score"]["score"] for r in scored) / len(scored)
        passes = sum(1 for r in scored if r["score"]["pass"])
        # p95 = the time that 95% of briefs finish within (shows the slow briefs, not the average).
        secs = sorted(r["seconds"] for r in results)
        p95 = secs[min(len(secs) - 1, int(0.95 * len(secs)))]
        usd = sum(r["usd"] for r in results) / max(1, len(results))
        print(f"\nMEAN {mean:.3f}  PASS {passes}/{len(scored)}  p95 {p95:.1f}s  ${usd:.4f}/brief  invalid {invalid}")
        # Save the full results (one JSON file per run) and add one summary row to history.csv.
        runs = ROOT / "runs"
        runs.mkdir(exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        sha = git_sha()
        (runs / f"{stamp}-{sha}.json").write_text(json.dumps(results, indent=1, default=str))
        new = not (runs / "history.csv").exists()
        with open(runs / "history.csv", "a", newline="") as f:
            w = csv.writer(f)
            # Write the header row only when the file is new.
            if new:
                w.writerow(["time", "sha", "set", "judge", "model", "mean", "pass_rate", "p95_s", "usd_per_brief"])
            w.writerow([stamp, sha, a.set, os.environ["JUDGE_MODE"], config.MODEL_ID, round(mean, 3),
                        round(passes / len(scored), 3), p95, round(usd, 5)])
    return 1 if invalid else 0


if __name__ == "__main__":
    sys.exit(main())
