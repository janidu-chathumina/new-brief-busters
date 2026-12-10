"""Verdict rules, evidence and response shape (PLAN.md sections 6-8).

Simple first version: build_response here only tells FABRICATED_CASE apart
from "found but unchecked". The full verdict rules (section 7) and evidence
cutting (section 8) come later.
"""
from __future__ import annotations

from . import config

_ITEM_FIELDS = {"key", "verdict", "error_type", "evidence", "confidence"}
_TOP_FIELDS = {"items", "summary", "abstain", "abstain_reason"}
_VERDICTS = {"VERIFIED", "FLAGGED", "CANNOT_VERIFY"}


def abstain(reason: str) -> dict:
    return {"items": [], "abstain": True, "abstain_reason": str(reason)[:200]}


def validate_response(obj) -> list[str]:
    if not isinstance(obj, dict):
        return ["response is not a JSON object"]

    problems: list[str] = []

    extra_top = set(obj.keys()) - _TOP_FIELDS
    if extra_top:
        problems.append(f"extra top-level fields: {sorted(extra_top)}")

    items = obj.get("items")
    if not isinstance(items, list):
        problems.append("items is not a list")
        items = []

    if obj.get("abstain") is True and items:
        problems.append("abstain is true but items is not empty")

    summary = obj.get("summary")
    if summary is not None and not isinstance(summary, str):
        problems.append("summary is not a string")

    seen_keys: set[str] = set()
    for i, item in enumerate(items):
        if not isinstance(item, dict):
            problems.append(f"item {i} is not an object")
            continue

        extra = set(item.keys()) - _ITEM_FIELDS
        if extra:
            problems.append(f"item {i} has extra fields: {sorted(extra)}")

        if "key" not in item or "verdict" not in item or "error_type" not in item:
            problems.append(f"item {i} is missing key, verdict or error_type")

        key = item.get("key")
        if not isinstance(key, str) or not key:
            problems.append(f"item {i} key is not a non-empty string")
        elif key in seen_keys:
            problems.append(f"item {i} repeats key {key!r}")
        else:
            seen_keys.add(key)

        verdict = item.get("verdict")
        if verdict not in _VERDICTS:
            problems.append(f"item {i} verdict is not VERIFIED, FLAGGED or CANNOT_VERIFY")

        error_type = item.get("error_type")
        if verdict == "FLAGGED":
            if error_type not in config.ERROR_TYPES:
                problems.append(f"item {i} error_type must be one of config.ERROR_TYPES when FLAGGED")
        elif error_type is not None:
            problems.append(f"item {i} error_type is null unless FLAGGED")

        if "evidence" in item:
            evidence = item["evidence"]
            if not isinstance(evidence, str) or len(evidence.strip()) < config.EVIDENCE_MIN_CHARS:
                problems.append(f"item {i} evidence is shorter than EVIDENCE_MIN_CHARS after strip")

        if "confidence" in item:
            confidence = item["confidence"]
            if isinstance(confidence, bool) or not isinstance(confidence, (int, float)) or not (0 <= confidence <= 1):
                problems.append(f"item {i} confidence is not a number from 0 to 1")

    return problems


def all_cannot_verify(resp: dict) -> dict:
    items = resp.get("items") or []
    out = []
    for item in items:
        key = item.get("key")
        if item.get("error_type") == "FABRICATED_CASE":
            out.append({"key": key, "verdict": "FLAGGED", "error_type": "FABRICATED_CASE", "confidence": 0.9})
        else:
            out.append({"key": key, "verdict": "CANNOT_VERIFY", "error_type": None, "confidence": 0.5})
    return {"items": out, "summary": f"Checked {len(out)} citations."}


def build_response(items, findings, judgements, db, as_of, doc) -> dict:
    out_items = []
    verified = 0
    flagged = 0
    cannot_verify = 0
    for item in items:
        if item.record is None:
            out_items.append({
                "key": item.key,
                "verdict": "FLAGGED",
                "error_type": "FABRICATED_CASE",
                "confidence": 0.9,
            })
            flagged += 1
        else:
            out_items.append({
                "key": item.key,
                "verdict": "CANNOT_VERIFY",
                "error_type": None,
                "confidence": 0.5,
            })
            cannot_verify += 1
    n = len(out_items)
    summary = f"Checked {n} citations: {verified} verified, {flagged} flagged, {cannot_verify} cannot verify."
    return {"items": out_items, "summary": summary}
