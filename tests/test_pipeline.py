import pytest

from conftest import doc_of

from brief_auditor import config, pipeline
from brief_auditor.datatypes import CitationItem, CitationUse


def test_bad_brief_url_abstains():
    resp = pipeline.audit({"task": "brief_auditor", "brief_url": "nope", "as_of": "2025-01-01"})
    assert resp["abstain"] is True
    assert resp["items"] == []


def test_non_dict_request_abstains():
    resp = pipeline.audit([1, 2, 3])
    assert resp["abstain"] is True
    assert resp["items"] == []


def test_full_request_happy_path(monkeypatch, tmp_path):
    fitz = pytest.importorskip("pymupdf")

    pdf_path = tmp_path / "brief.pdf"
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Harlow v. Benning, 412 Dun. Rep. 3d 218, 221.")
    doc.save(str(pdf_path))
    doc.close()
    pdf_bytes = pdf_path.read_bytes()

    def fake_fetch_brief(url, timeout=None, hint=None):
        return pdf_bytes, "pdf"

    monkeypatch.setattr(pipeline, "fetch_brief", fake_fetch_brief)

    request = {
        "task": "brief_auditor",
        "request_id": "t1",
        "brief_url": f"file://{pdf_path}",
        "brief_format": "pdf",
        "as_of": "2025-12-31",
    }
    resp = pipeline.audit(request)
    assert "abstain" not in resp
    assert pipeline.validate_response(resp) == []


def test_find_items_crash_aborts_to_abstain(monkeypatch):
    def boom(doc, db):
        raise RuntimeError("boom")

    monkeypatch.setattr(pipeline, "fetch_brief", lambda url, timeout=None, hint=None: (b"", "pdf"))
    monkeypatch.setattr(pipeline, "find_items", boom)

    request = {
        "task": "brief_auditor",
        "brief_url": "file:///tmp/does-not-matter.pdf",
        "as_of": "2025-12-31",
    }
    resp = pipeline.audit(request)
    assert resp.get("abstain") is True
    assert pipeline.validate_response(resp) == []


def test_check_error_keeps_item_but_not_verified(monkeypatch, tiny_db):
    record_a = tiny_db.by_id["dn-test-a"]
    key = "412 Dun. Rep. 3d 218"
    use = CitationUse(
        key=key,
        volume=412,
        reporter="Dun. Rep. 3d",
        first_page=218,
        pins=[221],
        start=0,
        end=10,
        brief_case_name="Harlow v. Benning",
        quote=None,
        context="",
    )
    item = CitationItem(key=key, uses=[use], record=record_a)

    monkeypatch.setattr(pipeline, "fetch_brief", lambda url, timeout=None, hint=None: (b"", "pdf"))
    monkeypatch.setattr(
        pipeline,
        "extract_brief",
        lambda data, fmt: doc_of("Harlow v. Benning, 412 Dun. Rep. 3d 218."),
    )
    monkeypatch.setattr(pipeline, "find_items", lambda doc, db: [item])

    def boom(item, db, as_of):
        raise ValueError("boom")

    monkeypatch.setattr(pipeline, "run_checks", boom)

    request = {
        "task": "brief_auditor",
        "brief_url": "file:///tmp/does-not-matter.pdf",
        "as_of": "2025-12-31",
    }
    resp = pipeline.audit(request)
    assert pipeline.validate_response(resp) == []
    assert len(resp["items"]) == 1
    assert resp["items"][0]["key"] == key
    assert resp["items"][0]["verdict"] != "VERIFIED"


def test_disallowed_urls_abstain_without_fetch(monkeypatch):
    calls = []
    monkeypatch.setattr(
        pipeline, "fetch_brief", lambda *a, **k: (calls.append(1), (b"", "pdf"))[1]
    )
    monkeypatch.setattr(config, "ALLOW_FILE_URLS", False)

    resp = pipeline.audit({"brief_url": "file:///etc/passwd", "as_of": "2025-12-31"})
    assert resp.get("abstain") is True
    assert calls == []

    resp2 = pipeline.audit({"brief_url": "http://169.254.169.254/latest", "as_of": "2025-12-31"})
    assert resp2.get("abstain") is True
    assert calls == []


def test_main_invoke_rejects_non_dict():
    pytest.importorskip("bedrock_agentcore")
    import main as agent_main

    resp = agent_main.invoke("not a dict")
    assert resp.get("abstain") is True
