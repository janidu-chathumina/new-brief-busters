"""Run one pipeline section at a time on a real fixture brief, saving each section's output.

    python -m tools.stage read  1     # 1. fetch + PDF text + OCR      -> runs/stages/brief-01/read.json
    python -m tools.stage find  1     # 2. citations + lookup + checks -> runs/stages/brief-01/find.json
    python -m tools.stage judge 1     # 3. AI judge + final response   -> runs/stages/brief-01/judge.json

The number is the line of requests.jsonl (1-based), or give a path to a request .json file.
Each section reads the saved output of the one before it; if that file is missing it runs the
earlier section first. Edit a saved file (for example change the text in read.json) and rerun
the next section to test it alone. Delete the file, or pass --redo, to rebuild it.

Real data: BRIEF_FIXTURES (default ./fixtures) holds requests.jsonl, cases.jsonl and answers.jsonl;
the PDFs are in fixtures/pdf (BRIEF_PDFS).
read and find also print how they compare with answers.jsonl. Settings come from .env as usual
(JUDGE_MODE=mock runs the judge offline; OCR_MODE picks the OCR strategy).
"""
import argparse
import dataclasses
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(os.environ.get("BRIEF_FIXTURES", ROOT / "fixtures"))
PDFS = Path(os.environ.get("BRIEF_PDFS", FIXTURES / "pdf"))
os.environ.setdefault("CASES_PATH", str(FIXTURES / "cases.jsonl"))  # before config is imported
sys.path.insert(0, str(ROOT / "app" / "agent"))

from brief_auditor import config  # noqa: E402
from brief_auditor.casedb import get_db  # noqa: E402
from brief_auditor.datatypes import BriefDoc, CitationItem, CitationUse, Finding, Segment  # noqa: E402


def load_request(src: str) -> dict:
    """Request N of requests.jsonl (PDF URL pointed at the local file), or a request .json file."""
    if Path(src).is_file():
        return json.loads(Path(src).read_text())
    line = (FIXTURES / "requests.jsonl").read_text().splitlines()[int(src) - 1]
    return json.loads(line.replace("https://FIXTURE_HOST/practice/brief-auditor/docs", f"file://{PDFS}"))


def expected(request: dict) -> list[dict] | None:
    """The reference items for this request from answers.jsonl, or None."""
    path = FIXTURES / "answers.jsonl"
    for line in path.read_text().splitlines() if path.is_file() else []:
        row = json.loads(line)
        if row["request_id"] == request["request_id"]:
            return row["items"]
    return None


GOLDEN = False  # --golden: find and judge take their input from fixtures/golden (true data), not from earlier runs


def stage_file(request: dict, name: str, src: bool = False) -> Path:
    """runs/stages/<brief>/<name>.json; with --golden, outputs go to runs/stages-golden and inputs (src) come from fixtures/golden."""
    stem = Path(request["brief_url"]).stem
    d = FIXTURES / "golden" / stem if src and GOLDEN else ROOT / "runs" / ("stages-golden" if GOLDEN else "stages") / stem
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{name}.json"


def golden_expect(request: dict) -> dict | None:
    """True text, citations and planted traps for this brief, written by `python -m tools.golden`."""
    f = FIXTURES / "golden" / Path(request["brief_url"]).stem / "expected.json"
    return json.loads(f.read_text()) if f.is_file() else None


def read_report(doc: BriefDoc, g: dict) -> str:
    """Score the extracted text against the true text: keys present, planted traps absent, text similarity."""
    from difflib import SequenceMatcher
    norm = lambda s: " ".join(s.split())  # noqa: E731
    got = norm(doc.text)
    lost = [k for k in g["keys"] if k not in got]
    leaked = [s for s in g["forbidden"] if s in got]
    ratio = SequenceMatcher(None, norm(g["text"]), got, autojunk=False).ratio()
    return f"vs true text: similarity {ratio:.3f}  citations lost {lost}  planted text leaked {leaked}"


# ---------------------------------------------------------------- 1. read
def run_read(request: dict) -> BriefDoc:
    from brief_auditor.extract import extract_brief
    from brief_auditor.fetch import fetch_brief
    data, fmt = fetch_brief(request["brief_url"], hint=request.get("brief_format"))
    doc = extract_brief(data, fmt)
    stage_file(request, "read").write_text(json.dumps(dataclasses.asdict(doc), indent=1))
    return doc


def get_doc(request: dict, redo: bool = False) -> BriefDoc:
    f = stage_file(request, "read", src=True)
    if GOLDEN and not f.is_file():
        raise SystemExit(f"no golden data at {f}: run `python -m tools.golden` first")
    if not GOLDEN and (redo or not f.is_file()):
        return run_read(request)
    d = json.loads(f.read_text())
    d["segments"] = [Segment(**s) for s in d["segments"]]
    return BriefDoc(**d)


