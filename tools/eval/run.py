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
import math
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
        "practice": ROOT / "practice" / "brief-auditor",
        "fixtures": ROOT / "fixtures",
        # Pramod's 20 golden briefs (tests/golden/README.md); git-ignored, event-use only.
        "golden": ROOT / "tests" / "golden" / "local",
        "golden-real": ROOT / "tests" / "golden" / "real",
        # Overfitting check: briefs citing only rulings no other set uses (tests/golden/holdout/README.md).
        "golden-holdout": ROOT / "tests" / "golden" / "holdout"}
# The golden set has no database of its own: it uses the practice one.
PRACTICE_DB = SETS["practice"] / "case-database" / "cases.jsonl"
# USD per 1M tokens: (input, output, cache read, cache write), by model family (matched inside
# the model ID, so Bedrock "global." / "us." profiles and Anthropic IDs all match). Anthropic
# list prices (11 Dec): Bedrock may differ, check its pricing page before quoting a figure.
# Haiku 5.5 is the price for prompts up to 100K tokens (every judge prompt is far smaller).
PRICES = {"haiku-4-5": (1.0, 5.0, 0.10, 1.25),
          "haiku-5-5": (0.10, 0.50, 0.01, 0.125),
          "sonnet-4-6": (3.0, 15.0, 0.30, 3.75),
          "sonnet-5-5": (2.0, 10.0, 0.10, 2.50)}


def price_for(model_id: str):
    """The PRICES row for a model ID, or None if the family is not listed."""
    return next((p for fam, p in PRICES.items() if fam in (model_id or "")), None)


def model_usd(stats: dict, override=None) -> float | None:
    """Model-token cost of one brief from stats["tokens_by_model"] (judge.py), or None.

    None when a model has no price, or when the stats have no per-model split (an older run).
    `override` (--price-per-million INPUT OUTPUT) prices every model the same, cache reads at
    0.1x and writes at 1.25x of INPUT. Textract pages and vision-OCR tokens are not included.
    """
    rows = stats.get("tokens_by_model")
    if not rows:
        return 0.0 if not stats.get("input_tokens") and not stats.get("output_tokens") else None
    total = 0.0
    for model_id, t in rows.items():
        p = (override[0], override[1], override[0] * 0.1, override[0] * 1.25) if override else price_for(model_id)
        if p is None:
            return None
        uncached = t["input"] - t["cache_read"] - t["cache_write"]
        total += (uncached * p[0] + t["output"] * p[1] + t["cache_read"] * p[2] + t["cache_write"] * p[3]) / 1e6
    return total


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


