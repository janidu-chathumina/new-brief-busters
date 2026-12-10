from brief_auditor import assemble


def test_validate_response_accepts_good_response():
    resp = {
        "items": [
            {
                "key": "412 Dun. Rep. 3d 218",
                "verdict": "VERIFIED",
                "error_type": None,
                "confidence": 0.75,
                "evidence": "A sentence long enough.",
            },
        ],
        "summary": "Checked 1 citations: 1 verified, 0 flagged, 0 cannot verify.",
    }
    assert assemble.validate_response(resp) == []


def test_validate_response_accepts_abstain_shape():
    resp = assemble.abstain("nope")
    assert assemble.validate_response(resp) == []


def test_validate_response_rejects_extra_item_field():
    resp = {
        "items": [
            {"key": "X", "verdict": "VERIFIED", "error_type": None, "request_id": "abc"},
        ],
    }
    problems = assemble.validate_response(resp)
    assert any("extra fields" in p for p in problems)


def test_validate_response_rejects_error_type_on_verified_item():
    resp = {
        "items": [
            {"key": "X", "verdict": "VERIFIED", "error_type": "MISQUOTE"},
        ],
    }
    problems = assemble.validate_response(resp)
    assert any("null unless FLAGGED" in p for p in problems)


def test_validate_response_rejects_list_body():
    assert assemble.validate_response([1, 2, 3]) == ["response is not a JSON object"]


def test_all_cannot_verify_keeps_fabricated_case_and_flattens_the_rest():
    resp = {
        "items": [
            {"key": "A", "verdict": "FLAGGED", "error_type": "FABRICATED_CASE", "confidence": 0.9},
            {
                "key": "B",
                "verdict": "VERIFIED",
                "error_type": None,
                "confidence": 0.75,
                "evidence": "whatever text",
            },
            {
                "key": "C",
                "verdict": "FLAGGED",
                "error_type": "MISQUOTE",
                "confidence": 0.6,
                "evidence": "whatever text",
            },
        ],
    }
    out = assemble.all_cannot_verify(resp)
    by_key = {item["key"]: item for item in out["items"]}

    assert by_key["A"] == {"key": "A", "verdict": "FLAGGED", "error_type": "FABRICATED_CASE", "confidence": 0.9}
    assert by_key["B"] == {"key": "B", "verdict": "CANNOT_VERIFY", "error_type": None, "confidence": 0.5}
    assert by_key["C"] == {"key": "C", "verdict": "CANNOT_VERIFY", "error_type": None, "confidence": 0.5}
    assert all("evidence" not in item for item in out["items"])
