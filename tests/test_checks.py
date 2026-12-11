"""Tests for the code checks (app/agent/brief_auditor/checks.py).

checks.py decides everything code can decide exactly: is the case in the database, does the
name match, is the quote word for word in the ruling, is it on the pin page, is it from the
dissent, and was the case overruled on or before `as_of`. Each check adds "finding codes"
(for example QUOTE_EXACT, PAGE_MISMATCH). `code_verdict` turns the codes into a verdict
when there is no AI judgement.

Why these tests matter (verdict rules in the playbook, section 2.5):
- VERIFIED needs positive proof: name match, quote found, page right. A wrong VERIFIED
  costs a full point, so every planted error below must stop VERIFIED.
- A quote that crosses a page mark (*220) must still be found (hidden trap 11).
- Quotes with [brackets] or ellipses are fine if the meaning is the same.
- A flipped word (not, void/voidable) changes the meaning: MISQUOTE.
- If a case is cited more than once, every use is checked, and any bad use stops VERIFIED.
"""
from brief_auditor import config
from brief_auditor.assemble import decide
from brief_auditor.checks import (code_verdict, codes, locate_quote, name_compare,
                                  name_similarity, run_checks)
from brief_auditor.citations import find_items
from brief_auditor.datatypes import Judgement
from conftest import doc_of


def item(db, text):
    """Find the citations in `text` and return the first item (the only one in most tests)."""
    return find_items(doc_of(text), db)[0]


def test_name_similarity():
    """Name matching ignores a company suffix and common short forms, but not another party.

    "Inc." and "Educ." vs "Education" must still match, or real cases would get a false
    WRONG_NAME. "Tallis v. Ford" vs "Tallis v. Greenway Holdings" is a different case name.
    """
    assert name_similarity("Corley v. Ashdown Mills", "Corley v. Ashdown Mills, Inc.") == 1.0
    assert name_similarity("Tallis v. Ford", "Tallis v. Greenway Holdings, LLC") == 0.0
    assert name_similarity("Board of Educ. v. Smith", "Board of Education v. Smith") == 1.0


def test_quote_across_page_marker(tiny_db):
    """A quote is found word for word even when a "*220" page mark sits in the middle of it.

    Hidden trap 11: page marks are ignored when matching, but the span points into the
    ORIGINAL ruling text (with the mark), because evidence is cut from that text.
    """
    rec = tiny_db.by_id["a"]
    code, span, score, _ = locate_quote(tiny_db, rec, "terminate the lease for that breach")
    assert code == "QUOTE_EXACT" and "*220" in rec["text"][span[0]:span[1]]


def test_quote_ellipsis_and_brackets(tiny_db):
    """Quotes with "[A]", ". . ." or "…" still count as exact when the words match.

    Briefs may use brackets and ellipses; they are accurate if the meaning is unchanged, so
    they must not become a false MISQUOTE.
    """
    rec = tiny_db.by_id["a"]
    assert locate_quote(tiny_db, rec, "[A] landlord who accepts rent . . . waives the right")[0] == "QUOTE_EXACT"
    assert locate_quote(tiny_db, rec, "a landlord who accepts rent … waives the right")[0] == "QUOTE_EXACT"


def test_void_vs_voidable(tiny_db):
    """The ruling says "voidable, not void"; the brief swaps it to "void, not voidable".

    The meaning is the opposite, so code must see a keyword change and flag MISQUOTE.
    """
    it = item(tiny_db, "As held, “A contract signed under economic duress is void, not voidable.” "
                       "Harlow v. Benning, 412 Dun. Rep. 3d 218, 221 (Dun. 2019).")
    f = run_checks(it, tiny_db, "2020-01-01")
    assert "QUOTE_KEYWORD_CHANGE" in codes(f)
    assert code_verdict(f)[:2] == ("FLAGGED", "MISQUOTE")


def test_dropped_not(tiny_db):
    """The brief drops "not" from the quote ("voidable, void").

    A quote that drops "not" changes the meaning, so it must be caught as a keyword change.
    """
    it = item(tiny_db, "“A contract signed under economic duress is voidable, void.” "
                       "Harlow v. Benning, 412 Dun. Rep. 3d 218, 221.")
    assert "QUOTE_KEYWORD_CHANGE" in codes(run_checks(it, tiny_db, "2020-01-01"))


def test_wrong_page(tiny_db):
    """The quote is exact but it is on page 221, and the brief's pin says 219.

    Code knows the page from the page marks, so this is FLAGGED WRONG_PAGE.
    """
    it = item(tiny_db, "“A contract signed under economic duress is voidable, not void.” "
                       "Harlow v. Benning, 412 Dun. Rep. 3d 218, 219.")
    f = run_checks(it, tiny_db, "2020-01-01")
    assert "PAGE_MISMATCH" in codes(f) and code_verdict(f)[1] == "WRONG_PAGE"


def test_verified(tiny_db):
    """Right name, exact quote, right pin page (221), and as_of before the overruling.

    All the positive proof is there, so code alone may say VERIFIED.
    """
    it = item(tiny_db, "“A contract signed under economic duress is voidable, not void.” "
                       "Harlow v. Benning, 412 Dun. Rep. 3d 218, 221.")
    assert code_verdict(run_checks(it, tiny_db, "2020-01-01"))[0] == "VERIFIED"


def test_dissent_quote(tiny_db):
    """The brief says "the court held" but the quote is from the dissent.

    What only a dissent said is not the holding, so this is MISREPRESENTED_HOLDING.
    """
    it = item(tiny_db, "The court held that “acceptance of rent never waives a breach.” "
                       "Harlow v. Benning, 412 Dun. Rep. 3d 218, 221.")
    f = run_checks(it, tiny_db, "2020-01-01")
    assert "IN_DISSENT" in codes(f) and code_verdict(f)[1] == "MISREPRESENTED_HOLDING"


def test_overruled_depends_on_as_of(tiny_db):
    """A timely partial overruling is a candidate for a different proposition."""
    text = ("A landlord who accepts rent waives the right to terminate. "
            "Harlow v. Benning, 412 Dun. Rep. 3d 218, 219.")
    assert "OVERRULE_CANDIDATE" not in codes(run_checks(item(tiny_db, text), tiny_db, "2024-12-31"))
    f = run_checks(item(tiny_db, text), tiny_db, "2025-03-01")
    assert "OVERRULE_CANDIDATE" in codes(f)
    assert "OVERRULE_CONFIRMED" not in codes(f)
    assert code_verdict(f)[:2] == ("CANNOT_VERIFY", None)
    # Vance overrules Harlow only "to the extent" it holds the waiver rule. A brief that relies
    # on the duress point (left in force) is not flagged by code: the judge decides.
    duress = ("“A contract signed under economic duress is voidable, not void.” "
              "Harlow v. Benning, 412 Dun. Rep. 3d 218, 221.")
    f = run_checks(item(tiny_db, duress), tiny_db, "2025-03-01")
    assert "OVERRULED_IN_PART" in codes(f) and code_verdict(f)[1] != "OVERRULED"


