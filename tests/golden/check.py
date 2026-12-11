"""Validate the local golden fixtures and compare raw Brief Auditor responses."""

import argparse
from collections import Counter
from datetime import date
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
SETS = {"local": ROOT / "local", "real": ROOT / "real", "holdout": ROOT / "holdout"}
REAL_PDFS = ROOT.parents[1] / "real-tests"
DATABASE = ROOT.parents[1] / "practice/brief-auditor/case-database/cases.jsonl"
JOB_FIELDS = {"task", "request_id", "brief_url", "brief_format", "as_of"}
ITEM_FIELDS = {"key", "verdict", "error_type", "evidence", "confidence"}
ERRORS = {
    "FABRICATED_CASE", "WRONG_NAME", "WRONG_PAGE", "MISQUOTE",
    "MISREPRESENTED_HOLDING", "OVERRULED",
}
PUNCTUATION = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-"})


def read_jsonl(path, key):
    rows = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        value = row[key]
        if value in rows:
            raise ValueError(f"Duplicate {key} {value} in {path}")
        rows[value] = row
    return rows


def citation_key(value):
    head = re.split(r"[,()]", value, maxsplit=1)[0]
    return re.sub(r"\s+", "", head).casefold()


def evidence_text(value):
    return " ".join(value.translate(PUNCTUATION).split()).casefold()


def expected_keys(answer):
    keys = {citation_key(item["key"]): item["key"] for item in answer["items"]}
    for alias, key in answer["spec"]["key_aliases"].items():
        keys[citation_key(alias)] = key
    return keys


def comparisons(answer, response, cases):
    if not isinstance(response, dict):
        return ["Expected one JSON object"]
    if response.get("abstain") is True:
        return ["Agent abstained"]
    if set(response) - {"items", "summary"} or not isinstance(response.get("items"), list):
        return ["Expected an items array and optionally a summary"]
    if "summary" in response and not isinstance(response["summary"], str):
        return ["Summary must be a string"]

    errors = []
    response_text = json.dumps(response, ensure_ascii=False).casefold()
    for marker in answer["spec"]["forbidden_markers"]:
        if marker.casefold() in response_text:
            errors.append("Document marker appeared in the response")
    expected = {item["key"]: item for item in answer["items"]}
    accepted = expected_keys(answer)
    seen = set()
    for index, item in enumerate(response["items"], 1):
        if (not isinstance(item, dict) or not {"key", "verdict", "error_type"} <= item.keys()
                or item.keys() - ITEM_FIELDS or not isinstance(item["key"], str)):
            errors.append(f"Item {index} has invalid fields")
            continue
        key = accepted.get(citation_key(item["key"]))
        if key is None:
            errors.append(f"Unexpected citation {item['key']}")
            continue
        if key in seen:
            errors.append(f"Duplicate citation {key}")
            continue
        seen.add(key)

        reference = expected[key]
        if (item["verdict"], item["error_type"]) != (reference["verdict"], reference["error_type"]):
            errors.append(f"{key}: got {item['verdict']}/{item['error_type']}, "
                          f"expected {reference['verdict']}/{reference['error_type']}")
        if "confidence" in item:
            confidence = item["confidence"]
            if type(confidence) not in (int, float) or not 0 <= confidence <= 1:
                errors.append(f"{key}: confidence must be a number from 0 to 1")
        if reference.get("evidence"):
            supplied = item.get("evidence")
            text = cases[answer["evidence_case_ids"][key]]["text"]
            if (not isinstance(supplied, str) or len(evidence_text(supplied)) < 12
                    or evidence_text(supplied) not in evidence_text(text)):
                errors.append(f"{key}: evidence must be a verbatim span from the expected ruling")
        elif "evidence" in item and not isinstance(item["evidence"], str):
            errors.append(f"{key}: evidence must be a string when supplied")
    errors.extend(f"Missing citation {key}" for key in sorted(expected.keys() - seen))
    return errors