# ---------------------------------------------------------------- 2. find
def run_find(request: dict, doc: BriefDoc, keep: set | None = None, path: Path | None = None
             ) -> tuple[list[CitationItem], dict[str, list[Finding]]]:
    """keep and path are for tools.golden: keep only the true citations, and write to another file."""
    from brief_auditor.checks import run_checks
    from brief_auditor.citations import find_items
    from brief_auditor.pipeline import reconcile_with_gateway
    db = get_db()
    items = find_items(doc, db)
    if keep is not None:
        items = [it for it in items if any(u.key in keep for u in it.uses)]
    reconcile_with_gateway(items, db, {})  # no-op unless a Gateway URL is set
    findings = {it.key: run_checks(it, db, request["as_of"]) for it in items}
    out = {"items": [{"key": it.key, "record_id": it.record and it.record["case_id"],
                      "uses": [dataclasses.asdict(u) for u in it.uses]} for it in items],
           "findings": {k: [dataclasses.asdict(f) for f in fs] for k, fs in findings.items()}}
    (path or stage_file(request, "find")).write_text(json.dumps(out, indent=1))
    return items, findings


def get_found(request: dict, redo: bool = False):
    f = stage_file(request, "find", src=True)
    if GOLDEN and not f.is_file():
        raise SystemExit(f"no golden data at {f}: run `python -m tools.golden` first")
    if not GOLDEN and (redo or not f.is_file()):
        return run_find(request, get_doc(request, redo))
    d, db = json.loads(f.read_text()), get_db()
    items = [CitationItem(i["key"], [CitationUse(**u) for u in i["uses"]], db.by_id.get(i["record_id"]))
             for i in d["items"]]
    findings = {k: [Finding(**{**x, "span": tuple(x["span"]) if x["span"] else None}) for x in fs]
                for k, fs in d["findings"].items()}
    return items, findings


# ---------------------------------------------------------------- 3. judge
def run_judge(request: dict, items, findings, doc: BriefDoc) -> dict:
    from brief_auditor.assemble import build_response
    from brief_auditor.judge import judge_items
    db, stats = get_db(), {}
    judgements = judge_items(items, findings, db, request["as_of"], time.monotonic() + config.DEADLINE_SECONDS, stats)
    assembly = {}
    resp = build_response(items, findings, judgements, db, request["as_of"], doc, diagnostics=assembly)
    out = {"judgements": {k: j and dataclasses.asdict(j) for k, j in judgements.items()},
           "assembly": assembly, "response": resp, "stats": stats}
    stage_file(request, "judge").write_text(json.dumps(out, indent=1))
    return out


# ---------------------------------------------------------------- command line
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("section", choices=["read", "find", "judge"])
    ap.add_argument("src", help="line number of requests.jsonl, or a request .json file")
    ap.add_argument("--redo", action="store_true", help="rebuild the earlier sections too")
    ap.add_argument("--golden", action="store_true",
                    help="find and judge start from the true data in fixtures/golden (see tools/golden.py)")
    a = ap.parse_args()
    global GOLDEN
    GOLDEN = a.golden
    req = load_request(a.src)
    exp = expected(req)
    print(f"{a.section}: {req['brief_url'].rsplit('/', 1)[-1]}  as_of {req['as_of']}  "
          f"provider={config.LLM_PROVIDER} judge={config.JUDGE_MODE} ocr={config.OCR_MODE}")

    if a.section == "read":
        doc = run_read(req)
        print(f"chars {len(doc.text)}  pages {len(doc.page_starts)}  ocr_pages {doc.ocr_pages}  "
              f"removed {len(doc.removed)}  warnings {doc.warnings}\n{doc.text[:500]!r}")
        if golden_expect(req):
            print(read_report(doc, golden_expect(req)))
    elif a.section == "find":
        items, findings = run_find(req, get_doc(req, a.redo))
        for it in items:
            print(f"{it.key:24} {'db' if it.record else 'NOT IN DB':9} uses={len(it.uses)}  "
                  f"{[f.code for f in findings[it.key]]}")
        if exp is not None:
            got, want = {i.key for i in items}, {i["key"] for i in exp}
            print(f"expected {len(want)} items: missing {sorted(want - got)}  extra {sorted(got - want)}")
        if GOLDEN:  # compare the quote section 2 attached to each citation with the true one (golden find.json)
            true = {i["key"]: sorted(str(u["quote"]) for u in i["uses"])
                    for i in json.loads(stage_file(req, "find", src=True).read_text())["items"]}
            off = [it.key for it in items if it.key in true and sorted(str(u.quote) for u in it.uses) != true[it.key]]
            print(f"quotes differ from golden: {len(off)} of {len(items)} items {off}")
    else:
        doc = get_doc(req, a.redo)
        items, findings = get_found(req, a.redo)
        out = run_judge(req, items, findings, doc)
        want = {i["key"]: (i["verdict"], i["error_type"]) for i in exp or []}
        for i in out["response"]["items"]:
            mark = "  " if not want else ("OK" if want.get(i["key"]) == (i["verdict"], i["error_type"]) else "!!")
            print(f"{mark} {i['key']:24} {i['verdict']:14} {str(i['error_type']):16} conf={i.get('confidence')}"
                  + (f"  expected {want.get(i['key'])}" if mark == "!!" else ""))
        print(f"stats {out['stats']}")
    print(f"saved {stage_file(req, a.section)}")


if __name__ == "__main__":
    main()