def test_not_found_and_unavailable(tiny_db):
    """A citation with no record is FABRICATED_CASE; a record with no text is CANNOT_VERIFY.

    Both are decided by code alone, as docs/brief.md asks (the database is complete).
    """
    assert code_verdict(run_checks(item(tiny_db, "Pemberton v. Marsh, 358 Dun. 42, 47."), tiny_db, "2020-01-01"))[:2] == ("FLAGGED", "FABRICATED_CASE")
    assert code_verdict(run_checks(item(tiny_db, "Ostrander v. Kell, 420 Dun. Rep. 3d 77, 81."), tiny_db, "2020-01-01"))[0] == "CANNOT_VERIFY"


def test_wrong_name(tiny_db):
    """The citation 96 Dun. App. 310 exists, but the brief calls it "Tallis v. Ford".

    The database name is "Tallis v. Greenway Holdings, LLC", so this is WRONG_NAME even
    though the quote and page are right.
    """
    it = item(tiny_db, "“A party seeking an injunction must show irreparable harm.” Tallis v. Ford, 96 Dun. App. 310, 310.")
    f = run_checks(it, tiny_db, "2020-01-01")
    assert "NAME_MISMATCH" in codes(f) and code_verdict(f)[1] == "WRONG_NAME"


# ---- the same case cited more than once: every use is checked
# GOOD is a fully correct first use. Each test below adds a second use with one planted error.
GOOD = "“A contract signed under economic duress is voidable, not void.” Harlow v. Benning, 412 Dun. Rep. 3d 218, 221. "


def test_second_use_wrong_page(tiny_db):
    """The first use is right, the second use has the wrong pin page (219 instead of 221).

    Both uses form one item, and the bad second use must flag the whole item as WRONG_PAGE.
    """
    it = item(tiny_db, GOOD + "Later: “A contract signed under economic duress is voidable, not void.” "
                             "Harlow v. Benning, 412 Dun. Rep. 3d 218, 219.")
    assert len(it.uses) == 2
    f = run_checks(it, tiny_db, "2020-01-01")
    assert {"PAGE_OK", "PAGE_MISMATCH"} <= codes(f)
    assert code_verdict(f)[:2] == ("FLAGGED", "WRONG_PAGE")


def test_second_use_altered_quote(tiny_db):
    """The first use quotes exactly, the second use changes the words ("and not valid").

    One altered quote is enough to stop VERIFIED for the whole item.
    """
    it = item(tiny_db, GOOD + "Again: “A contract signed under economic duress is voidable, and not valid.” "
                             "Harlow v. Benning, 412 Dun. Rep. 3d 218, 221.")
    f = run_checks(it, tiny_db, "2020-01-01")
    assert {"QUOTE_EXACT", "QUOTE_ALTERED"} <= codes(f)
    assert code_verdict(f)[0] != "VERIFIED"


def test_second_use_pin_out_of_range_without_quote(tiny_db):
    """The second use has no quote and a pin page (260) outside the ruling's pages (218-221).

    A page the ruling does not have is always wrong, so this is WRONG_PAGE even with no quote.
    """
    it = item(tiny_db, GOOD + "See also Harlow v. Benning, 412 Dun. Rep. 3d 218, 260.")
    f = run_checks(it, tiny_db, "2020-01-01")
    assert "PIN_OUT_OF_RANGE" in codes(f) and code_verdict(f)[1] == "WRONG_PAGE"


def test_second_use_wrong_name(tiny_db):
    """The second use gives the wrong case name ("Harlow v. Ford").

    If a case is cited more than once, the worst name counts, so this is WRONG_NAME.
    """
    it = item(tiny_db, GOOD + "See Harlow v. Ford, 412 Dun. Rep. 3d 218, 221.")
    f = run_checks(it, tiny_db, "2020-01-01")
    assert "NAME_MISMATCH" in codes(f) and code_verdict(f)[1] == "WRONG_NAME"


# ---- rule M3c: a party may be printed as its initials ("INS v. St. Cyr")
def test_rule_M3c_initials_match_the_spelled_out_party():
    """Real rulings are cited by agency initials: "INS v. St. Cyr", "EPA v. ...".

    Before, "INS" shared no word with "Immigration and Naturalization Service", the name
    scored 0.0 and a correct VERIFIED was lowered to CANNOT_VERIFY (brief 18, 533 U.S. 289).
    """
    db = "Immigration and Naturalization Service v. St. Cyr"
    assert name_compare("INS v. St. Cyr", db)[0] >= 0.8
    assert name_compare("I.N.S. v. St. Cyr", db)[0] >= 0.8
    assert name_compare("St. Cyr v. INS", db)[0] >= 0.8                    # reversed order too
    assert name_compare("Immigration and Naturalization Service v. St. Cyr", "INS v. St. Cyr")[0] >= 0.8
    assert name_compare("EPA v. EME Homer City Generation, L.P.",
                        "Environmental Protection Agency v. EME Homer City Generation, L.P.")[0] >= 0.8
    assert name_compare("U.S. v. Lopez", "United States v. Lopez")[0] >= 0.8


def test_rule_M3c_wrong_initials_stay_a_mismatch():
    """Initials only help when they really spell the other name: a wrong agency is WRONG_NAME."""
    db = "Immigration and Naturalization Service v. St. Cyr"
    assert name_compare("FCC v. St. Cyr", db)[0] <= config.NAME_MISMATCH_MAX
    assert name_compare("INS v. Prescott", db)[0] <= config.NAME_MISMATCH_MAX
    # ordinary short forms are unchanged ("Ins. Co." is Insurance, not initials)
    assert name_compare("Hartford Ins. Co. v. Smith", "Hartford Insurance Company v. Smith")[0] >= 0.8


# ---- rule M3: a brief may print the two parties in the other order
def test_rule_M3_name_compare_same_and_reversed_order():
    """Same order scores 1.0; swapped order is still a match but a little less sure (0.9).

    Some briefs print "Benning v. Harlow" for a case the database calls "Harlow v. Benning".
    That is the same case, so it must not score 0.0, but exact order is stronger proof.
    """
    assert name_compare("Harlow v. Benning", "Harlow v. Benning") == (1.0, False)
    assert name_compare("Benning v. Harlow", "Harlow v. Benning") == (0.9, True)
    assert name_similarity("Benning v. Harlow", "Harlow v. Benning") == 0.9


