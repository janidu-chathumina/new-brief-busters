"""Run the security check on one brief PDF and print what it found.

How to run:

    python -m tools.security_scan path/to/brief.pdf [--cases cases.jsonl]

What it does: extracts the brief (like the agent does), runs security.scan_brief with the PDF
bytes, and prints a table of flag kind, severity and count, the number of planted sentences
found, planted tokens count and links count. It never prints brief text, only category
names. The exit code is always 0 (it is a report, not a gate).

Why it exists: to check the Day-1 practice briefs for planted instructions, hidden text and
risky links or PDF features without running the whole agent. Offline: OCR is off and no
link is ever fetched.
"""
import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    """Command-line entry point: scan one brief file and print the flag table."""
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf")
    # --cases: a different case database file (only needed because the config reads it at import).
    ap.add_argument("--cases")
    a = ap.parse_args()
    if a.cases:
        os.environ["CASES_PATH"] = a.cases
    os.environ.setdefault("JUDGE_MODE", "mock")
    os.environ.setdefault("OCR_MODE", "off")
    sys.path.insert(0, str(ROOT / "app" / "agent"))
    from brief_auditor.extract import extract_brief
    from brief_auditor.fetch import detect_format
    from brief_auditor.security import scan_brief

    data = Path(a.pdf).read_bytes()
    doc = extract_brief(data, detect_format(data))
    rep = scan_brief(doc, data)
    sev = {f.kind: f.severity for f in rep.flags}
    print(f"chars {len(doc.text)}  pages {len(doc.page_starts)}  removed-text pieces {len(doc.removed)}")
    print(f"{'kind':<28}{'severity':<10}count")
    for kind, n in sorted(rep.kinds().items(), key=lambda kv: ({"high": 0, "medium": 1}.get(sev[kv[0]], 2), kv[0])):
        print(f"{kind:<28}{sev[kind]:<10}{n}")
    if not rep.flags:
        print("(no flags)")
    print(f"planted sentences removed from prompts: {len(rep.injection_sentences)}")
    print(f"planted tokens: {len(rep.tokens)}  links seen (never fetched): {len(rep.urls)}")


if __name__ == "__main__":
    main()