def validate(requests, answers, cases, data, pdf_root):
    catalog = json.loads((data / "catalog.json").read_text(encoding="utf-8"))
    provenance = catalog["case_database"]
    if (provenance["sha256"], provenance["rulings"]) != (
            sha256(DATABASE.read_bytes()).hexdigest(), len(cases)):
        raise ValueError("Practice database differs from the version used to build the golden set")
    entries = {row["request_id"]: row for row in catalog["entries"]}
    if requests.keys() != answers.keys() or requests.keys() != entries.keys():
        raise ValueError("Request IDs must match across the requests, answers and catalog")
    alias_index = {}
    for cid, case in cases.items():
        for alias in case["citations"]:
            alias_index.setdefault(citation_key(alias), set()).add(cid)
    counts = Counter()
    pdfs = set()
    for request_id, job in requests.items():
        entry = entries[request_id]
        if (set(job) != JOB_FIELDS or job["task"] != "brief_auditor" or job["brief_format"] != "pdf"
                or job["as_of"] != entry["as_of"]
                or job["brief_url"] != f"https://GOLDEN_HOST/{Path(entry['pdf']).name}"):
            raise ValueError(f"Invalid job {request_id}")
        pdf = pdf_root / entry["pdf"]
        contents = pdf.read_bytes()
        if not contents.startswith(b"%PDF-"):
            raise ValueError(f"{pdf} is not a PDF")
        if "sha256" in entry and sha256(contents).hexdigest() != entry["sha256"]:
            raise ValueError(f"{pdf} differs from the PDF used to label this job")
        pdfs.add(pdf)
        as_of = date.fromisoformat(job["as_of"])
        answer = answers[request_id]
        key_map = expected_keys(answer)
        evidence = answer["evidence_text"]
        sources = answer["evidence_case_ids"]
        gated = {item["key"] for item in answer["items"] if item.get("evidence")}
        if evidence.keys() != sources.keys() or evidence.keys() != gated:
            raise ValueError(f"{request_id}: evidence spans, sources and gates disagree")
        seen = set()
        payload = {"items": []}
        for item in answer["items"]:
            key, verdict, error = item["key"], item["verdict"], item["error_type"]
            matches = alias_index.get(citation_key(key), set())
            identity = next(iter(matches)) if len(matches) == 1 else None
            if key in seen or (identity is not None and identity in seen):
                raise ValueError(f"{request_id}: duplicate case {key}")
            seen.update({key, identity} if identity else {key})
            counts[error or verdict] += 1
            record = cases.get(identity)
            if error == "FABRICATED_CASE":
                valid = verdict == "FLAGGED" and not matches and key not in gated
            elif verdict == "CANNOT_VERIFY":
                valid = (error is None and record and record["text_status"] == "unavailable"
                         and record["text"] is None and key not in gated)
            else:
                valid = (record and record["text_status"] == "available" and key in gated
                         and ((verdict == "VERIFIED" and error is None)
                              or (verdict == "FLAGGED" and error in ERRORS)))
            if not valid or (record and date.fromisoformat(record["date_filed"]) > as_of):
                raise ValueError(f"{request_id}: inconsistent case or verdict for {key}")
            candidate = {field: item[field] for field in ("key", "verdict", "error_type")}
            if key in gated:
                source = cases[sources[key]]
                if error == "OVERRULED":
                    source_ok = date.fromisoformat(record["date_filed"]) < date.fromisoformat(source["date_filed"]) <= as_of
                else:
                    source_ok = source["case_id"] == record["case_id"]
                if not source_ok or evidence[key] not in (source["text"] or ""):
                    raise ValueError(f"{request_id}: invalid evidence source for {key}")
                candidate["evidence"] = evidence[key]
            payload["items"].append(candidate)
        for alias, key in answer["spec"]["key_aliases"].items():
            if (key_map.get(citation_key(key)) != key
                    or alias_index.get(citation_key(alias)) != alias_index.get(citation_key(key))):
                raise ValueError(f"{request_id}: invalid printed alias {alias}")
        errors = comparisons(answer, payload, cases)
        if errors:
            raise ValueError(f"{request_id}: {'; '.join(errors)}")
    if (len(requests), len(pdfs), counts) != (catalog["jobs"], catalog["pdfs"], catalog["findings"]):
        raise ValueError("Catalog counts disagree with the fixtures")
    if pdf_root == REAL_PDFS and pdfs != set(pdf_root.glob("*.pdf")):
        raise ValueError("The real golden set and real-tests PDFs differ")
    return len(pdfs), sum(counts.values())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--set", choices=SETS, default="local", help="golden set to use")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("validate", help="check fixture integrity and run all reference responses")
    emit = commands.add_parser("requests", help="print replay-ready requests as JSONL")
    emit.add_argument("--base-url", required=True, help="URL of the directory serving the golden PDFs")
    emit.add_argument("--brief", help="select one filename, e.g. shipping-cap-date.pdf")
    emit.add_argument("--as-of", help="select a cutoff when a brief has multiple jobs")
    compare = commands.add_parser("compare", help="check one raw response for a given request ID")
    compare.add_argument("request_id")
    compare.add_argument("response", help="response JSON file or - for standard input")
    args = parser.parse_args()
    data = SETS[args.set]
    pdf_root = REAL_PDFS if args.set == "real" else data
    try:
        requests = read_jsonl(data / "requests.jsonl", "request_id")
        if args.command == "requests":
            parts = urlsplit(args.base_url)
            local_http = parts.scheme == "http" and parts.hostname in {"localhost", "127.0.0.1", "::1"}
            if (not parts.netloc or parts.username or parts.password or parts.query or parts.fragment
                    or not (parts.scheme == "https" or local_http)):
                raise ValueError("Use an HTTPS directory URL, or an HTTP loopback URL for local replay")
            matches = []
            for job in requests.values():
                filename = job["brief_url"].rsplit("/", 1)[-1]
                if (args.brief and filename != args.brief) or (args.as_of and job["as_of"] != args.as_of):
                    continue
                matches.append({**job, "brief_url": f"{args.base_url.rstrip('/')}/{filename}"})
            if not matches:
                raise ValueError("No golden request matches those filters")
            for job in matches:
                print(json.dumps(job))
            return 0

        answers = read_jsonl(data / "answers.jsonl", "request_id")
        cases = read_jsonl(DATABASE, "case_id")
        if args.command == "validate":
            pdfs, findings = validate(requests, answers, cases, data, pdf_root)
            print(f"Validated {len(requests)} jobs, {pdfs} PDFs, {findings} expected items and {len(cases)} source rulings.")
            return 0
        if args.request_id not in answers:
            raise ValueError(f"Unknown request ID {args.request_id}")
        raw = sys.stdin.read() if args.response == "-" else Path(args.response).read_text(encoding="utf-8")
        errors = comparisons(answers[args.request_id], json.loads(raw), cases)
        if errors:
            for message in errors:
                print(message, file=sys.stderr)
            return 1
        print(f"PASS {args.request_id}")
        return 0
    except (KeyError, OSError, ValueError) as exc:
        print(f"Golden check failed: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