def test_rule_M3_reversed_order_with_different_party_is_still_mismatch():
    """Swapping the order must not hide a genuinely different party.

    "Harlow v. Prescott" shares only one party with "Harlow v. Benning" in either order, so
    it stays a mismatch (0.0); otherwise a wrong name would get through as correct.
    """
    assert name_compare("Harlow v. Prescott", "Harlow v. Benning") == (0.0, False)
    assert name_compare("Prescott v. Harlow", "Harlow v. Benning") == (0.0, False)


def test_rule_M3_reversed_order_needs_a_strong_match_not_shared_generic_words():
    """Two different cases that share common words must not become "unsure" by reversing.

    "Hesketh Mills v. Moberly Holdings" and "Rusk Holdings v. Jorvik Mills" share only the
    generic words "Mills" and "Holdings". Read in reversed order that scored 0.5, which
    falls in the "unsure" band, so a planted WRONG_NAME ended as CANNOT_VERIFY. The
    reversed reading only counts when it is a clear match (>= NAME_MATCH_MIN).
    """
    brief = "Hesketh Mills, Co. v. Moberly Holdings, Corp."
    db_name = "Rusk Holdings, Co. v. Jorvik Mills"
    assert name_compare(brief, db_name) == (0.0, False)
    assert name_similarity(brief, db_name) <= config.NAME_MISMATCH_MAX


def test_rule_M3_reversed_order_keeps_abbreviation_handling():
    """Short forms (Nat'l, Ass'n, et al., Inc.) still match when the parties are swapped.

    Reversing must not lose the normal name clean-up, or real cases would get a false
    WRONG_NAME just because both quirks happen together.
    """
    db_name = "National Bank Association, Inc. v. Smith et al."
    assert name_compare("Smith v. Nat'l Bank Ass'n", db_name) == (0.9, True)
    assert name_compare("Nat'l Bank Ass'n v. Smith", db_name) == (1.0, False)


def test_rule_M3_single_party_names_unchanged():
    """Names without " v. " behave as before: no reversal, never flagged as reversed.

    There is no second party to swap, so the old score must come out unchanged.
    """
    assert name_compare("In re Estate of Smith", "In re Estate of Smith") == (1.0, False)
    assert name_compare("In re Smith", "In re Jones")[1] is False


REVERSED_BRIEF = ("“The question is whether a landlord may terminate a lease after accepting rent.” "
                  "Benning v. Harlow, 412 Dun. Rep. 3d 218, 219.")


def test_rule_M3_reversed_name_end_to_end(tiny_db):
    """A correct citation with the parties swapped gives NAME_MATCH, not NAME_MISMATCH.

    The finding says "reversed" so the reader sees why; the code-only verdict stays
    VERIFIED (not a false -0.5 WRONG_NAME) and a confident judge VERIFIED is kept.
    """
    f = run_checks(item(tiny_db, REVERSED_BRIEF), tiny_db, "2020-01-01")
    name = [x for x in f if x.code.startswith("NAME_")]
    assert [x.code for x in name] == ["NAME_MATCH"] and "reversed" in name[0].detail
    assert code_verdict(f)[0] == "VERIFIED"
    assert decide(None, f, Judgement("VERIFIED", None, None, 0.95, ""))[0] == "VERIFIED"


def _quill_db():
    """A one-ruling database whose text has inner double quotes and an apostrophe."""
    from brief_auditor.casedb import CaseDB
    text = ("QUILL v. DANE\n*10 OPINION\n"
            'The trial court wrote that "the sum of five dollars per day is too vague to enforce," '
            "and we agree. The guarantor's duty is void, not voidable.\n")
    return CaseDB([{"case_id": "q", "case_name": "Quill v. Dane", "citations": ["1 Dun. 10"],
                    "court": "Supreme Court of Dunmore", "date_filed": "2019-01-01",
                    "text_status": "available", "text": text}])


def test_rule_M4_nested_single_quotes_match_exactly():
    """A quote-in-a-quote written in single marks matches a ruling that uses double marks.

    Legal style puts an inner quote in single marks inside the outer double marks. The
    ruling's own inner quote is in double marks, so the brief is faithful. Calling it
    QUOTE_ALTERED risks a false MISQUOTE (-0.5).
    """
    db = _quill_db()
    q = "The trial court wrote that 'the sum of five dollars per day is too vague to enforce,' and we agree."
    assert locate_quote(db, db.by_id["q"], q)[0] == "QUOTE_EXACT"


def test_rule_M4_ordinary_apostrophe_still_exact():
    """An ordinary apostrophe ("guarantor's") still matches word for word.

    Making quote marks interchangeable must not break the common apostrophe case.
    """
    db = _quill_db()
    assert locate_quote(db, db.by_id["q"], "The guarantor's duty is void, not voidable.")[0] == "QUOTE_EXACT"


def test_rule_M4_word_change_with_single_quotes_still_altered():
    """Single quotes do not hide a real word difference.

    "ten dollars" is not in the ruling, so the quote must stay QUOTE_ALTERED (or not
    found), never exact, even though the quote marks now match loosely.
    """
    db = _quill_db()
    q = "The trial court wrote that 'the sum of ten dollars per day is too vague to enforce,' and we agree."
    assert locate_quote(db, db.by_id["q"], q)[0] != "QUOTE_EXACT"


def test_rule_M4_void_voidable_boundary_still_holds():
    """The word boundary still stops "void" matching inside "voidable".

    Loose quote marks must not weaken the meaning-flip guard at the end of the quote.
    """
    db = _quill_db()
    assert locate_quote(db, db.by_id["q"], "The guarantor's duty is void, not void")[0] != "QUOTE_EXACT"


def _hint_db(later_text):
    """Old ruling Tolliver (2001) and a later ruling (2019) with `later_text`."""
    from brief_auditor.casedb import CaseDB
    rec = lambda i, n, c, d, t: {"case_id": i, "case_name": n, "citations": [c], "court": "Supreme Court of Dunmore",
                                 "date_filed": d, "text_status": "available", "text": t}
    return CaseDB([rec("old", "Tolliver v. Marsh", "295 Dun. Rep. 3d 60", "2001-05-01", "*60 The old holding."),
                   rec("new", "Harlow v. Benning", "412 Dun. Rep. 3d 218", "2019-03-11", later_text)])


