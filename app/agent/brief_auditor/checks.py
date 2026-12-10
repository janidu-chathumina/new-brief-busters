"""STUB - replaced in its build step"""
from __future__ import annotations

from .datatypes import Finding


def run_checks(item, db, as_of) -> list[Finding]:
    return []


def codes(findings: list[Finding]) -> set[str]:
    return {f.code for f in findings}


def code_verdict(findings: list[Finding]):
    present = codes(findings)
    if "NOT_FOUND" in present:
        return ("FLAGGED", "FABRICATED_CASE", 0.9)
    if "UNAVAILABLE" in present:
        return ("CANNOT_VERIFY", None, 0.9)
    return ("CANNOT_VERIFY", None, 0.5)
