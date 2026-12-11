"""End-to-end tests for the whole pipeline (app/agent/brief_auditor/pipeline.py).

`audit(request)` runs every step for one request: fetch -> extract -> find citations ->
lookup -> code checks -> AI judge -> assemble. It always returns one JSON object.

Why these tests matter:
- A bad request must give the "abstain" shape, never a crash. Broken output scores 0, and
  an honest abstain still scores 0.3 (golden rule 7: always have a safe answer).
- On the synthetic briefs (fake PDFs with known answers, some with scan pages and planted
  phrases), every response must pass the shape check, must not leak a planted token, and
  must score well with our local scorer. This proves the steps fit together.

All offline: briefs are read from local files (file://), with the mock judge and mock OCR.
Skipped if PyMuPDF is not installed.
"""
import json
import os

import pytest

pytest.importorskip("pymupdf")
from conftest import SYN  # noqa: E402


def test_bad_request_abstains():
    """A request with an invalid brief_url ("nope") gives the abstain shape with no items.

    The request cannot be processed, so the safe answer is abstain, not an error or a crash.
    """
    from brief_auditor.pipeline import audit
    r = audit({"task": "brief_auditor", "brief_url": "nope", "as_of": "2026-01-01"})
    assert r["abstain"] is True and r["items"] == []


def test_synthetic_set_end_to_end(monkeypatch, syn_db):
    """Every synthetic request runs end to end: valid shape, no leak, mean score at least 0.95.

    This is the same check as `python -m tools.eval.run --set synthetic`, run as a test, so
    a change that breaks one step shows up before a merge.
    """
    from brief_auditor import casedb, config
    from brief_auditor.assemble import validate_response
    from brief_auditor.pipeline import audit
    from tools.eval.scorer import score_brief

    # mock OCR: scan pages get their text from ocr_mock.json (written by tools/eval/synth.py)
    monkeypatch.setattr(config, "OCR_MODE", "mock")
    monkeypatch.setenv("OCR_MOCK_FILE", str(SYN / "ocr_mock.json"))
    # make the pipeline use the synthetic database
    casedb.set_db(syn_db)
    answers = {json.loads(l)["request_id"]: json.loads(l) for l in open(SYN / "answers.jsonl")}
    scores = []
    for line in open(SYN / "requests.jsonl"):
        req = json.loads(line)
        # point brief_url at the local copy of the PDF instead of a web URL (no network)
        req["brief_url"] = "file://" + str(SYN / "docs" / os.path.basename(req["brief_url"]))
        resp = audit(req)
        assert validate_response(resp) == []
        s = score_brief(resp, answers[req["request_id"]], syn_db)
        assert not s["leak"]
        scores.append(s["score"])
    # reset the shared database so other tests load their own
    casedb.set_db(None)
    assert sum(scores) / len(scores) >= 0.95


def _run_synthetic(monkeypatch, syn_db):
    """Run every synthetic request through audit() and return the responses (offline)."""
    from brief_auditor import casedb, config
    from brief_auditor.assemble import validate_response
    from brief_auditor.pipeline import audit

    monkeypatch.setattr(config, "OCR_MODE", "mock")
    monkeypatch.setenv("OCR_MOCK_FILE", str(SYN / "ocr_mock.json"))
    casedb.set_db(syn_db)
    out = []
    try:
        for line in open(SYN / "requests.jsonl"):
            req = json.loads(line)
            req["brief_url"] = "file://" + str(SYN / "docs" / os.path.basename(req["brief_url"]))
            resp = audit(req)
            assert validate_response(resp) == []
            out.append(resp)
    finally:
        casedb.set_db(None)
    return out


def test_judge_returns_nothing_never_verified(monkeypatch, syn_db):
    """If the judge gives no judgement for any item, nothing is VERIFIED and fabricated cases stay flagged.

    Simulates a judge outage or the 60 s deadline. Code cannot check the holding, so a
    VERIFIED here would risk -1 per item; the response must still be valid.
    """
    from brief_auditor import pipeline
    monkeypatch.setattr(pipeline, "judge_items", lambda items, *a, **k: {it.key: None for it in items})
    resps = _run_synthetic(monkeypatch, syn_db)
    items = [x for r in resps for x in r["items"]]
    assert items and not any(x["verdict"] == "VERIFIED" for x in items)
    assert any(x["error_type"] == "FABRICATED_CASE" for x in items)


def test_crashed_checks_never_verified(monkeypatch, syn_db):
    """If run_checks raises, the item is CANNOT_VERIFY (or FABRICATED when no record), never VERIFIED.

    The pipeline stores a CHECK_ERROR finding; decide() treats it as "no proof", even when
    the (mock) judge says VERIFIED. CHECK_ERROR must never appear in the response.
    """
    from brief_auditor import pipeline
    real = pipeline.run_checks

    def boom(item, db, as_of):
        raise RuntimeError("boom")

    monkeypatch.setattr(pipeline, "run_checks", boom)
    resps = _run_synthetic(monkeypatch, syn_db)
    items = [x for r in resps for x in r["items"]]
    assert items and not any(x["verdict"] == "VERIFIED" for x in items)
    assert all(x["verdict"] == "CANNOT_VERIFY" or x["error_type"] == "FABRICATED_CASE" for x in items)
    assert "CHECK_ERROR" not in str(resps)
    monkeypatch.setattr(pipeline, "run_checks", real)


def test_request_for_log_drops_the_presigned_query():
    """The logged request keeps the file path but never the signature (it works like a password)."""
    from brief_auditor.pipeline import request_for_log
    r = request_for_log({"task": "brief_auditor", "request_id": "r1", "as_of": "2025-12-31", "brief_format": "pdf",
                         "brief_url": "https://exam.example/briefs/b7.pdf?X-Amz-Signature=secret&X-Amz-Expires=3600"})
    assert r["brief_url"] == "https://exam.example/briefs/b7.pdf" and r["brief_url_signed"] is True
    assert "secret" not in str(r) and r["request_id"] == "r1"