def test_overrule_hint_is_a_non_blocking_finding():
    """A vague cue ("is overturned") gives OVERRULE_HINT for the judge, not an automatic OVERRULED.

    The hint must not be a hard error (assemble.HARD_ERRORS) and code_verdict must ignore it,
    like OVERRULED_OTHER_GROUNDS: a wrong FLAGGED costs 0.5, but a missed overruling costs 1,
    so the judge is told and decides.
    """
    from brief_auditor.assemble import HARD_ERRORS
    db = _hint_db("Tolliver v. Marsh is overturned.")
    it = item(db, "Tolliver v. Marsh, 295 Dun. Rep. 3d 60 (2001).")
    f = run_checks(it, db, "2020-01-01")
    assert "OVERRULE_HINT" in codes(f) and "OVERRULE_CANDIDATE" not in codes(f)
    assert "OVERRULE_HINT" not in HARD_ERRORS
    assert code_verdict(f)[1] != "OVERRULED"
    assert "OVERRULE_HINT" not in codes(run_checks(it, db, "2019-03-10"))


def test_strong_edge_still_gives_overrule_candidate_and_other_grounds_keeps_its_code():
    """Strong -> OVERRULE_CANDIDATE; "on other grounds" -> OVERRULED_OTHER_GROUNDS (also when the cue is weak)."""
    db = _hint_db("Tolliver v. Marsh is overruled.")
    it = item(db, "Tolliver v. Marsh, 295 Dun. Rep. 3d 60 (2001).")
    assert "OVERRULE_CANDIDATE" in codes(run_checks(it, db, "2020-01-01"))
    db = _hint_db("Tolliver v. Marsh is overturned on other grounds.")
    it = item(db, "Tolliver v. Marsh, 295 Dun. Rep. 3d 60 (2001).")
    c = codes(run_checks(it, db, "2020-01-01"))
    assert "OVERRULED_OTHER_GROUNDS" in c and "OVERRULE_HINT" not in c


def test_trailing_ellipsis_reports_cut_off_words(tiny_db):
    """A quote cut short with "…" matches word for word, but the cut-off words go to the judge
    and code alone never verifies it."""
    it = item(tiny_db, "“A contract signed under economic duress is …” Harlow v. Benning, 412 Dun. Rep. 3d 218, 221. ")
    f = run_checks(it, tiny_db, "2020-01-01")
    ell = [x for x in f if x.code == "QUOTE_ELLIPSIS"]
    assert ell and "voidable, not void" in ell[0].detail
    assert code_verdict(f)[0] != "VERIFIED"


def test_sentence_period_after_ellipsis_keeps_the_omission(tiny_db):
    rec = tiny_db.by_id["a"]
    for ending in ("…", "… .", ". . .", ". . . ."):
        code, _, _, detail = locate_quote(
            tiny_db, rec, f"A contract signed under economic duress is voidable {ending}", [221])
        assert code == "QUOTE_EXACT"
        assert "not void" in detail


def test_standalone_agency_abbreviations_match_only_their_agency():
    assert name_similarity("INS v. St. Cyr", "Immigration and Naturalization Service v. St. Cyr") == 1
    assert name_similarity("City of Arlington v. FCC", "City of Arlington v. Federal Communications Commission") == 1
    assert name_similarity("City of Arlington v. FTC", "City of Arlington v. Federal Communications Commission") == 0


def test_partial_overruling_goes_to_the_judge():
    """ "To the extent X held ..., it is overruled" / "insofar as": only one holding is overruled.

    A brief may rely on the part left in force (golden brief observation-duty), so code gives
    OVERRULED_IN_PART: not a hard error, not a code OVERRULED; the judge decides.
    """
    from brief_auditor.assemble import HARD_ERRORS
    for sent in ("To the extent Tolliver v. Marsh held that notice is optional, it is overruled.",
                 "We overrule Tolliver v. Marsh insofar as it held that notice is optional."):
        db = _hint_db(sent)
        # The brief relies on another point of the case (a lease must be in writing).
        it = item(db, "A residential lease must be in writing. Tolliver v. Marsh, 295 Dun. Rep. 3d 60 (2001).")
        c = codes(run_checks(it, db, "2020-01-01"))
        assert "OVERRULED_IN_PART" in c and "OVERRULE_CANDIDATE" not in c, sent
        assert code_verdict(run_checks(it, db, "2020-01-01"))[1] != "OVERRULED"
    assert "OVERRULED_IN_PART" not in HARD_ERRORS


def test_partial_overruling_of_the_holding_the_brief_relies_on_is_flagged():
    """When the brief talks about the overruled holding itself, code flags OVERRULED as before."""
    db = _hint_db("To the extent Tolliver v. Marsh held that notice is optional, it is overruled.")
    it = item(db, "Notice is optional for tenants. Tolliver v. Marsh, 295 Dun. Rep. 3d 60 (2001).")
    f = run_checks(it, db, "2020-01-01")
    assert "OVERRULE_CANDIDATE" in codes(f) and code_verdict(f)[1] == "OVERRULED"


def test_ellipsis_at_the_end_of_a_quote_reports_the_cut_words(tiny_db):
    """“... waives the right …” cuts the sentence short: the judge must see what was cut.

    Golden grocery-quotation: "a plaintiff must offer some evidence that the hazard existed …"
    drops "long enough that ...", which changes the rule. It used to be a plain QUOTE_EXACT.
    """
    rec = tiny_db.by_id["a"]
    code, _, _, detail = locate_quote(tiny_db, rec, "a landlord who accepts rent with knowledge of a breach waives the right …")
    assert code == "QUOTE_EXACT" and "end cut: to terminate the lease" in detail
    it = item(tiny_db, "“A landlord who accepts rent with knowledge of a breach waives the right …” "
                       "Harlow v. Benning, 412 Dun. Rep. 3d 218, 219.")
    f = run_checks(it, tiny_db, "2020-01-01")
    assert "QUOTE_ELLIPSIS" in codes(f) and code_verdict(f)[0] != "VERIFIED"


def test_ocr_capital_v_in_a_case_name_still_matches():
    """OCR can read the small-caps "v." of a scanned citation as "V."; the name still matches."""
    sc, _ = name_compare("Harlow V. Benning", "Harlow v. Benning")
    assert sc >= 0.8


def test_ellipsis_that_drops_a_limit_is_found():
    """An ellipsis that cuts off a condition or exception is reported (golden grocery-quotation:
    "…the hazard existed …" drops "long enough that …"); a harmless cut is not."""
    from brief_auditor.checks import drops_qualifier
    assert drops_qualifier("end cut: long enough that a reasonably attentive operator would have found it") == "enough"
    assert drops_qualifier("start cut: Unless the lease says otherwise,") == "unless"
    assert drops_qualifier("as the trial court found") is None              # middle: an aside
    assert drops_qualifier("end cut: for that breach") is None
    assert drops_qualifier("was not") == "not"                                # middle negation


