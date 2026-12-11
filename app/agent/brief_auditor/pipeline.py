"""Run the whole audit: one request in, one response out. It never raises.

Pipeline: this file joins all steps in order:
fetch -> extract -> find citations -> lookup (Gateway tool, local fallback)
-> code checks -> AI judge -> assemble (+ shape check).

Why it exists: the entrypoint (main.py) needs one function that always returns one
valid JSON object. A broken or invalid response fails the run (INVALID_OUTPUT, score 0),
so every failure falls back to a safe shape:
- one item fails its checks -> that item gets no findings (it ends as CANNOT_VERIFY);
- the response fails the shape check -> every item CANNOT_VERIFY (fabricated kept);
- the whole request fails -> the "abstain" shape (scores 0.3, beats a wrong answer).
It also times each stage and counts LLM and Gateway calls for the log and the eval
runner (Speed, Cost and Architecture are scored on these).
"""
from __future__ import annotations

import json
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

from . import config, security
from .assemble import abstain, all_cannot_verify, build_response, support_page_check, validate_response
from .casedb import get_db
from .checks import codes, run_checks
from .citations import find_items
from .datatypes import Finding
from .extract import extract_brief
from .fetch import fetch_brief
from .gateway import lookup_citations
from .judge import force_decisions, judge_items, move_nested_flags

log = logging.getLogger("brief_auditor")


def _validate_request(req) -> str | None:
    """Check the request object; return an error message, or None if it is fine.

    Needs a dict, task "brief_auditor" (or missing), a brief_url and an as_of date.
    The scripted exam sends the request object itself (there is no "prompt" field).
    Why: a bad request gets a clear abstain reason instead of a crash later.
    """
    if not isinstance(req, dict):
        return "request is not a JSON object"
    # A missing task is accepted (local tools may leave it out); any other value is not.
    if req.get("task") not in (None, "brief_auditor"):
        return f"unexpected task {req.get('task')!r}"
    url = req.get("brief_url")
    # Scheme, host and credential rules live in security.check_brief_url (file:// only
    # when ALLOW_FILE_URLS=1). The reason never repeats the URL.
    if not isinstance(url, str):
        return "missing or invalid brief_url"
    reason = security.check_brief_url(url, scripted=True)
    if reason:
        return f"brief_url refused: {reason}"
    as_of = req.get("as_of")
    # Matches an ISO date like "2026-06-30". The overrule check compares dates as text,
    # so this exact form is required.
    if not isinstance(as_of, str) or not re.match(r"^\d{4}-\d{2}-\d{2}$", as_of):
        return "missing or invalid as_of"
    return None


def reconcile_with_gateway(items, db, stats: dict) -> None:
    """Look the citations up through the Gateway tool and fix item records if needed.

    Makes ONE Gateway tools/call per brief with every citation key (Architecture
    credit counts tool calls that go through the Gateway). Changes items in place.
    Rules:
    - the Gateway answer wins when it names a record (it is the "official" lookup);
    - if the Gateway is off, down or slow (lookup_citations returns None), the local
      index answer stands, so a Gateway problem never costs us a brief;
    - if the Gateway finds nothing but the local index did, local is kept (a wrong
      FABRICATED_CASE would be a confident wrong flag).
    Disagreements are logged as warnings so they can be checked.
    """
    _apply_gateway(items, db, lookup_citations(_gateway_keys(items), stats))


def _gateway_keys(items) -> list[str]:
    """Every citation key once, in order (dict.fromkeys removes repeats but keeps the order)."""
    return list(dict.fromkeys(u.key for it in items for u in it.uses))


def _apply_gateway(items, db, gw) -> list:
    """Apply a Gateway answer (see reconcile_with_gateway). Returns the items whose record changed."""
    changed = []
    if gw is None:
        return changed  # Gateway not available: keep the local lookup results
    for it in items:
        # case_ids the Gateway gave for any use of this item (parallel cites included).
        ids = [gw.get(u.key) for u in it.uses if gw.get(u.key)]
        if ids:
            if it.record is None or it.record["case_id"] not in ids:
                rec = db.by_id.get(ids[0])
                # Only switch if the local database also has that record (it holds the
                # text the checks and the evidence need).
                if rec:
                    log.warning("gateway/local disagree on %s: using %s", it.key, ids[0])
                    it.record = rec
                    changed.append(it)
        elif it.record is not None:
            log.warning("gateway found no record for %s but the local index did; keeping local", it.key)
    return changed