def deployed_models() -> dict[str, str]:
    """MODEL_ID and ESCALATE_MODEL_ID as agentcore/agentcore.json sets them for the runtime."""
    try:
        runtimes = json.loads((ROOT / "agentcore" / "agentcore.json").read_text()).get("runtimes") or []
    except (OSError, ValueError):
        return {}
    env = {e.get("name"): e.get("value") for r in runtimes for e in (r.get("envVars") or [])
           if isinstance(e, dict)}
    return {k: env[k] for k in ("MODEL_ID", "ESCALATE_MODEL_ID", "MRH_CHECK_MODEL_ID", "JUDGE_EFFORT",
                                "ESCALATE_EFFORT", "OUTLINE_EFFORT", "MRH_CHECK_EFFORT", "PROMPT_CACHE")
            if env.get(k)}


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
    ap.add_argument("--model", help="override the active judge's Bedrock profile")
    ap.add_argument("--golden-text", action="store_true", help="use fixtures/golden read.json instead of PDF extraction")
    ap.add_argument("--price-per-million", type=float, nargs=2, metavar=("INPUT", "OUTPUT"),
                    help="USD input and output prices for a single-model replay")
    # --port: port of the local web server for synthetic briefs (must match synth --base-url).
    ap.add_argument("--port", type=int, default=8765)
    # -v: print every item, not only the ones that are not fully right.
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args()

    if a.golden_text and (a.set != "fixtures" or a.remote):
        ap.error("--golden-text requires a local --set fixtures replay")
    if a.set == "golden-real" and a.remote:
        ap.error("--set golden-real requires local replay")
    folder = SETS.get(a.set, Path(a.set))
    if a.set == "golden-real" and not all(
        (folder / name).is_file() for name in ("requests.jsonl", "answers.jsonl")
    ):
        ap.error(f"--set golden-real requires the local requests and answers in {folder}")
    if a.set == "practice" and not folder.joinpath("requests.jsonl").exists():
        folder = Path.home() / "environment" / "practice" / "brief-auditor"
    # A set made by synth.py always has ocr_mock.json; the practice set does not.
    synthetic = (folder / "ocr_mock.json").exists()
    # env must be set before brief_auditor is imported (config reads it at import)
    # setdefault: a value already set in the shell wins over these defaults.
    # JUDGE_MODE: "mock" = fake judge (free, offline); "real" = Bedrock.
    os.environ.setdefault("ALLOW_FILE_URLS", "1")  # the runner reads briefs from local files
    os.environ.setdefault("JUDGE_MODE", "real" if (a.real or a.remote) else "mock")
    if os.environ["JUDGE_MODE"] == "real" and not a.remote:
        # Judge with the deployed models: ESCALATE_MODEL_ID is set only in agentcore.json,
        # so without this a real run had no escalation and a Haiku forced step, unlike the
        # runtime (real golden brief 11 was judged that way on 11 Dec). Also for
        # JUDGE_MODE=real set in the shell, not only --real: that run had golden briefs 1
        # and 19 fail (no escalation) while the deployed settings passed both.
        for k, v in deployed_models().items():
            os.environ.setdefault(k, v)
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
    from brief_auditor.assemble import build_response
    from brief_auditor.casedb import get_db
    from brief_auditor.checks import run_checks
    from brief_auditor.citations import find_items
    from brief_auditor.datatypes import BriefDoc, Segment
    from brief_auditor.judge import judge_items
    from brief_auditor.pipeline import audit_with_stats
    from tools.eval.scorer import score_brief

    db = get_db()
    model_id = config.MODEL_ID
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
        original_url = req["brief_url"]
        if dash and a.remote:
            req["brief_url"] = original_url.replace("https://LEADERBOARD", dash.rstrip("/"))
        # Placeholder hosts (https://LEADERBOARD/..., golden https://GOLDEN_HOST/...): a local
        # run reads the PDF from the set's docs/ folder; the deployed runtime cannot.
        if original_url.startswith(("https://LEADERBOARD/", "https://GOLDEN_HOST/", "https://FIXTURE_HOST/")):
            if a.set == "golden-real":
                pdf_dir = ROOT / "real-tests"
            else:
                pdf_dir = folder / ("pdf" if "FIXTURE_HOST" in original_url else "docs")
            local = pdf_dir / original_url.rsplit("/", 1)[1]
            if a.remote and "GOLDEN_HOST" in req["brief_url"]:
                print("the golden set runs locally only (the runtime cannot read our files)")
                return 2
            if not a.remote and local.exists():
                req["brief_url"] = local.resolve().as_uri()
            elif a.set == "golden-real":
                ap.error(f"Missing PDF for local replay: {local}")
            elif not a.remote and dash and not a.golden_text:
                req["brief_url"] = original_url.replace("https://LEADERBOARD", dash.rstrip("/"))
        t = time.monotonic()
        if a.remote:
            # No token stats come back from the remote runtime.
            resp, stats = remote_invoke(req), {}
        elif a.golden_text:
            raw = json.loads((folder / "golden" / Path(original_url).stem / "read.json").read_text())
            raw["segments"] = [Segment(**segment) for segment in raw["segments"]]
            doc = BriefDoc(**raw)
            items = find_items(doc, db)
            as_of = req["as_of"]
            findings = {item.key: run_checks(item, db, as_of) for item in items}
            stats = {}
            judgements = judge_items(items, findings, db, as_of, t + config.DEADLINE_SECONDS, stats)
            resp = build_response(items, findings, judgements, db, as_of, doc)
        else:
            resp, stats = audit_with_stats(req)
        secs = time.monotonic() - t
        ans = answers.get(req["request_id"])
        sc = score_brief(resp, ans, db) if ans else {"score": None, "pass": None, "items": [], "extra": [], "invalid": [], "leak": False}
        invalid += bool(sc["invalid"])
        usd = None
        if config.JUDGE_MODE == "mock" and not a.remote and (a.golden_text or config.OCR_MODE in {"off", "mock"}):
            usd = 0.0
        elif (not a.remote and not (config.OCR_MODE == "vision" and stats.get("ocr_pages"))
              and not any("vision model used" in w for w in stats.get("warnings") or [])):
            # Each model's tokens at its own price (escalation and holding checks run on Sonnet).
            # A brief read by the vision OCR fallback has uncounted tokens: no cost shown for it.
            usd = model_usd(stats, a.price_per_million)
        results.append({"n": n, "request_id": req["request_id"], "seconds": round(secs, 4), "usd": usd,
                        "model": model_id, "golden_text": a.golden_text,
                        "stats": stats, "score": sc, "response": resp})
        cost = f"${usd:.4f}" if usd is not None else "cost n/a"
        print(f"\n=== brief {n}  score={sc['score']}  {'PASS' if sc['pass'] else 'FAIL'}  "
              f"{secs:.1f}s  llm_calls={stats.get('llm_calls', 0)}  {cost}  ocr={stats.get('ocr_pages')}")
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
        p95 = secs[max(0, math.ceil(0.95 * len(secs)) - 1)]
        usd = (sum(r["usd"] for r in results) / len(results)
               if all(r["usd"] is not None for r in results) else None)
        false_flags = sum(it["why"] == "false FLAG" for r in scored for it in r["score"]["items"])
        missed = sum(it["expected"].startswith("FLAGGED") and it["why"] != "ok"
                     for r in scored for it in r["score"]["items"])
        calls = sum(r["stats"].get("llm_calls", 0) for r in results)
        invalid_replies = sum(r["stats"].get("judge_reply_failures", 0) for r in results)
        cost = f"${usd:.4f}/brief" if usd is not None else "cost n/a"
        print(f"\nMEAN {mean:.3f}  PASS {passes}/{len(scored)}  p95 {p95:.3f}s  {cost}  "
              f"false flags {false_flags}  missed errors {missed}  invalid responses {invalid}  "
              f"invalid judge replies {invalid_replies}  model calls {calls}")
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
            w.writerow([stamp, sha, a.set, os.environ["JUDGE_MODE"], model_id, round(mean, 3),
                        round(passes / len(scored), 3), p95, round(usd, 5) if usd is not None else ""])
    return 1 if invalid else 0


if __name__ == "__main__":
    sys.exit(main())