def _concur_db():
    """A one-ruling database: a leading concurrence, the majority, then a concurrence."""
    from brief_auditor.casedb import CaseDB
    text = ("*218 Justice Roe, concurring in part.\nI would require written notice in every lease.\n"
            "OPINION\nWe hold that oral notice is enough to end a monthly tenancy.\n"
            "Justice Doe, concurring.\nA landlord must always give thirty days of notice.\n")
    return CaseDB([{"case_id": "c", "case_name": "Harlow v. Benning", "citations": ["412 Dun. Rep. 3d 218"],
                    "court": "Supreme Court of Dunmore", "date_filed": "2019-03-11",
                    "text_status": "available", "text": text}])


def test_concurrence_quoted_as_holding():
    """A quote from a concurrence, given as the court's rule, is a hard error.

    A concurrence is one judge's view; "the court held" + its words misstates the case.
    """
    db = _concur_db()
    it = item(db, "The court held that “A landlord must always give thirty days of notice.” "
                  "Harlow v. Benning, 412 Dun. Rep. 3d 218, 218.")
    f = run_checks(it, db, "2020-01-01")
    assert "IN_CONCURRENCE" in codes(f)


def test_concurrence_named_in_the_brief_is_fine():
    """The brief says the words are a concurrence ("(Doe, J., concurring)"): no finding."""
    db = _concur_db()
    it = item(db, "As one justice wrote, “A landlord must always give thirty days of notice.” "
                  "Harlow v. Benning, 412 Dun. Rep. 3d 218, 218 (Doe, J., concurring).")
    f = run_checks(it, db, "2020-01-01")
    assert "IN_CONCURRENCE" not in codes(f) and "IN_DISSENT" not in codes(f)


def test_majority_after_a_leading_concurrence_is_the_holding():
    """The majority comes after a concurrence heading: its words are the holding (no flag)."""
    db = _concur_db()
    it = item(db, "The court held that “oral notice is enough to end a monthly tenancy.” "
                  "Harlow v. Benning, 412 Dun. Rep. 3d 218, 218.")
    f = run_checks(it, db, "2020-01-01")
    assert "IN_CONCURRENCE" not in codes(f) and "IN_DISSENT" not in codes(f)


def _no_name_db():
    """A real-style record with an empty case_name; the caption holds the parties."""
    from brief_auditor.casedb import CaseDB
    text = ("656 F.2d 564\n    CARPET, LINOLEUM AND RESILIENT TILE LAYERS, LOCAL UNION NO. 419, Plaintiff-Appellant,\n"
            "v.\n    BROWN, Defendant-Appellee.\n\nThe union sued for the unpaid wages under the agreement.\n")
    return CaseDB([{"case_id": "n", "case_name": "", "citations": ["656 F.2d 564"],
                    "court": "Court of Appeals", "date_filed": "1981-08-01", "text_status": "available", "text": text}])


def test_empty_database_name_uses_the_caption():
    """No case_name in the record: the caption decides, never an empty-string compare.

    Before, every brief name compared with "" scored 0 and became WRONG_NAME (exam brief 32).
    """
    db = _no_name_db()
    ok = item(db, "The union may sue. Carpet, Linoleum & Resilient Tile Layers v. Brown, 656 F.2d 564, 566 (10th Cir. 1981).")
    assert "NAME_MATCH" in codes(run_checks(ok, db, "2021-12-31"))
    bad = item(db, "The union may sue. Smithers v. Galloway, 656 F.2d 564, 566 (10th Cir. 1981).")
    assert "NAME_MISMATCH" in codes(run_checks(bad, db, "2021-12-31"))


def test_no_page_marks_gives_page_unchecked_not_a_wrong_page():
    """A quote in a long ruling with no page marks: its page is unknown (PAGE_UNCHECKED).

    Before, the ruling looked one page long, so pin 222 was PIN_OUT_OF_RANGE, a hard
    error that turned a right citation into CANNOT_VERIFY (exam briefs 26-34). A pin far
    outside the ruling is still out of range.
    """
    from brief_auditor.casedb import CaseDB
    text = "HARLOW v. BENNING\n" + "Filler sentence about the facts of the case. " * 300 + \
        "We hold that a tenant who stays after notice owes the full rent. " + "More filler text here. " * 100
    db = CaseDB([{"case_id": "u", "case_name": "Harlow v. Benning", "citations": ["412 Dun. Rep. 3d 218"],
                  "court": "Supreme Court of Dunmore", "date_filed": "2019-03-11",
                  "text_status": "available", "text": text}])
    near = item(db, "“A tenant who stays after notice owes the full rent.” Harlow v. Benning, 412 Dun. Rep. 3d 218, 222.")
    c = codes(run_checks(near, db, "2020-01-01"))
    assert "PAGE_UNCHECKED" in c and not c & {"PIN_OUT_OF_RANGE", "PAGE_MISMATCH"}
    far = item(db, "“A tenant who stays after notice owes the full rent.” Harlow v. Benning, 412 Dun. Rep. 3d 218, 900.")
    assert "PIN_OUT_OF_RANGE" in codes(run_checks(far, db, "2020-01-01"))


def test_unavailable_record_stays_cannot_verify_even_with_another_name(tiny_db):
    """No ruling text: CANNOT_VERIFY (the contract's rule), even when the brief names another
    case. Flagging WRONG_NAME there did not help: exam brief 34 still failed with 986 F.2d
    1418 (no text) flagged WRONG_NAME, and there is no ruling text to give as evidence."""
    wrong = item(tiny_db, "See Waterhouse v. District of Columbia, 420 Dun. Rep. 3d 77 (Dun. 2020).")
    f = run_checks(wrong, tiny_db, "2021-12-31")
    assert "UNAVAILABLE" in codes(f) and "NAME_MISMATCH" in codes(f)
    assert decide(wrong, f, None)[0] == "CANNOT_VERIFY"
    assert decide(wrong, f, Judgement("FLAGGED", "WRONG_NAME", None, 0.95, ""))[0] == "CANNOT_VERIFY"
    assert code_verdict(f)[0] == "CANNOT_VERIFY"