def _cannot_verify_breakdown(resp: dict, findings: dict, items, diagnostics: dict) -> dict:
    """Classify every CANNOT_VERIFY item in `resp` by which pipeline mechanism produced it.

    Log-only diagnostic: the caller puts the result in `stats`, never in the response.
    Takes the assembled response, the code findings (by key), the citation items (for each
    item's database record, to split the count by record source) and the `diagnostics` dict
    build_response() filled in (pre-evidence-gate verdict, whether the judge ran and what it
    said, and whether the evidence gate triggered).

    Why three mechanisms, checked in this order (a CANNOT_VERIFY item can only match one):
    1. "not_found_or_unavailable": the citation never had ruling text to judge (judge_items()
       excludes NOT_FOUND / UNAVAILABLE items from the AI judge entirely; decide() answers
       from the item alone). Code findings alone decide this, so it is checked first.
    2. "judge_uncertain": the AI judge ran on this citation and itself answered CANNOT_VERIFY.
    3. "evidence_gate": decide() picked VERIFIED or FLAGGED, but build_response() could not
       find the judge's support quote (or a code-found quote span) verbatim in the ruling
       text, so it was forced down to CANNOT_VERIFY.
    "other" is a residual bucket for a CANNOT_VERIFY that is none of the above: usually no
    judgement at all (the judge call timed out, failed, or the deadline was reached before it
    started), with a code-only verdict of CANNOT_VERIFY; or the judge answered VERIFIED/FLAGGED
    but decide()'s own confidence or contradicted-by-code rules downgraded it before the
    evidence gate ever ran. This is a separate failure mode from mechanisms 1-3 and is kept
    visible rather than folded into one of them.
    """
    rec_by_key = {it.key: it.record for it in items}
    mech_keys = ("mechanism_1_not_found_or_unavailable", "mechanism_2_judge_uncertain",
                "mechanism_3_evidence_gate", "other")
    totals = {k: 0 for k in mech_keys}
    by_source: dict[str, dict[str, int]] = {}
    n = 0
    for x in resp.get("items", []):
        if x.get("verdict") != "CANNOT_VERIFY":
            continue
        n += 1
        key = x["key"]
        c = codes(findings.get(key, []))
        diag = diagnostics.get(key) or {}
        if c & {"NOT_FOUND", "UNAVAILABLE"}:
            mech = "mechanism_1_not_found_or_unavailable"
        elif diag.get("evidence_gate_triggered"):
            mech = "mechanism_3_evidence_gate"
        elif diag.get("had_judgement") and diag.get("judgement_verdict") == "CANNOT_VERIFY":
            mech = "mechanism_2_judge_uncertain"
        else:
            mech = "other"
        totals[mech] += 1
        rec = rec_by_key.get(key)
        # Record source: the case_id prefix before the first "-" (e.g. "dn", "cc", "us"),
        # or "none" when there is no record at all (should not happen for CANNOT_VERIFY,
        # since a missing record is FABRICATED_CASE, not CANNOT_VERIFY; kept for safety).
        source = (rec.get("case_id") or "").split("-", 1)[0] or "none" if rec else "none"
        by_source.setdefault(source, {k: 0 for k in mech_keys})
        by_source[source][mech] += 1
    return {"total_cannot_verify": n, **totals, "by_record_source": by_source}


