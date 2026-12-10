"""Check ONE citation with code only: the tool behind "check_citation" (chat mode).

What it does: takes one citation as a user types it ("412 Dun. Rep. 3d 218"), and
optionally the quote, the case name and the pin page the user wants checked, plus the
"as of" date. It looks the case up, runs the same code checks as the batch audit
(checks.run_checks), applies the code-only verdict rules (checks.code_verdict) and cuts
the evidence from the ruling text with the same function as the batch audit
(assemble.pick_evidence). No AI call.

Why it exists: in chat mode (judged exam) a user may ask about one citation instead of a
whole brief. The Gateway Lambda serves this as a tool, so these checks count as Gateway
tool calls (Architecture score), and the chat agent uses the same function locally when
no Gateway is set up. One function, so both always give the same answer.
"""
from __future__ import annotations

from datetime import date

from .assemble import pick_evidence
from .casedb import CaseDB, parse_cite
from .checks import code_verdict, run_checks
from .datatypes import CitationItem, CitationUse


def check_citation(db: CaseDB, citation: str, as_of: str | None = None, quote: str | None = None,
                   case_name: str | None = None, pin_page: int | None = None) -> dict:
    """Check one citation and return a small JSON-ready dict.

    Takes: the database, the citation (volume reporter first page), the as_of date
    (YYYY-MM-DD; today if missing), and optionally the quoted words, the case name and
    the pin page to check.
    Returns: {"citation", "found", "verdict", "error_type", "confidence", "evidence",
    "checks": [{"code", "detail"}], "case": {...} when found} or {"citation", "error"}
    when the text is not a case citation.

    Rules (same as the batch audit): no record -> FLAGGED FABRICATED_CASE; no text ->
    CANNOT_VERIFY; VERIFIED only with proof (exact quote on the pin page and a matching
    name); a VERIFIED or FLAGGED answer without code-cut evidence becomes CANNOT_VERIFY.
    """
    cite = " ".join(str(citation or "").split())
    parsed = parse_cite(cite)
    if not parsed:
        return {"citation": cite, "error": "not a case citation (expected: volume reporter first-page)"}
    vol, rep, page = parsed
    as_of = as_of or date.today().isoformat()
    rec = db.lookup(vol, rep, page)
    # A pin page of 0 or less means "no pin" (tools often send 0 for an empty number).
    pins = [int(pin_page)] if pin_page and int(pin_page) > 0 else []
    use = CitationUse(key=cite, volume=vol, reporter=rep, first_page=page, pins=pins, start=0,
                      end=len(cite), brief_case_name=(case_name or None), quote=(quote or None),
                      context="")
    item = CitationItem(key=cite, uses=[use], record=rec)
    findings = run_checks(item, db, as_of)
    verdict, et, conf = code_verdict(findings)
    evidence = pick_evidence(verdict, et, item, findings, None, db)
    if verdict in ("VERIFIED", "FLAGGED") and et != "FABRICATED_CASE" and not evidence:
        # Same safety rule as the batch audit: no proof from the ruling, no confident verdict.
        verdict, et, conf = "CANNOT_VERIFY", None, 0.5
    out = {"citation": cite, "found": rec is not None, "as_of": as_of, "verdict": verdict,
           "error_type": et, "confidence": conf, "evidence": evidence,
           # Details are short code texts (what matched, which page); never the brief.
           "checks": [{"code": f.code, "detail": f.detail[:300]} for f in findings]}
    if rec is not None:
        out["case"] = {"case_id": rec.get("case_id"), "case_name": rec.get("case_name"),
                       "court": rec.get("court"), "date_filed": rec.get("date_filed"),
                       "citations": rec.get("citations"), "text_status": rec.get("text_status")}
    return out
