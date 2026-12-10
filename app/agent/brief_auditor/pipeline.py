"""Brief Auditor pipeline (PLAN.md section 2): fetch -> extract -> find ->
lookup/gateway -> checks -> judge -> assemble.

audit() / audit_with_stats() never raise: any failure becomes an abstain
response. Step functions are imported by name so tests can monkeypatch
pipeline.<name> directly.
"""
from __future__ import annotations

import json
import logging
import re
import time
from urllib.parse import urlparse

from . import config
from .casedb import get_db
from .fetch import fetch_brief
from .extract import extract_brief
from .citations import find_items
from .checks import run_checks
from .judge import judge_items
from .gateway import lookup_citations
from .assemble import abstain, all_cannot_verify, build_response, validate_response
from .datatypes import Finding

logger = logging.getLogger(__name__)

_AS_OF_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_LINK_LOCAL_V4_PREFIX = "169.254."
_METADATA_HOSTS = {"metadata.google.internal"}
_METADATA_V6_HOST = "fd00:ec2::254"


def _bad_host(host: str) -> bool:
    host = (host or "").lower()
    return (
        host.startswith(_LINK_LOCAL_V4_PREFIX)
        or host in _METADATA_HOSTS
        or host == _METADATA_V6_HOST
    )


def _check_url(url: str) -> str | None:
    if url.startswith("file://"):
        if not config.ALLOW_FILE_URLS:
            return "file:// brief_url is not allowed"
    elif not (url.startswith("https://") or url.startswith("http://")):
        return "brief_url must be http(s)"

    parsed = urlparse(url)
    if parsed.username or parsed.password:
        return "brief_url must not contain credentials"
    if _bad_host(parsed.hostname or ""):
        return "brief_url points at a metadata/link-local host"
    return None


def _check_request(request) -> str | None:
    if not isinstance(request, dict):
        return "request is not a JSON object"

    task = request.get("task")
    if task is not None and task != "brief_auditor":
        return f"unsupported task: {task!r}"

    brief_url = request.get("brief_url")
    if not isinstance(brief_url, str):
        return "brief_url is missing or not a string"
    reason = _check_url(brief_url)
    if reason:
        return reason

    as_of = request.get("as_of")
    if not isinstance(as_of, str) or not _AS_OF_RE.match(as_of):
        return "as_of is missing or not a YYYY-MM-DD date"

    return None


def _timed(stats: dict, name: str, fn):
    t0 = time.monotonic()
    result = fn()
    stats["stages"][name] = round(time.monotonic() - t0, 3)
    return result


def reconcile_with_gateway(items, db, stats):
    """Ask the Gateway about every cited key once, in brief order.

    TODO(M9): reconcile a Gateway hit with items our local lookup missed.
    For now we only record whether the Gateway answered at all.
    """
    seen = set()
    keys = []
    for item in items:
        for use in item.uses:
            if use.key not in seen:
                seen.add(use.key)
                keys.append(use.key)
    answer = lookup_citations(keys, stats)
    if answer is None:
        return items
    return items


def _log_audit_done(stats: dict) -> None:
    logger.info(json.dumps({
        "event": "audit_done",
        "total": stats.get("total"),
        "items": stats.get("items"),
        "stages": stats.get("stages"),
        "llm_calls": stats.get("llm_calls", 0),
        "gateway": stats.get("gateway"),
    }))


def audit_with_stats(request) -> tuple[dict, dict]:
    stats: dict = {"stages": {}}
    t_start = time.monotonic()
    try:
        reason = _check_request(request)
        if reason:
            resp = abstain(reason)
            stats["total"] = round(time.monotonic() - t_start, 3)
            stats["items"] = len(resp.get("items", []))
            _log_audit_done(stats)
            return resp, stats

        deadline = t_start + config.DEADLINE_SECONDS
        url = request["brief_url"]
        as_of = request["as_of"]
        hint = request.get("brief_format")

        db = _timed(stats, "db", get_db)
        data, fmt = _timed(stats, "fetch", lambda: fetch_brief(url, hint=hint))
        doc = _timed(stats, "extract", lambda: extract_brief(data, fmt))
        stats["ocr_pages"] = doc.ocr_pages
        stats["warnings"] = doc.warnings

        items = _timed(stats, "find", lambda: find_items(doc, db))
        items = _timed(stats, "gateway", lambda: reconcile_with_gateway(items, db, stats))

        findings: dict = {}
        t0 = time.monotonic()
        for item in items:
            try:
                findings[item.key] = run_checks(item, db, as_of)
            except Exception as exc:
                logger.warning("checks failed for %s: %s", item.key, type(exc).__name__)
                findings[item.key] = [Finding("CHECK_ERROR", type(exc).__name__)]
        stats["stages"]["checks"] = round(time.monotonic() - t0, 3)

        judgements = _timed(
            stats, "judge", lambda: judge_items(items, findings, db, as_of, deadline, stats)
        )

        resp = _timed(
            stats, "assemble", lambda: build_response(items, findings, judgements, db, as_of, doc)
        )

        problems = validate_response(resp)
        if problems:
            for problem in problems[:3]:
                logger.warning("validate_response problem: %s", problem)
            resp = all_cannot_verify(resp)
            problems = validate_response(resp)
            if problems:
                resp = abstain("could not build a valid response")

        stats["total"] = round(time.monotonic() - t_start, 3)
        stats["items"] = len(resp.get("items", []))
        stats.setdefault("llm_calls", 0)
        stats.setdefault("gateway", "off")
        _log_audit_done(stats)
        return resp, stats

    except Exception as exc:
        logger.exception("audit failed")
        stats["error"] = f"{type(exc).__name__}: {exc}"[:300]
        resp = abstain(f"internal error: {type(exc).__name__}")
        stats["total"] = round(time.monotonic() - t_start, 3)
        stats["items"] = 0
        return resp, stats


def audit(request) -> dict:
    resp, _stats = audit_with_stats(request)
    return resp