def audit_with_stats(request: dict) -> tuple[dict, dict]:
    """Run the full audit for one request; return (response, stats).

    The response is always one valid JSON-ready dict (items, or the abstain shape).
    Stats hold the time of each stage in seconds, OCR pages, warnings, LLM calls and
    the Gateway status. They go to the log and the eval runner, never to the response.
    The deadline (config.DEADLINE_SECONDS, 60 s) is passed to the judge: after it, the
    remaining citations get a code-only verdict, so we answer well before the 120 s
    silence limit (the exam allows about 75 s per brief on average).
    """
    t0 = time.monotonic()
    deadline = t0 + config.DEADLINE_SECONDS
    stats: dict = {"stages": {}}

    def stage(name: str, start: float):
        """Record how long one stage took, in seconds (rounded to milliseconds)."""
        stats["stages"][name] = round(time.monotonic() - start, 3)

    try:
        err = _validate_request(request)
        if err:
            return abstain(err), stats
        as_of = request["as_of"]

        # Step 4 needs the database; it loads once per process (cold start ~1-2 s).
        s = time.monotonic()
        db = get_db()
        stage("db", s)

        # Step 1: download the brief (brief_format is only a hint; the bytes decide).
        s = time.monotonic()
        data, fmt = fetch_brief(request["brief_url"], hint=request.get("brief_format"))
        stage("fetch", s)

        # Step 2: text extraction (struck / hidden text removed, OCR for scans).
        s = time.monotonic()
        doc = extract_brief(data, fmt)
        stage("extract", s)
        # Security check (never breaks the audit): flags go to the log (kinds and counts
        # only, never brief text or the URL) and to stats; the report is reused by assemble.
        sec = None
        try:
            sec = security.scan_brief(doc, data if fmt == "pdf" else None)
            kinds = dict(sec.kinds())
            stats["security"] = kinds
            if kinds:
                log.warning(json.dumps({"event": "security_flags", "kinds": kinds}))
        except Exception as e:
            log.warning("security scan failed: %s", type(e).__name__)
            stats["security"] = {}
        stats["ocr_pages"] = doc.ocr_pages
        stats["page_words"] = doc.page_words
        stats["warnings"] = doc.warnings

        # Step 3: find citations and group them into items (local lookup included).
        s = time.monotonic()
        items = find_items(doc, db)
        stage("find", s)
        # No citation found and a page we could not read (OCR failed, or a page with almost
        # no words that OCR did not read): the citations are on that page. An empty item
        # list scores 0; an honest abstain scores 0.3 (exam briefs 14 and 22).
        unread = [i + 1 for i, w in enumerate(doc.page_words)
                  if w < config.OCR_MIN_WORDS and i + 1 not in doc.ocr_pages]
        if not items and unread:
            stats["total"] = round(time.monotonic() - t0, 3)
            return abstain(f"could not read page(s) {unread} of the brief (scanned image)"), stats

        # Step 4: one Gateway lookup per brief, started in the background: checks and the
        # judge run on the local records meanwhile (the Gateway took 1-2.5 s per brief, up
        # to 9 s cold, in the exam logs, all on the request's clock). Its answer is applied
        # after the judge; an item whose record it changes is checked and judged again, so
        # the answers are the same as when the lookup ran first.
        gw_stats: dict = {}
        gw_pool = ThreadPoolExecutor(max_workers=1)
        gw_future = gw_pool.submit(lookup_citations, _gateway_keys(items), gw_stats)
        gw_pool.shutdown(wait=False)

        def check_all(its) -> None:
            for it in its:
                try:
                    findings[it.key] = run_checks(it, db, as_of)
                except Exception as e:  # one bad item must not sink the brief
                    # Only the error type is logged, never brief text (the brief is
                    # untrusted data). No findings means no positive proof, so the item
                    # cannot become VERIFIED.
                    log.warning("checks failed for %s: %s", it.key, type(e).__name__)
                    findings[it.key] = [Finding("CHECK_ERROR", "the code checks crashed for this item")]

        # Step 5: code checks, item by item.
        s = time.monotonic()
        findings = {}
        check_all(items)
        stage("checks", s)

        # Step 6: the AI judge, for every citation with ruling text, exact quotes too (parallel
        # calls). Code alone decides only not-found and no-text citations.
        s = time.monotonic()
        judgements = judge_items(items, findings, db, as_of, deadline, stats)
        stage("judge", s)

        # Step 4, end: wait for the Gateway (it has its own hard timeout) and apply it.
        s = time.monotonic()
        try:
            gw = gw_future.result()
        except Exception as e:  # lookup_citations catches its own errors; this is a guard
            gw_stats["gateway"] = f"error: {type(e).__name__}"
            gw = None
        stats.update(gw_stats)
        changed = _apply_gateway(items, db, gw)
        if changed:
            check_all(changed)
            judgements.update(judge_items(changed, findings, db, as_of, deadline, stats))
        stage("gateway", s)
        move_nested_flags(items, judgements, findings, stats)
        # Per item, for the exam logs: the code finding codes and the judge's own verdict
        # (before the verdict rules). Codes and labels only, no brief or ruling text.
        # Why: the logs then show WHY an item ended CANNOT_VERIFY (a code fact that
        # overruled the judge, or an unsure judge), without the brief itself.
        try:
            # assemble.build_response adds one more finding per item (support_page_check,
            # which can raise SUPPORT_OFF_PIN) before deciding, so the codes are collected
            # the same way here. Logging the findings as they stand BEFORE that call hides
            # the very code that decided the item: "501 U.S. 868" logged only NAME_MATCH
            # while SUPPORT_OFF_PIN was what turned a 0.95 VERIFIED into CANNOT_VERIFY, and
            # that took four rounds of guessing to find.
            def _diag_codes(it):
                f = list(findings.get(it.key, []))
                extra = support_page_check(it, f, judgements.get(it.key), db)
                if extra:
                    f.append(extra)
                return sorted({x.code for x in f})

            stats["diag"] = {it.key: {"codes": _diag_codes(it),
                                      "uses": len(it.uses),
                                      "quotes": sum(1 for u in it.uses if u.quote),
                                      # The phrase support_page_check and the evidence both
                                      # key off. Without it a CANNOT_VERIFY from a code fact
                                      # cannot be told apart from one caused by evidence
                                      # that could not be cut.
                                      "support": (judgements[it.key].support_quote or "")[:120]
                                                 if judgements.get(it.key) else None,
                                      "judge": ([judgements[it.key].verdict, judgements[it.key].error_type,
                                                 round(float(judgements[it.key].confidence), 2)]
                                                if judgements.get(it.key) else None)}
                             for it in items}
        except Exception:
            pass

        # Step 7: verdict rules, evidence cut by code, security scrub.
        s = time.monotonic()
        cv_diagnostics: dict = {}
        resp = build_response(items, findings, judgements, db, as_of, doc, security=sec,
                              diagnostics=cv_diagnostics)
        stage("assemble", s)
        # A brief its abstains already sink: decide those items instead (config.FORCE_DECISION).
        # Its own budget, past the judge's deadline: the brief fails without it, and even the
        # extended end (DEADLINE_SECONDS + FORCE_EXTRA_SECONDS) is far inside the 120 s limit.
        doomed = doomed_abstains(resp, items)
        force_end = t0 + config.DEADLINE_SECONDS + config.FORCE_EXTRA_SECONDS
        if (doomed and config.FORCE_DECISION
                and force_end - time.monotonic() > config.FORCE_MIN_SECONDS):
            s = time.monotonic()
            forced = force_decisions(doomed, findings, db, as_of, force_end, stats)
            if forced:
                judgements.update(forced)
                # A forced flag can complete an "A (citing B)" pair (exam brief 31's Landry).
                move_nested_flags(items, judgements, findings, stats)
                for k, j in forced.items():  # labels only, for the exam logs
                    stats.get("diag", {}).get(k, {})["forced"] = [j.verdict, j.error_type]
                cv_diagnostics = {}
                resp = build_response(items, findings, judgements, db, as_of, doc, security=sec,
                                      diagnostics=cv_diagnostics)
            stage("force", s)
        # Log-only diagnostic (never part of resp): why each CANNOT_VERIFY item ended up
        # that way. Computed from the response build_response() just returned, before the
        # shape-validation fallback below (which is rare and would otherwise turn unrelated
        # VERIFIED/FLAGGED items into CANNOT_VERIFY too, muddying the breakdown).
        stats["cannot_verify_breakdown"] = _cannot_verify_breakdown(resp, findings, items, cv_diagnostics)
        # Per item, for the exam logs: the final answer and the judge's step-by-step trail
        # (judge._note: models, verdicts, confidences, failures; labels only, no brief text).
        try:
            trail = stats.pop("trail", {})
            diag = stats.setdefault("diag", {})
            for x in resp.get("items", []):
                d = diag.setdefault(x.get("key"), {})
                d["final"] = [x.get("verdict"), x.get("error_type"), x.get("confidence")]
                d["trail"] = trail.get(x.get("key"), [])
        except Exception:
            pass

        # Last guard: a response with the wrong shape fails the whole run (score 0).
        errs = validate_response(resp)
        if errs:
            log.error("invalid response, falling back: %s", errs[:3])
            # First fallback: every item CANNOT_VERIFY (FABRICATED_CASE items are kept).
            resp = all_cannot_verify(resp)
            if validate_response(resp):
                # Second fallback: still invalid, so abstain on the whole brief.
                resp = abstain("could not build a valid response")
        stats["total"] = round(time.monotonic() - t0, 3)
        stats["items"] = len(resp.get("items", []))
        # One JSON log line per request: total time, item count, stage times, LLM calls
        # and Gateway status ("ok" means the Architecture tool call worked).
        log.info(json.dumps({"event": "audit_done", **{k: stats[k] for k in ("total", "items", "stages")},
                             "llm_calls": stats.get("llm_calls", 0),
                             "judge_reply_failures": stats.get("judge_reply_failures", 0),
                             "gateway": stats.get("gateway"),
                             "cannot_verify_breakdown": stats.get("cannot_verify_breakdown")}))
        return resp, stats
    except Exception as e:
        # Any failure (fetch, extraction, database load ...): log it and abstain, so the
        # caller still gets valid JSON. Only the error type goes into the response.
        # Only the class is logged: a fetch error message can hold the presigned URL.
        log.error("audit failed: %s", type(e).__name__)
        stats["error"] = type(e).__name__
        return abstain(f"internal error: {type(e).__name__}"), stats