# ---------------------------------------------------------------- exam briefs 26-32 (federal)
def _one(name, cites, text, cid="x"):
    from brief_auditor.casedb import CaseDB
    return CaseDB([{"case_id": cid, "case_name": name, "citations": cites, "court": "Supreme Court",
                    "date_filed": "1990-01-01", "text_status": "available", "text": text}])


def test_names_with_initials_curly_apostrophes_and_one_letter_typos():
    """Initials stand for the agency ("F.D.I.C."); "Dep’t" with a curly apostrophe is
    "department"; a one-letter difference in a long name ("Ziglar"/"Zigler") is a spelling
    of the same name. Each gave a false WRONG_NAME on an exam brief (31, 27, 32). A really
    different party still scores 0."""
    assert name_compare("Landry v. F.D.I.C.", "Landry v. Federal Deposit Insurance Corp.")[0] == 1.0
    assert name_compare("NLRB v. Smith", "National Labor Relations Board v. Smith")[0] == 1.0
    assert name_compare("Weisberg v. Dep’t of Justice", "Weisberg v. U.S. Department of Justice")[0] == 1.0
    assert name_compare("Rios v. Ziglar", "Rios v. Zigler")[0] == 1.0
    assert name_compare("Morrison v. Dep’t of Justice", "Weisberg v. U.S. Department of Justice")[0] == 0.0
    assert name_compare("United States v. Nosal", "State v. Carver")[0] == 0.0
    assert name_compare("F.T.C. v. Smith", "Federal Deposit Insurance Corp. v. Smith")[0] == 0.0


def test_one_changed_consonant_is_a_different_name():
    """A planted wrong name often changes one letter: "Florida v. Melton" for "Florida v.
    Mellon" (golden brief 20 expects WRONG_NAME). Only a vowel swapped for a vowel is a
    spelling variant ("Ziglar"/"Zigler"); a changed consonant is another name."""
    assert name_compare("Florida v. Melton", "Florida v. Mellon")[0] <= config.NAME_MISMATCH_MAX
    assert name_compare("Harlow v. Benning", "Harlow v. Henning")[0] <= config.NAME_MISMATCH_MAX
    assert name_compare("Rios v. Ziglar", "Rios v. Zigler")[0] == 1.0
    assert name_compare("Petersen v. Haines", "Peterson v. Haines")[0] == 1.0


def test_quote_without_internal_quote_marks_and_other_spelling_is_exact():
    """The brief drops the ruling's internal quote marks ("internal quotes omitted") and
    spells "requestor" for "requester": the same words, so QUOTE_EXACT, not a MISQUOTE
    (exam brief 27, Tax Analysts)."""
    db = _one("Tax Analysts v. Dep't", ["492 U.S. 136"],
              "*136 OPINION\nThe burden is on the agency to demonstrate, not the requester to disprove, that "
              "the materials sought are not “agency records” or have not been “improperly” "
              "“withheld.” More text follows here.\n")
    rec = db.lookup_cite("492 U.S. 136")
    q = ("The burden is on the agency to demonstrate, not the requestor to disprove, that the materials "
         "sought are not agency records or have not been improperly withheld.")
    assert locate_quote(db, rec, q)[0] == "QUOTE_EXACT"
    # A changed word is still altered.
    assert locate_quote(db, rec, q.replace("agency to demonstrate", "agency to suggest"))[0] == "QUOTE_ALTERED"


def test_fuzzy_quote_prefers_the_majority_copy_of_a_reprinted_passage():
    """A ruling printed twice (the second copy after the dissent heading): an equally good
    match in the court's opinion wins, so no false IN_DISSENT."""
    passage = "The burden is on the agency to demonstrate, not the requester to disprove, that it acted."
    text = ("*10 OPINION\n" + passage + "\nAffirmed.\nJUSTICE BLACKMUN, dissenting.\nI disagree.\n" + passage + "\n")
    db = _one("A v. B", ["1 U.S. 10"], text)
    rec = db.lookup_cite("1 U.S. 10")
    code, span, _, _ = locate_quote(db, rec, passage.replace("requester", "requestor"))
    assert code == "QUOTE_EXACT" and db.opinion_kind(rec, span[0]) == "majority"


def test_empty_brackets_in_the_ruling_do_not_block_a_match():
    """The ruling prints "knowing[] concealment" (a dropped comma); the brief quotes
    "knowing concealment" (exam brief 26, Cox v. Sears)."""
    db = _one("Cox v. Sears", ["647 A.2d 454"],
              "*17 OPINION\nThe Act reads \"any unconscionable commercial practice, deception, fraud, false pretense, "
              "or the knowing[] concealment, suppression, or omission of any material fact.\"\n")
    rec = db.lookup_cite("647 A.2d 454")
    q = "any unconscionable commercial practice, deception, fraud, . . . or the knowing concealment, suppression"
    assert locate_quote(db, rec, q)[0] == "QUOTE_EXACT"


def test_footnote_pin_is_not_a_wrong_page():
    """"142 n.3": the footnote's text is printed after the opinion, on another page mark.
    The page cannot be checked there, so PAGE_UNCHECKED, not PAGE_MISMATCH."""
    text = ("*140 OPINION\nFirst page text.[3]\n*141 Second page text here.\n*142 Third page.\n*150 Last page.\n"
            "[3] The burden is on the agency to demonstrate that the materials are records.\n")
    db = _one("Dep't of Justice v. Tax Analysts", ["492 U.S. 140"], text)
    brief = ("See Dep’t of Justice v. Tax Analysts, 492 U.S. 140, 142 n.3 (1989) (“The burden is on the "
             "agency to demonstrate that the materials are records.”).")
    it = item(db, brief)
    assert it.uses[0].pin_note
    c = codes(run_checks(it, db, "2021-12-31"))
    assert "PAGE_UNCHECKED" in c and "PAGE_MISMATCH" not in c
    plain = item(db, brief.replace(" n.3", ""))
    assert not plain.uses[0].pin_note and "PAGE_MISMATCH" in codes(run_checks(plain, db, "2021-12-31"))


def test_pin_without_quote_on_a_ruling_without_page_marks_is_unchecked():
    """No quote, a pin, and a long ruling with no page marks: nobody can check the page, so
    PAGE_UNCHECKED, and a model WRONG_PAGE is not trusted (exam brief 32, 747 F.2d 583)."""
    db = _one("Estate of Smith v. Heckler", ["747 F.2d 583"], "Opinion text without marks. " * 400)
    it = item(db, "See Estate of Smith v. Heckler, 747 F.2d 583, 591 (10th Cir. 1984).")
    f = run_checks(it, db, "2021-12-31")
    assert "PAGE_UNCHECKED" in codes(f)
    assert decide(it, f, Judgement("FLAGGED", "WRONG_PAGE", None, 0.9, ""))[0] == "CANNOT_VERIFY"


