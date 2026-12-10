"""Shared test fixtures. Never touches the real cases.jsonl: everything here
is tiny fake data, written to a temp file so casedb.get_db() has something to
load.
"""
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
AGENT_DIR = ROOT / "app" / "agent"

for _p in (str(AGENT_DIR), str(ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

_RECORD_A_TEXT = (
    "412 Dun. Rep. 3d 218 (2019)\n"
    "112 Dun. App. 119\n"
    "HARLOW v. BENNING\n"
    "Supreme Court of the State of Dunmore.\n"
    "March 11, 2019.\n"
    "*218 We hold that a landlord who accepts rent with knowledge of a breach "
    "waives the right to terminate the lease for *220 that breach.\n"
    "*221 A contract signed under economic duress is voidable, not void.\n"
    "JUSTICE ORWIN, dissenting.\n"
    "I would hold that acceptance of rent never waives a breach.\n"
)

_RECORD_B_TEXT = (
    "440 Dun. Rep. 3d 3 (2025)\n"
    "VANCE v. PRYOR\n"
    "Supreme Court of the State of Dunmore.\n"
    "February 14, 2025.\n"
    "*3 To the extent Harlow v. Benning, 412 Dun. Rep. 3d 218, holds that a "
    "landlord waives the right to terminate by accepting rent, it is overruled.\n"
    "*9 Further discussion follows.\n"
)

_RECORD_D_TEXT = (
    "96 Dun. App. 310 (2016)\n"
    "TALLIS v. GREENWAY HOLDINGS, LLC\n"
    "Court of Appeal of the State of Dunmore.\n"
    "*310 A party seeking an injunction must show irreparable harm.\n"
    "*311 The trial court did not abuse its discretion in denying relief.\n"
)

FAKE_RECORDS = [
    {
        "case_id": "dn-test-a",
        "case_name": "Harlow v. Benning",
        "citations": ["412 Dun. Rep. 3d 218", "112 Dun. App. 119"],
        "court": "Supreme Court of the State of Dunmore",
        "date_filed": "2019-03-11",
        "text_status": "available",
        "text": _RECORD_A_TEXT,
    },
    {
        "case_id": "dn-test-b",
        "case_name": "Vance v. Pryor",
        "citations": ["440 Dun. Rep. 3d 3"],
        "court": "Supreme Court of the State of Dunmore",
        "date_filed": "2025-02-14",
        "text_status": "available",
        "text": _RECORD_B_TEXT,
    },
    {
        "case_id": "dn-test-c",
        "case_name": "Ostrander v. Kell",
        "citations": ["420 Dun. Rep. 3d 77"],
        "court": "Supreme Court of the State of Dunmore",
        "date_filed": "2020-01-01",
        "text_status": "unavailable",
        "text": None,
    },
    {
        "case_id": "dn-test-d",
        "case_name": "Tallis v. Greenway Holdings, LLC",
        "citations": ["96 Dun. App. 310"],
        "court": "Court of Appeal of the State of Dunmore",
        "date_filed": "2016-05-01",
        "text_status": "available",
        "text": _RECORD_D_TEXT,
    },
]

_tmp_cases_file = tempfile.NamedTemporaryFile(
    mode="w", suffix=".jsonl", prefix="fake-cases-", delete=False
)
for _rec in FAKE_RECORDS:
    _tmp_cases_file.write(json.dumps(_rec) + "\n")
_tmp_cases_file.close()

os.environ.setdefault("JUDGE_MODE", "mock")
os.environ.setdefault("OCR_MODE", "off")
os.environ.setdefault("ALLOW_FILE_URLS", "1")
os.environ.setdefault("CASES_PATH", _tmp_cases_file.name)

import pytest  # noqa: E402  (must come after the env/sys.path setup above)

from brief_auditor.casedb import CaseDB  # noqa: E402
from brief_auditor.datatypes import BriefDoc  # noqa: E402


@pytest.fixture
def tiny_db():
    return CaseDB([dict(r) for r in FAKE_RECORDS])


def doc_of(text: str) -> BriefDoc:
    return BriefDoc(text=text, page_starts=[0], segments=[], removed=[], ocr_pages=[])