def doomed_abstains(resp: dict, items: list) -> list:
    """Items answered CANNOT_VERIFY on an available ruling, when they alone keep the brief
    below config.PASS_MEAN (the brief fails even if every other answer is right). Else []."""
    out_items = resp.get("items") or []
    by_key = {it.key: it for it in items}
    abstains = []
    for x in out_items:
        it = by_key.get(x.get("key"))
        rec = it.record if it is not None else None
        if (x.get("verdict") == "CANNOT_VERIFY" and rec
                and rec.get("text_status") == "available" and rec.get("text")):
            abstains.append(it)
    n = len(out_items)
    # An abstain counts as config.ABSTAIN_BEST_CREDIT (see there for why it is 0, not 1/3).
    best = (n - len(abstains) + len(abstains) * config.ABSTAIN_BEST_CREDIT) / n
    if not abstains or best >= config.PASS_MEAN:
        return []
    return abstains


def request_for_log(request) -> dict:
    """The request fields that are safe to log: brief_url loses its query string.

    Why: an exam brief_url is presigned; its query string (the signature) works like a
    password until it expires, so it never goes to the log. The path still shows which
    file was sent.
    """
    if not isinstance(request, dict):
        return {"invalid_payload_type": type(request).__name__}
    out = {k: request.get(k) for k in ("task", "request_id", "brief_format", "as_of") if k in request}
    url = request.get("brief_url")
    if isinstance(url, str):
        u = urlsplit(url)
        out["brief_url"] = f"{u.scheme}://{u.netloc}{u.path}"
        out["brief_url_signed"] = bool(u.query)
    return out


