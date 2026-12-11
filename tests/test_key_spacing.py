"""A citation printed with a stray space in the reporter is keyed as the ruling's own citation."""
from conftest import doc_of

from brief_auditor.casedb import CaseDB
from brief_auditor.citations import find_items


def _db():
    return CaseDB([{"case_id": "r", "case_name": "Rios v. Ziglar", "citations": ["398 F.3d 1201"],
                    "court": "10th Cir.", "date_filed": "2005-01-01", "text_status": "available",
                    "text": "The writ issues only when no other adequate remedy exists."}])


def test_a_stray_space_in_the_reporter_takes_the_rulings_own_citation():
    """Exam brief 32 printed "398 F. 3d 1201": the key the grader matches is 398 F.3d 1201."""
    items = find_items(doc_of("See Rios v. Ziglar, 398 F. 3d 1201, 1206 (10th Cir. 2005)."), _db())
    assert [i.key for i in items] == ["398 F.3d 1201"]


def test_a_citation_printed_like_the_ruling_keeps_its_key():
    items = find_items(doc_of("See Rios v. Ziglar, 398 F.3d 1201, 1206 (10th Cir. 2005)."), _db())
    assert [i.key for i in items] == ["398 F.3d 1201"]
