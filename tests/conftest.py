"""Shared setup for all tests: offline settings, two fake case databases and a small helper.

What it does:
- Sets environment variables BEFORE any agent code is imported, so the whole test run is
  offline: the mock judge (no Bedrock call), OCR off (no Textract), and the synthetic case
  database in tools/eval/synthetic/ instead of the real cases.jsonl.
- Puts app/agent and the project root on sys.path, so tests can import `brief_auditor`
  and `tools.eval` without installing anything.
- Gives two databases: `syn_db` (the full synthetic set, with known answers in
  relations.json) and `tiny_db` (four hand-written rulings that cover each trap).

Why: the real data is "event use only" and AWS is not available on a laptop. These fakes
let every check run in seconds, the same way every time.
"""
import os
import sys
from pathlib import Path

# file:// brief URLs are refused by the app unless this is "1"; the tests read local files.
# It must be set before any brief_auditor import. App code never sets it.
os.environ.setdefault("ALLOW_FILE_URLS", "1")

ROOT = Path(__file__).resolve().parents[1]
SYN = ROOT / "tools" / "eval" / "synthetic"
# setdefault: a developer can still override these from the shell (for example, a real run).
os.environ.setdefault("JUDGE_MODE", "mock")
os.environ.setdefault("OCR_MODE", "off")
os.environ.setdefault("LLM_PROVIDER", "bedrock")  # a local .env may say "tr"; tests fake Bedrock
os.environ.setdefault("CASES_PATH", str(SYN / "cases.jsonl"))
sys.path.insert(0, str(ROOT / "app" / "agent"))
sys.path.insert(0, str(ROOT))

import pytest  # noqa: E402


@pytest.fixture(scope="session")
def syn_db():
    """The full synthetic case database, loaded once for the whole test run.

    It is built by tools/eval/make_synth_db.py with known overrulings, dissents and page
    ranges, so tests can compare what our database code finds with the planted truth.
    """
    from brief_auditor.casedb import CaseDB, load_records
    return CaseDB(load_records(SYN / "cases.jsonl"))


@pytest.fixture(scope="session")
def relations():
    """The planted truth for the synthetic database (overrulings, dissents, page ranges).

    Tests use it as the answer key for what casedb.py should discover on its own.
    """
    import json
    return json.loads((SYN / "relations.json").read_text())


# Ruling A (Harlow v. Benning). Planted on purpose:
# - page marks *218 to *221, and one sentence that crosses the *220 mark;
# - the "voidable, not void" sentence on page 221, used for flipped-word (MISQUOTE) tests;
# - a dissent after "JUSTICE ORWIN, dissenting.", used for the MISREPRESENTED_HOLDING test.
TEXT_A = ("HARLOW v. BENNING\nSupreme Court of Dunmore\nDecided March 11, 2019\n*218 OPINION\n"
          "The tenant appeals from a judgment of possession.\n"
          "*219 The question is whether a landlord may terminate a lease after accepting rent.\n"
          "We hold that a landlord who accepts rent with knowledge of a breach waives the right to "
          "terminate the lease for *220 that breach. The judgment is reversed.\n"
          "*221 A contract signed under economic duress is voidable, not void.\n"
          "JUSTICE ORWIN, dissenting.\nI would hold that acceptance of rent never waives a breach.\n")
# Ruling B (Vance v. Pryor, decided 2025-02-14) overrules ruling A on page 9.
# So A is good law for an as_of before that date, and OVERRULED on or after it.
TEXT_B = ("VANCE v. PRYOR\nSupreme Court of Dunmore\nDecided February 14, 2025\n*3 OPINION\n"
          "We granted review to reconsider the waiver rule.\n"
          "*9 To the extent Harlow v. Benning, 412 Dun. Rep. 3d 218, holds that a landlord waives "
          "the right to terminate by accepting rent, it is overruled.\n")


@pytest.fixture()
def tiny_db():
    """A four-ruling database written by hand, one ruling per trap.

    a: Harlow, with a parallel citation (112 Dun. App. 119), page marks and a dissent.
    b: Vance, which overrules Harlow in 2025 (tests the as_of date rule).
    c: Ostrander, text_status "unavailable" with no text, so the answer must be CANNOT_VERIFY.
    d: Tallis v. Greenway Holdings, used for the WRONG_NAME test ("Tallis v. Ford" in briefs).
    Any citation not listed here (for example 358 Dun. 42) is a FABRICATED_CASE.
    """
    from brief_auditor.casedb import CaseDB
    return CaseDB([
        {"case_id": "a", "case_name": "Harlow v. Benning", "citations": ["412 Dun. Rep. 3d 218", "112 Dun. App. 119"],
         "court": "Supreme Court of Dunmore", "date_filed": "2019-03-11", "text_status": "available", "text": TEXT_A},
        {"case_id": "b", "case_name": "Vance v. Pryor", "citations": ["440 Dun. Rep. 3d 3"],
         "court": "Supreme Court of Dunmore", "date_filed": "2025-02-14", "text_status": "available", "text": TEXT_B},
        {"case_id": "c", "case_name": "Ostrander v. Kell", "citations": ["420 Dun. Rep. 3d 77"],
         "court": "Supreme Court of Dunmore", "date_filed": "2020-05-19", "text_status": "unavailable", "text": None},
        {"case_id": "d", "case_name": "Tallis v. Greenway Holdings, LLC", "citations": ["96 Dun. App. 310"],
         "court": "Dunmore Court of Appeals", "date_filed": "2017-10-04", "text_status": "available",
         "text": "TALLIS v. GREENWAY HOLDINGS, LLC\n*310 OPINION\nA party seeking an injunction must show irreparable harm.\n*311 More text here.\n"},
    ])


def doc_of(text):
    """Wrap plain text as a one-page BriefDoc, as if it came out of the extract step.

    This lets citation, check and assemble tests skip PDF making and test only their own step.
    """
    from brief_auditor.datatypes import BriefDoc
    return BriefDoc(text=text, page_starts=[0], segments=[], removed=[], ocr_pages=[])