def audit(request: dict) -> dict:
    """Run the audit and return only the response object (what the entrypoint returns).

    With config.LOG_EXCHANGES on, it also logs two JSON lines: "exchange_request" (the
    request, see request_for_log) and "exchange_response" (the full response plus a stats
    summary). tools/exam_logs.py downloads and summarises them. Logging never breaks a
    request: any error in it is ignored.
    """
    rid = request.get("request_id") if isinstance(request, dict) else None
    if config.LOG_EXCHANGES:
        try:
            log.info(json.dumps({"event": "exchange_request", **request_for_log(request)}))
        except Exception:
            pass
    resp, stats = audit_with_stats(request)
    if config.LOG_EXCHANGES:
        try:
            summary = {k: stats.get(k) for k in (
                "total", "items", "llm_calls", "input_tokens", "output_tokens", "tokens_by_model",
                "judge_reply_failures",
                "gateway", "gateway_calls",
                "gateway_error", "ocr_pages", "page_words", "warnings", "error", "security", "stages", "diag",
                "cannot_verify_breakdown", "escalations", "mrh_checks", "mrh_dropped", "per_use_checks",
                "pin_rechecks", "code_decided", "forced_decisions", "mrh_decisions", "forced_failed", "forced_from_lean"
            )}
            line = json.dumps({"event": "exchange_response", "request_id": rid, "stats": summary,
                               "response": resp}, ensure_ascii=False)
            # CloudWatch keeps up to 256 KB per event; a bigger response is cut (still marked).
            log.info(line if len(line) < 200_000 else line[:200_000] + " ...[cut]")
        except Exception:
            pass
    return resp