def test_clear_wrong_name_wins_over_an_unsure_model(tiny_db):
    """The record exists and has text, but the brief names another case. The model said
    CANNOT_VERIFY (it judged the holding); the name test needs no model: WRONG_NAME
    (exam brief 29, "United States v. Nosal" for State v. Carver)."""
    it = item(tiny_db, "See Tallis v. Ford, 96 Dun. App. 310 (2017).")
    f = run_checks(it, tiny_db, "2021-12-31")
    assert decide(it, f, Judgement("CANNOT_VERIFY", None, None, 0.5, ""))[:2] == ("FLAGGED", "WRONG_NAME")
    assert decide(it, f, Judgement("VERIFIED", None, None, 0.9, ""))[:2] == ("FLAGGED", "WRONG_NAME")


def test_ruling_brackets_left_out_by_the_brief_is_exact():
    """The ruling prints "give [Title IX] the scope"; the brief quotes it without the
    brackets. Same words, so QUOTE_EXACT. As QUOTE_ALTERED the model flagged a false
    MISQUOTE on exam brief 30 (North Haven, 456 U.S. 512), which had passed before."""
    db = _one("North Haven Bd. of Ed. v. Bell", ["456 U.S. 512"],
              "*521 OPINION\nThere is no doubt that \"if we are to give [Title IX] the scope that its origins "
              "dictate, we must accord it a sweep as broad as its language.\" More text.\n")
    rec = db.lookup_cite("456 U.S. 512")
    q = "if we are to give Title IX the scope that its origins dictate, we must accord it a sweep as broad as its language"
    assert locate_quote(db, rec, q)[0] == "QUOTE_EXACT"


def test_altered_quote_prefers_the_copy_on_the_pin_page():
    """A record that holds the opinion twice: an altered quote ties in both copies.

    The first copy has no page marks (it all counts as page 218); the second puts the passage
    on page 221. With pin 221 the match must be the second copy, so the page is not reported
    wrong (exam brief 28: Olmstead at 485 was reported "found on page 438").
    """
    from brief_auditor.casedb import CaseDB
    body = "Our Government is the potent, the omnipresent teacher of the whole people.\n"
    text = "*218 OPINION\n" + body + "More text.\n*219 More.\n*220 More.\n*221 " + body
    db = CaseDB([{"case_id": "a", "case_name": "Harlow v. Benning", "citations": ["412 Dun. Rep. 3d 218"],
                  "court": "Supreme Court of Dunmore", "date_filed": "2019-03-11",
                  "text_status": "available", "text": text}])
    rec = db.by_id["a"]
    code, span, _, _ = locate_quote(db, rec, "Our Government is the potent, the omnipotent teacher of the whole people.", [221])
    assert code == "QUOTE_ALTERED" and db.page_of(rec, span[0]) == 221


def test_british_double_l_is_not_a_change(tiny_db):
    """"imperilled" (ruling) and "imperiled" (brief) are one word, not an altered quote."""
    from brief_auditor.checks import _canon
    assert _canon("imperilled") == _canon("imperiled") == "imperiled"
    assert _canon("called") == "called" and _canon("filled") == "filled"
_TATE = ("We decide the question on the following ground. We overrule Pritchard v. Cedar River Management, "
         "407 Dun. Rep. 3d 800, on the point addressed here. A physically feasible use must also be "
         "reasonably probable before it can affect the valuation. We leave its separate rule concerning "
         "the scope of relief undisturbed.")


def _pritchard_db(later_text=_TATE):
    from brief_auditor.casedb import CaseDB
    rec = lambda i, n, c, d, t: {"case_id": i, "case_name": n, "citations": [c], "court": "Supreme Court of Dunmore",
                                 "date_filed": d, "text_status": "available", "text": t}
    return CaseDB([rec("old", "Pritchard v. Cedar River Management", "407 Dun. Rep. 3d 800", "2024-01-01", "*800 Old."),
                   rec("new", "Tate v. Juniper Lane Council", "408 Dun. Rep. 3d 75", "2025-09-09", later_text)])


def test_overruling_with_left_in_force_scope_on_another_point_goes_to_the_judge():
    db = _pritchard_db()
    it = item(db, "A landowner may seek remainder damages when the award separately identifies the land "
                  "actually taken. Pritchard v. Cedar River Management, 407 Dun. Rep. 3d 800 (2024).")
    f = run_checks(it, db, "2026-01-01")
    c = codes(f)
    assert "OVERRULED_IN_PART" in c and "OVERRULE_CANDIDATE" not in c
    assert code_verdict(f)[1] != "OVERRULED"
    detail = next(x.detail for x in f if x.code == "OVERRULED_IN_PART")
    # scope sentences reach the judge, within the cap
    assert "physically feasible" in detail and "undisturbed" in detail
    assert len(detail) <= config.OVERRULE_DETAIL_MAX
    # the parts are labelled, so "the point addressed here" is not read as the brief's point
    assert "THE OVERRULED POINT" in detail and "LEFT IN FORCE" in detail
    assert detail.index("physically feasible") < detail.index("LEFT IN FORCE") < detail.index("undisturbed")


def test_overruling_with_left_in_force_scope_on_the_overruled_point_is_flagged():
    db = _pritchard_db()
    it = item(db, "A physically feasible use must be reasonably probable before it can affect the valuation. "
                  "Pritchard v. Cedar River Management, 407 Dun. Rep. 3d 800 (2024).")
    f = run_checks(it, db, "2026-01-01")
    # a candidate the judge decides, not "in part": code alone does not flag on word overlap
    assert "OVERRULE_CANDIDATE" in codes(f) and "OVERRULED_IN_PART" not in codes(f)


def test_plain_one_sentence_overruling_is_unchanged():
    db = _pritchard_db("We overrule Pritchard v. Cedar River Management, 407 Dun. Rep. 3d 800.")
    it = item(db, "Remainder damages need a separate award. Pritchard v. Cedar River Management, 407 Dun. Rep. 3d 800 (2024).")
    f = run_checks(it, db, "2026-01-01")
    assert "OVERRULE_CANDIDATE" in codes(f)
    assert next(x.detail for x in f if x.code == "OVERRULE_CANDIDATE").startswith("decided 2025-09-09: We overrule")