def test_audit_logs_request_and_response(caplog):
    """audit() logs one exchange_request and one exchange_response line (with the response)."""
    import json, logging
    from brief_auditor.pipeline import audit
    with caplog.at_level(logging.INFO, logger="brief_auditor"):
        resp = audit({"task": "brief_auditor", "request_id": "r2"})  # invalid request -> abstain
    events = [json.loads(m[m.find("{"):]) for m in caplog.messages if '"exchange_' in m]
    assert [e["event"] for e in events] == ["exchange_request", "exchange_response"]
    assert events[1]["request_id"] == "r2" and events[1]["response"] == resp


def test_exam_logs_parses_plain_and_otel_lines():
    """tools/exam_logs reads our line both as plain text and inside an OpenTelemetry record."""
    import json
    from tools.exam_logs import parse
    line = json.dumps({"event": "exchange_response", "request_id": "r3"})
    assert parse("INFO:brief_auditor:" + line)["request_id"] == "r3"
    assert parse(json.dumps({"body": "INFO:brief_auditor:" + line, "severityText": "INFO"}))["request_id"] == "r3"
    assert parse("INFO:other: nothing here") is None


def test_unreadable_scan_abstains_instead_of_empty_items(monkeypatch, tmp_path, syn_db):
    """Exam briefs 14 and 22: OCR failed on a full-page scan and the answer was an empty
    item list (score 0). With no citation found and a page left unread, abstain (0.3)."""
    import pymupdf
    from brief_auditor import config, extract, pipeline
    doc = pymupdf.open()
    page = doc.new_page()
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 40), 0)
    pix.clear_with(180)
    page.insert_image(page.rect, pixmap=pix)  # an image-only page: no text layer
    f = tmp_path / "scan.pdf"
    f.write_bytes(doc.tobytes())

    def fail(png, pno, sha):
        raise RuntimeError("ValidationException")
    monkeypatch.setattr(extract, "_ocr", fail)
    monkeypatch.setattr(config, "OCR_MODE", "textract")
    resp, stats = pipeline.audit_with_stats({"task": "brief_auditor", "request_id": "scan-1",
                                              "brief_url": f"file://{f}", "brief_format": "pdf",
                                              "as_of": "2025-12-31"})
    assert resp["abstain"] is True and resp["items"] == [] and "page(s) [1]" in resp["abstain_reason"]
    assert any("OCR failed on page 1" in w for w in stats["warnings"])


def test_gateway_runs_beside_the_judge_and_a_changed_record_is_judged_again(monkeypatch, syn_db):
    """The Gateway lookup runs in the background while checks and the judge run. When its
    answer names another record for an item, that item is checked and judged again on the
    new record, so the answer is the same as when the lookup ran first."""
    from brief_auditor import casedb, config, pipeline
    monkeypatch.setattr(config, "OCR_MODE", "mock")
    monkeypatch.setenv("OCR_MOCK_FILE", str(SYN / "ocr_mock.json"))
    casedb.set_db(syn_db)
    other = next(iter(syn_db.by_id))
    switched = {}

    def fake_lookup(keys, stats):
        stats["gateway"] = "ok"
        switched["key"] = keys[0]
        return {keys[0]: other}
    checked, judged = [], []
    real_checks, real_judge = pipeline.run_checks, pipeline.judge_items
    monkeypatch.setattr(pipeline, "lookup_citations", fake_lookup)
    monkeypatch.setattr(pipeline, "run_checks", lambda it, *a: (checked.append((it.key, it.record and it.record["case_id"])), real_checks(it, *a))[1])
    monkeypatch.setattr(pipeline, "judge_items", lambda its, *a: (judged.append([i.key for i in its]), real_judge(its, *a))[1])
    req = json.loads(open(SYN / "requests.jsonl").readline())
    req["brief_url"] = "file://" + str(SYN / "docs" / os.path.basename(req["brief_url"]))
    resp, stats = pipeline.audit_with_stats(req)
    assert stats["gateway"] == "ok"
    first = [c for c in checked if c[0] == switched["key"]]
    if first[0][1] != other:     # the local record differed: checked and judged again on the Gateway's
        assert first[-1][1] == other and len(judged) == 2 and switched["key"] in judged[1]
    else:                        # same record: nothing is done twice
        assert len(judged) == 1


def test_stats_log_every_items_final_answer_and_trail(monkeypatch, syn_db):
    """The exam log (stats["diag"]) holds, per item, the final answer and the judge's trail,
    so the next run's logs show how each answer came about. Labels only: no brief text."""
    from brief_auditor import casedb, config
    from brief_auditor.pipeline import audit_with_stats

    monkeypatch.setattr(config, "OCR_MODE", "mock")
    monkeypatch.setenv("OCR_MOCK_FILE", str(SYN / "ocr_mock.json"))
    casedb.set_db(syn_db)
    try:
        req = json.loads(open(SYN / "requests.jsonl").readline())
        req["brief_url"] = "file://" + str(SYN / "docs" / os.path.basename(req["brief_url"]))
        resp, stats = audit_with_stats(req)
    finally:
        casedb.set_db(None)
    assert resp["items"] and "trail" not in stats
    for x in resp["items"]:
        d = stats["diag"][x["key"]]
        assert d["final"][:2] == [x["verdict"], x["error_type"]]
        assert isinstance(d["trail"], list)
    json.dumps(stats)  # the log line must serialise