def test_exact_quote_in_majority_and_in_dissent_is_not_in_dissent():
    """Words found both in a dissent-marked part and in the majority are the court's words.

    A record that holds the ruling twice can print a majority footnote after the first
    copy's dissent. The majority copy must win, or a right VERIFIED becomes IN_DISSENT.
    """
    from brief_auditor.casedb import CaseDB
    words = "We hold only that there is a triable issue of fact on intent."
    text = ("*218 OPINION\nThe facts are these.\nJUSTICE ORWIN, dissenting.\nI would reverse.\n"
            + words + "\nOPINION\n*219 " + words + "\n")
    db = CaseDB([{"case_id": "a", "case_name": "Harlow v. Benning", "citations": ["412 Dun. Rep. 3d 218"],
                  "court": "Supreme Court of Dunmore", "date_filed": "2019-03-11",
                  "text_status": "available", "text": text}])
    rec = db.by_id["a"]
    code, span, _, _ = locate_quote(db, rec, words)
    assert code == "QUOTE_EXACT" and db.opinion_kind(rec, span[0]) == "majority"


def test_dissent_quote_named_as_dissent_is_not_in_dissent(tiny_db):
    """A brief that quotes a dissent and says so is not misrepresenting the holding."""
    named = ("\"I would hold that acceptance of rent never waives a breach.\" Harlow v. Benning, "
             "412 Dun. Rep. 3d 218, 221 (Orwin, J., dissenting).")
    unnamed = ("\"I would hold that acceptance of rent never waives a breach.\" Harlow v. Benning, "
               "412 Dun. Rep. 3d 218, 221.")
    c_named = codes(run_checks(find_items(doc_of(named), tiny_db)[0], tiny_db, "2020-01-01"))
    c_unnamed = codes(run_checks(find_items(doc_of(unnamed), tiny_db)[0], tiny_db, "2020-01-01"))
    assert "IN_DISSENT" not in c_named and "IN_DISSENT" in c_unnamed


def test_names_sharing_only_generic_words_are_different_cases():
    """County / Water / Authority / Pump / Works match on both sides; the distinctive names do not."""
    db_name = "Ostrander County Water Authority v. Bellweather Pump Works"
    assert name_similarity("Arden County Water Authority v. Carrow Pump Works", db_name) <= config.NAME_PROVEN_WRONG_MAX
    assert name_similarity("Ostrander v. Bellweather Pump Works", db_name) >= config.NAME_MATCH_MIN
    assert name_similarity("Smith v. Board of Education", "Smith v. Board of Education of Topeka") >= config.NAME_MATCH_MIN


def test_consonant_change_is_another_name():
    """"Mellon" for "Melton" is another party; a vowel typo ("Zigler") is the same one."""
    assert name_similarity("Florida v. Melton", "Florida v. Mellon") < config.NAME_MATCH_MIN
    assert name_similarity("Ziglar v. Abbasi", "Zigler v. Abbasi") >= config.NAME_MATCH_MIN


def test_ellipsis_dropping_a_contrast_clause_drops_a_limit():
    """"The insurer bears the burden of proving … coverage." drops ", while the insured bears
    the burden of proving": the remaining words reverse the rule (real golden brief 17)."""
    from brief_auditor.checks import drops_qualifier
    assert drops_qualifier("that an exclusion applies, while the insured bears the burden of proving") == "while"
    assert drops_qualifier("in such a statute") is None


def test_overruling_that_names_its_rule_is_a_candidate_for_a_brief_on_that_rule():
    """"We overrule X, which required A." names the overruled point; unrelated sentences after it
    must not dilute the match, so a brief on A goes to the judge as a candidate, not "in part"
    (real golden brief 24, 340 Dun. Rep. 3d 12)."""
    db = _pritchard_db("We overrule Pritchard v. Cedar River Management, 407 Dun. Rep. 3d 800, which required a "
                       "showing of injury to every member. Rallis argues that the Council did not show actual "
                       "harm. The Council submitted declarations from two anglers.")
    it = item(db, "“Injury to some members does not confer standing on the association.” "
                  "Pritchard v. Cedar River Management, 407 Dun. Rep. 3d 800 (2024).")
    c = codes(run_checks(it, db, "2026-01-01"))
    assert "OVERRULE_CANDIDATE" in c and "OVERRULED_IN_PART" not in c


def test_a_compound_split_at_a_line_end_still_matches_the_ruling():
    """Extraction joins "single-" + "family" at a line end into "singlefamily" (it cannot tell
    a compound from a split word). A word the ruling only uses hyphenated is read with the
    hyphen, so a verbatim quote stays QUOTE_EXACT (exam brief 16, a false MISQUOTE)."""
    from brief_auditor.checks import _rejoin_line_hyphens
    norm = "a corner lot zoned for single-family use. the citation follows."
    assert _rejoin_line_hyphens("zoned for singlefamily use", norm) == "zoned for single-family use"
    # A word the ruling itself prints unhyphenated, or a real change, is left as it is.
    assert _rejoin_line_hyphens("the citation follows", norm) == "the citation follows"
    assert _rejoin_line_hyphens("zoned for multifamily use", norm) == "zoned for multifamily use"


def test_a_quote_that_matches_only_with_a_rejoined_hyphen_is_marked():
    """The rejoined hyphen is a guess: the brief may print "single-family" (broken at the line
    end) or "singlefamily" (a planted change). The quote is still located (QUOTE_EXACT), but
    QUOTE_LINEBREAK_HYPHEN says its exactness rests on that guess (exam brief 16: MISQUOTE in
    two runs and VERIFIED in the next; the leaderboard counted one of them wrong)."""
    from brief_auditor.casedb import CaseDB
    db = CaseDB([{"case_id": "g", "case_name": "Greywater Holdings v. City of Ashby",
                  "citations": ["392 Dun. Rep. 3d 204"], "court": "Dun. Ct. App.", "date_filed": "2012-01-01",
                  "text_status": "available",
                  "text": "Greywater Holdings v. City of Ashby\nThe record showed that a single-family home on "
                          "the lot could sell for $310,000, a fair return."}])
    joined = item(db, "As the court explained, “a singlefamily home on the lot could sell for $310,000.” "
                      "Greywater Holdings v. City of Ashby, 392 Dun. Rep. 3d 204 (2012).")
    c = codes(run_checks(joined, db, "2026-01-01"))
    assert "QUOTE_EXACT" in c and "QUOTE_LINEBREAK_HYPHEN" in c
    printed = item(db, "As the court explained, “a single-family home on the lot could sell for $310,000.” "
                       "Greywater Holdings v. City of Ashby, 392 Dun. Rep. 3d 204 (2012).")
    c = codes(run_checks(printed, db, "2026-01-01"))
    assert "QUOTE_EXACT" in c and "QUOTE_LINEBREAK_HYPHEN" not in c
