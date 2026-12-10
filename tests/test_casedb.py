"""Tests for the case database index (app/agent/brief_auditor/casedb.py).

casedb.py loads cases.jsonl once and builds what the code checks need: an index by EVERY
citation of a ruling (so a parallel citation finds the same record), a page map from the
`*219` page marks, where the dissent starts, and a list of overrulings with their dates.

Why these tests matter:
- A lookup that misses a real case would give a false FABRICATED_CASE (a false alarm, -0.5).
- A wrong page map would give false WRONG_PAGE flags or a wrong VERIFIED (-1).
- The overrule list must respect `as_of`: a ruling overruled AFTER the as_of date is still
  good law for that brief (hidden trap 13).
"""
from brief_auditor.casedb import norm_reporter, parse_cite


def test_norm_reporter():
    """The same reporter written with other spaces, dots or letter case gives one key.

    Briefs and the database do not always write "Dun. Rep. 3d" the same way, and a miss
    here would turn a real case into a false FABRICATED_CASE.
    """
    assert norm_reporter("Dun. Rep. 3d") == norm_reporter("Dun.Rep.3d") == norm_reporter("DUN. REP. 3D")


def test_parse_cite():
    """A citation string splits into (volume, reporter, first page); other text gives None.

    This is the base of every lookup, so plain words must never look like a citation.
    """
    assert parse_cite("412 Dun. Rep. 3d 218") == (412, "Dun. Rep. 3d", 218)
    assert parse_cite("not a cite") is None


def test_lookup_and_parallel(tiny_db):
    """The main citation and the parallel citation both find ruling "a"; an unknown one finds None.

    A parallel citation is the same ruling (same item), and a citation with no record is how
    code decides FABRICATED_CASE.
    """
    assert tiny_db.lookup(412, "Dun.Rep.3d", 218)["case_id"] == "a"
    assert tiny_db.lookup_cite("112 Dun. App. 119")["case_id"] == "a"
    assert tiny_db.lookup(358, "Dun.", 42) is None


def test_pages(tiny_db):
    """The page map reads the *218..*221 marks and tells which page a text position is on.

    The WRONG_PAGE check compares this page with the brief's pin page, so it must be exact,
    also for text after a mark in the middle of a sentence (*220).
    """
    rec = tiny_db.by_id["a"]
    assert tiny_db.page_range(rec) == (218, 221)
    off = rec["text"].index("The tenant")
    assert tiny_db.page_of(rec, off) == 218
    assert tiny_db.page_of(rec, rec["text"].index("that breach")) == 220


def test_dissent(tiny_db):
    """The dissent starts at the "JUSTICE ORWIN, dissenting." heading.

    A quote from after this point is the dissent, not the holding, so a brief that calls it
    "the court held" is MISREPRESENTED_HOLDING.
    """
    rec = tiny_db.by_id["a"]
    assert tiny_db.dissent_start(rec) == rec["text"].index("JUSTICE ORWIN")


def test_overrule_as_of(tiny_db):
    """Ruling "a" is overruled by "b" (filed 2025-02-14) only when as_of is on or after that date.

    With as_of 2025-01-01 there is no overruling yet; with 2025-06-30 there is one, and it is
    not "on other grounds". Hidden trap 13: as_of changes for every brief.
    """
    assert tiny_db.overrule_candidates("a", "2025-01-01") == []
    c = tiny_db.overrule_candidates("a", "2025-06-30")
    assert c and c[0]["by_case_id"] == "b" and not c[0]["other_grounds"]


def test_synthetic_relations(syn_db, relations):
    """On the full synthetic database, our code finds exactly the planted truth.

    It checks three things against relations.json: every overruling (also "on other
    grounds"), every ruling with a dissent, and the first and last page of every ruling with
    text. Nothing may be missed and nothing extra may be found.
    """
    got = {(k, e["by_case_id"], e["other_grounds"]) for k, v in syn_db.overrule_map.items() for e in v}
    want = {(o["overruled"], o["by"], o["other_grounds"]) for o in relations["overrules"] + relations["other_grounds"]}
    assert got == want
    ds = {r["case_id"] for r in syn_db.records if syn_db.dissent_start(r) is not None}
    assert ds == set(relations["dissents"])
    for r in syn_db.records:
        # rulings with text_status "unavailable" have no text and so no page marks
        if r["text"]:
            p = relations["pages"][r["case_id"]]
            assert syn_db.page_range(r) == (p["first"], p["last"])


def _db_with_text(text):
    """Build a one-ruling CaseDB (first page 218) around `text`, to test its page map."""
    from brief_auditor.casedb import CaseDB
    return CaseDB([{"case_id": "x", "case_name": "Harlow v. Benning", "citations": ["412 Dun. Rep. 3d 218"],
                    "court": "Supreme Court of Dunmore", "date_filed": "2019-03-11",
                    "text_status": "available", "text": text}])


def _pages(text):
    """Return only the page numbers of the page map built from `text`."""
    db = _db_with_text(text)
    return [n for n, _ in db.page_map(db.records[0])]


def test_rule_M8_stray_star_before_real_pages():
    """A footnote star "*225" before the real *219 must not hide pages 219-221.

    Taking *225 first would drop 219, 220 and 221 and a quote there could get a false WRONG_PAGE.
    """
    assert _pages("*218 A text *225 note *219 B text *220 C text *221 D text") == [218, 219, 220, 221]


def test_rule_M8_stray_star_after_real_pages():
    """A stray "*225" after *220 and before *221 must drop out, not replace page 221.

    The real chain 219, 220, 221 and the chain with the star have the same number of pages;
    the one with the smaller total jump (the real one) must win.
    """
    assert _pages("*218 A *219 B *220 C *225 note *221 D") == [218, 219, 220, 221]


def test_rule_M8_stray_star_between_real_pages():
    """A stray "*224" between *219 and *220 must be ignored.

    Otherwise page 220 is lost and its text is credited to the wrong page.
    """
    assert _pages("*218 A *219 B *224 note *220 C *221 D") == [218, 219, 220, 221]


def test_rule_M8_big_stray_before_real_pages():
    """A bigger in-range star "*230" placed before the real pages must not win.

    It is still within one step of 218, so a greedy filter takes it and loses 219-221.
    """
    assert _pages("*218 A text *230 note *219 B *220 C *221 D") == [218, 219, 220, 221]


def test_rule_M8_missing_marker_still_accepted():
    """If a real marker is missing (218 then 220), 220 is still accepted.

    Text extraction can lose a marker; losing the next real pages as well would be worse.
    """
    assert _pages("*218 A text *220 B text *221 C text") == [218, 220, 221]


def test_rule_M8_footnote_stars_ignored():
    """Footnote stars like *1, *4 and *500 are outside the page range or step and are ignored.

    They must never create a page 1 or page 500 in the map.
    """
    assert _pages("*218 A *1 note *219 B *4 note *220 C *500 note") == [218, 219, 220]


def test_rule_M8_plain_ruling_unchanged():
    """A well-formed ruling with consecutive markers keeps its page map and offsets.

    The new rule must not change the normal case.
    """
    text = "*218 A *219 B *220 C"
    db = _db_with_text(text)
    assert db.page_map(db.records[0]) == [(218, 0), (219, text.index("*219")), (220, text.index("*220"))]


def test_rule_M8_marker_chain_unit():
    """_marker_chain keeps the longest chain, then the smallest total jump, within max_step.

    This pins the rule itself, apart from the text parsing around it.
    """
    from brief_auditor.casedb import _marker_chain
    cands = [(225, 10), (219, 20), (220, 30), (221, 40)]
    assert _marker_chain(218, cands, 25) == [(219, 20), (220, 30), (221, 40)]
    assert _marker_chain(218, [(219, 1), (220, 2), (225, 3), (221, 4)], 25) == [(219, 1), (220, 2), (221, 4)]
    assert _marker_chain(218, [(250, 1)], 25) == []        # too big a step from the first page
    assert _marker_chain(218, [(220, 1)], 25) == [(220, 1)]  # a missing marker is fine
    assert _marker_chain(218, [], 25) == []


def _overrule_db(later_text):
    """Return a CaseDB with an old ruling (Tolliver) and a later ruling with `later_text`."""
    from brief_auditor.casedb import CaseDB
    return CaseDB([
        {"case_id": "old", "case_name": "Tolliver v. Marsh", "citations": ["295 Dun. Rep. 3d 60"],
         "court": "Supreme Court of Dunmore", "date_filed": "2001-05-01",
         "text_status": "available", "text": "*60 The old holding."},
        {"case_id": "new", "case_name": "Harlow v. Benning", "citations": ["412 Dun. Rep. 3d 218"],
         "court": "Supreme Court of Dunmore", "date_filed": "2019-03-11",
         "text_status": "available", "text": later_text}])


def test_rule_M7_party_request_makes_no_edge():
    """"Lund asks us to overrule Tolliver ... we do not reach it" is a request, not an overruling.

    A false edge would give a correct citation OVERRULE_CANDIDATE (blocks VERIFIED) or a
    false OVERRULED flag (-0.5).
    """
    db = _overrule_db("Lund asks us to overrule Tolliver v. Marsh, 295 Dun. Rep. 3d 60, "
                      "but the question was not raised below and we do not reach it.")
    assert db.overrule_map == {}


def test_rule_M7_ask_and_overrule_keeps_edge():
    """"The State asks us to overrule Tolliver, and we agree: Tolliver is overruled." still overrules.

    The word "overruled" is left after the asking part is removed, so the real overruling
    must not be lost.
    """
    db = _overrule_db("The State asks us to overrule Tolliver v. Marsh, 295 Dun. Rep. 3d 60, "
                      "and we agree: Tolliver v. Marsh is overruled.")
    assert [e["by_case_id"] for e in db.overrule_map.get("old", [])] == ["new"]


def test_rule_M7_request_granted_in_the_same_sentence_keeps_edge():
    """"The State asks us to overrule X, and we agree." is an overruling: the court grants it.

    Dropping it would be the costly error: the cited case would look like good law, so a
    brief could get a wrong VERIFIED (-1 point), worse than the false flag this rule avoids.
    """
    db = _overrule_db("The State asks us to overrule Tolliver v. Marsh, 295 Dun. Rep. 3d 60, and we agree.")
    assert [e["by_case_id"] for e in db.overrule_map.get("old", [])] == ["new"]
    db = _overrule_db("Lund argues that Tolliver v. Marsh, 295 Dun. Rep. 3d 60, should be overruled, and we agree.")
    assert [e["by_case_id"] for e in db.overrule_map.get("old", [])] == ["new"]


def test_rule_M7_request_granted_in_the_next_sentence_keeps_edge():
    """"Lund urges us to overrule X. We accept that invitation." is an overruling too."""
    db = _overrule_db("Lund urges us to overrule Tolliver v. Marsh, 295 Dun. Rep. 3d 60. We accept that invitation.")
    assert [e["by_case_id"] for e in db.overrule_map.get("old", [])] == ["new"]


def test_rule_M7_declined_request_stays_no_edge_even_if_we_agree_elsewhere():
    """A decline wins: "...asks us to overrule X, but we decline. We agree with the lower court." is no overruling."""
    db = _overrule_db("Lund asks us to overrule Tolliver v. Marsh, 295 Dun. Rep. 3d 60, but we decline. "
                      "We agree with the lower court on the facts.")
    assert db.overrule_map == {}


def test_rule_M7_urges_need_not_reach_makes_no_edge():
    """"Lund urges that Tolliver be overruled; we need not reach that" is only an argument."""
    db = _overrule_db("Lund urges that Tolliver v. Marsh, 295 Dun. Rep. 3d 60, be overruled. "
                      "We need not reach that argument.")
    assert db.overrule_map == {}


def test_rule_M7_old_cases_still_behave():
    """A plain overruling and "on other grounds" make edges; "decline to overrule" makes none.

    The request rule must not change these existing results.
    """
    plain = _overrule_db("Tolliver v. Marsh, 295 Dun. Rep. 3d 60, is overruled.")
    assert [e["other_grounds"] for e in plain.overrule_map["old"]] == [False]
    og = _overrule_db("Tolliver v. Marsh, 295 Dun. Rep. 3d 60, is overruled on other grounds.")
    assert [e["other_grounds"] for e in og.overrule_map["old"]] == [True]
    decline = _overrule_db("We decline to overrule Tolliver v. Marsh, 295 Dun. Rep. 3d 60.")
    assert decline.overrule_map == {}


# ------------------------------------------------------------------ phrasing coverage + index
def _rec(case_id, name, cite, date, text="*1 Text."):
    """One small ruling record for the overrule tests below."""
    return {"case_id": case_id, "case_name": name, "citations": [cite], "court": "Supreme Court of Dunmore",
            "date_filed": date, "text_status": "available", "text": text}


def _phrase_db(later_text, extra=()):
    """A DB with old Tolliver (2001), a mid ruling Vance (2010), `extra` records, and a later ruling (2019)."""
    from brief_auditor.casedb import CaseDB
    return CaseDB([
        _rec("old", "Tolliver v. Marsh", "295 Dun. Rep. 3d 60", "2001-05-01", "*60 The old holding."),
        _rec("vance", "Vance v. Pryor", "440 Dun. Rep. 3d 3", "2010-01-01"),
        *extra,
        _rec("new", "Harlow v. Benning", "412 Dun. Rep. 3d 218", "2019-03-11", later_text)])


def _edges(db, cid="old"):
    """The (overruler id, weak) pairs of the edges against `cid`."""
    return [(e["by_case_id"], e["weak"]) for e in db.overrule_map.get(cid, [])]


def test_rule_M7_missed_phrasings_are_found_with_the_right_tier():
    """Each wording a judge might use finds the older ruling, strong or weak as the contract-meaning needs.

    A missed overruling means the judge is never told, so a wrong VERIFIED (-1 point). Strong
    cues become OVERRULE_CANDIDATE, vaguer ones only a hint.
    """
    strong = ["We overrule Tolliver.", "We recede from Tolliver v. Marsh.",
              "Tolliver v. Marsh is not good law.", "Tolliver v. Marsh is no longer binding.",
              "Tolliver v. Marsh, 295 Dun. Rep. 3d 60, is hereby overruled."]
    weak = ["Tolliver v. Marsh is overturned.", "Tolliver v. Marsh is no longer controlling.",
            "We abandon the rule of Tolliver v. Marsh.", "We now disavow Tolliver v. Marsh.",
            "Tolliver v. Marsh was wrongly decided and is hereby reversed."]
    for t in strong:
        assert _edges(_phrase_db(t)) == [("new", False)], t
    for t in weak:
        assert _edges(_phrase_db(t)) == [("new", True)], t


def test_rule_M7_short_name_found_but_ambiguous_short_name_is_not():
    """"We overrule Tolliver." resolves only while "Tolliver" is the first party of ONE ruling.

    Two rulings with the same first party make the short name ambiguous: guessing one would
    mark the wrong case (false OVERRULED, -0.5), so nothing is matched.
    """
    assert _edges(_phrase_db("We overrule Tolliver.")) == [("new", False)]
    other = _rec("old2", "Tolliver v. Quinn", "296 Dun. Rep. 3d 10", "2002-01-01")
    assert _phrase_db("We overrule Tolliver.", extra=[other]).overrule_map == {}


def test_rule_M7_generic_short_name_matches_nothing():
    """"We overrule State." must not mark "State v. Hale": a generic word names no case."""
    generic = _rec("st", "State v. Hale", "300 Dun. Rep. 3d 5", "2003-01-01")
    db = _phrase_db("We overrule State.", extra=[generic])
    assert db.overrule_map == {}


def test_rule_M7_overruler_is_not_marked():
    """"In Vance v. Pryor, ..., we overruled Tolliver v. Marsh" marks Tolliver, not Vance.

    Vance is older than the later ruling, so the date rule cannot save it; only the voice
    (active: the target comes AFTER the cue) does. Marking Vance would be a false OVERRULED.
    """
    db = _phrase_db("In Vance v. Pryor, 440 Dun. Rep. 3d 3, we overruled Tolliver v. Marsh.")
    assert "vance" not in db.overrule_map and _edges(db) == [("new", False)]
    db = _phrase_db("In Vance v. Pryor, 440 Dun. Rep. 3d 3, we overruled Tolliver.")
    assert "vance" not in db.overrule_map and _edges(db) == [("new", False)]


def test_rule_M7_passive_voice_takes_the_case_before_the_cue():
    """"Tolliver v. Marsh is overruled by Vance v. Pryor" marks Tolliver only (passive: the target is BEFORE)."""
    db = _phrase_db("Tolliver v. Marsh is overruled to the extent Vance v. Pryor, 440 Dun. Rep. 3d 3, relied on it.")
    assert "vance" not in db.overrule_map and _edges(db) == [("new", False)]


def test_rule_M7_reference_after_the_cue_reads_the_case_named_before_it():
    """"We held in Tolliver v. Marsh ... and today we overrule that holding." overrules Tolliver.

    After an active cue the case is normally named AFTER it. When the object is only a
    reference ("that holding", "it"), the case is the one named earlier. Reading just the
    text after the cue lost these overrulings (a wrong VERIFIED later), which an earlier
    version of the code found.
    """
    one_sentence = ("We held in Tolliver v. Marsh, 295 Dun. Rep. 3d 60, that the guarantor is released, "
                    "and today we overrule that holding.")
    splitter_quirk = "In Tolliver v. Marsh, 295 Dun. Rep. 3d 60, we held X. We now overrule that holding."
    two_sentences = "In Tolliver v. Marsh, 295 Dun. Rep. 3d 60, we held waiver. We now overrule that holding."
    for text in (one_sentence, splitter_quirk, two_sentences):
        assert _edges(_phrase_db(text)) == [("new", False)], text


def test_rule_M7_reference_after_the_cue_does_not_mark_the_overruler():
    """A named case AFTER the cue still wins: "In Vance ... we overruled Tolliver" marks Tolliver only."""
    db = _phrase_db("In Vance v. Pryor, 440 Dun. Rep. 3d 3, we overruled Tolliver v. Marsh, 295 Dun. Rep. 3d 60.")
    assert "vance" not in db.overrule_map and _edges(db) == [("new", False)]


def test_rule_M7_past_tense_about_a_case_result_makes_no_edge():
    """"In Tolliver v. Marsh we overturned the court of appeals' judgment" is a result, not an overruling.

    A false edge would give a correct citation a hint (and, for strong cues, a block on VERIFIED).
    """
    for t in ["In Tolliver v. Marsh we overturned the court of appeals' judgment.",
              "In Tolliver v. Marsh we abandoned that argument."]:
        assert _phrase_db(t).overrule_map == {}, t


def test_rule_M7_weak_cue_obeys_the_date_rule_and_the_request_guard():
    """A weak cue still needs the target to be OLDER, and a party's request still makes no edge."""
    from brief_auditor.casedb import CaseDB
    db = CaseDB([_rec("old", "Tolliver v. Marsh", "295 Dun. Rep. 3d 60", "2020-01-01"),
                 _rec("new", "Harlow v. Benning", "412 Dun. Rep. 3d 218", "2019-03-11",
                      "Tolliver v. Marsh is overturned.")])
    assert db.overrule_map == {}
    asked = _phrase_db("Lund asks us to abandon Tolliver v. Marsh, but we do not reach it.")
    assert asked.overrule_map == {}


def test_overruled_index_is_sorted_and_the_same_object_as_overrule_map():
    """The index keeps every edge sorted by date, so "as of" is a binary search; overrule_map is the same object."""
    from brief_auditor.casedb import CaseDB
    db = CaseDB([_rec("old", "Tolliver v. Marsh", "295 Dun. Rep. 3d 60", "2001-01-01"),
                 _rec("b", "Bee v. Cee", "1 Dun. 1", "2015-01-01", "Tolliver v. Marsh is overruled."),
                 _rec("a", "Aye v. Dee", "2 Dun. 1", "2010-01-01", "Tolliver v. Marsh is overruled."),
                 _rec("c", "Cee v. Eee", "3 Dun. 1", "2020-01-01", "Tolliver v. Marsh is overturned.")])
    assert db.overruled_index is db.overrule_map
    assert [e["by_date"] for e in db.overruled_index["old"]] == ["2010-01-01", "2015-01-01", "2020-01-01"]
    for key in ("by_case_id", "by_date", "sentence_start", "sentence_end", "phrase", "other_grounds", "weak"):
        assert key in db.overruled_index["old"][0]


def test_overruled_as_of_boundaries_are_inclusive():
    """An overruling on the as_of day counts; one day earlier does not (contract: "on or before")."""
    db = _phrase_db("Tolliver v. Marsh is overruled.")
    assert db.overruled_as_of("old", "2019-03-10") == []
    assert [e["by_case_id"] for e in db.overruled_as_of("old", "2019-03-11")] == ["new"]
    assert [e["by_case_id"] for e in db.overruled_as_of("old", "2030-01-01")] == ["new"]
    assert db.overruled_as_of("nope", "2030-01-01") == []
    assert db.overrule_candidates("old", "2019-03-11") == db.overruled_as_of("old", "2019-03-11")


def test_is_overruled_only_for_a_strong_edge_that_is_not_other_grounds():
    """The one-call check: strong and not "other grounds", on or before as_of; hints never count."""
    strong = _phrase_db("Tolliver v. Marsh is overruled.")
    assert strong.is_overruled("old", "2019-03-11") and not strong.is_overruled("old", "2019-03-10")
    assert not strong.is_overruled("vance", "2030-01-01")
    assert not _phrase_db("Tolliver v. Marsh is overruled on other grounds.").is_overruled("old", "2030-01-01")
    assert not _phrase_db("Tolliver v. Marsh is overturned.").is_overruled("old", "2030-01-01")


def test_overrule_report_shape_and_order():
    """One readable row per edge, sorted by date, with the sentence cut to 160 characters."""
    from brief_auditor.casedb import CaseDB
    long_tail = " and " + "very " * 60 + "long"
    db = CaseDB([_rec("old", "Tolliver v. Marsh", "295 Dun. Rep. 3d 60", "2001-01-01"),
                 _rec("b", "Bee v. Cee", "1 Dun. 1", "2015-01-01", "Tolliver v. Marsh is overturned."),
                 _rec("a", "Aye v. Dee", "2 Dun. 1", "2010-01-01", "Tolliver v. Marsh is overruled" + long_tail + ".")])
    rows = db.overrule_report()
    assert [r["date"] for r in rows] == ["2010-01-01", "2015-01-01"]
    r = rows[0]
    assert (r["overruled_case_id"], r["overruled_name"], r["overruled_citations"]) == \
        ("old", "Tolliver v. Marsh", ["295 Dun. Rep. 3d 60"])
    assert (r["by_case_id"], r["by_name"], r["tier"], r["other_grounds"]) == ("a", "Aye v. Dee", "strong", False)
    assert len(r["sentence"]) <= 160 and rows[1]["tier"] == "weak"


def test_overrule_index_is_built_once_and_logged_with_counts_only(monkeypatch, caplog):
    """The index is built once per database, never per request, and the log line has counts, no text.

    Rebuilding per request would cost time on every brief (Speed); a log line with ruling
    text could leak case content.
    """
    import logging
    from brief_auditor import casedb
    calls = []
    real = casedb.build_overrule_map
    monkeypatch.setattr(casedb, "build_overrule_map", lambda db: calls.append(1) or real(db))
    with caplog.at_level(logging.INFO, logger=casedb.log.name):
        db = _phrase_db("Tolliver v. Marsh is overruled. Vance v. Pryor is overturned.")
    assert calls == [1]
    for _ in range(5):
        db.overruled_as_of("old", "2030-01-01"), db.is_overruled("old", "2030-01-01")
    assert calls == [1]
    msgs = [r.getMessage() for r in caplog.records if "overrule index" in r.getMessage()]
    assert msgs == ["overrule index: 2 overruled rulings, 2 edges (1 weak, 0 on other grounds)"]


# A ruling that starts with a separate opinion, then the majority, then a concurrence and
# a dissent (the shape of 880 A.2d 536).
_SEPARATE_FIRST = ("*218 Justice Roe, concurring in part and dissenting in part.\n"
                   "I join most of the majority but would not remand.\n"
                   "OPINION\n"
                   "We hold that acceptance of rent does not waive a breach.\n"
                   "Justice Eakin joins this concurring and dissenting opinion.\n"
                   "Justice Doe, concurring.\n"
                   "In my view the duty is strict in every case.\n"
                   "JUSTICE ORWIN, dissenting.\n"
                   "I would hold that rent waives the breach.\n")


def test_opinion_spans_separate_opinion_before_the_majority():
    """The majority after a leading concurrence is the court's opinion, not a separate one.

    Before, everything after the first heading was marked, so a quote from the majority of
    880 A.2d 536 (which starts with a concurrence) would have looked like a concurrence. A
    caption line ("Justice Eakin joins this concurring ... opinion") is not a heading.
    """
    db = _db_with_text(_SEPARATE_FIRST)
    rec = db.records[0]
    kind = lambda s: db.opinion_kind(rec, rec["text"].index(s))
    assert kind("I join most") == "concurrence"
    assert kind("We hold that") == "majority"
    assert kind("Justice Eakin joins") == "majority"
    assert kind("In my view") == "concurrence"
    assert kind("I would hold") == "dissent"
    assert [k for _, _, k in db.opinion_spans(rec)] == ["concurrence", "concurrence", "dissent"]
    assert db.dissent_start(rec) == rec["text"].index("JUSTICE ORWIN")


def test_opinion_spans_ruling_printed_twice():
    """A record with two copies of the ruling: the second copy's majority is not dissent.

    Ten records hold a reporter copy and then the slip opinion; the old "everything after
    the first dissent" rule marked the second majority as dissent.
    """
    text = ("*218 OPINION\nWe hold that the lease is void.\nJUSTICE ORWIN, dissenting.\nI disagree.\n"
            "PER CURIAM.\nWe hold that the lease is void, again.\n"
            "Justice Kagan delivered the opinion of the Court.\nThird copy of the holding.\n")
    db = _db_with_text(text)
    rec = db.records[0]
    assert db.opinion_kind(rec, text.index("I disagree")) == "dissent"
    assert db.opinion_kind(rec, text.index("void, again")) == "majority"
    assert db.opinion_kind(rec, text.index("Third copy")) == "majority"


def test_page_marks_of_a_parallel_reporter():
    """Marks that count the parallel reporter's pages are read against that reporter.

    647 A.2d 454 is marked with the pages of 138 N.J. 2 (*6, *7 ...). Read against A.2d,
    every mark was dropped and a right pin looked out of range (a false hard error).
    """
    from brief_auditor.casedb import CaseDB
    text = "COX v. SEARS\n" + "".join(f"*{n} Page {n} text of the ruling. " for n in range(6, 12))
    db = CaseDB([{"case_id": "x", "case_name": "Cox v. Sears", "citations": ["647 A.2d 454", "138 N.J. 2"],
                  "court": "Supreme Court of New Jersey", "date_filed": "1994-09-15",
                  "text_status": "available", "text": text}])
    rec = db.records[0]
    assert db.marker_cite(rec) == "138 N.J. 2"
    assert db.is_primary_reporter(rec, "N.J.") and not db.is_primary_reporter(rec, "A.2d")
    assert db.page_range(rec) == (2, 11) and db.pages_known(rec)


def test_long_ruling_without_marks_has_unknown_pages():
    """No page marks in a long real ruling: pages are unknown and the range is a generous guess."""
    db = _db_with_text("A long ruling with no page marks. " * 400)
    rec = db.records[0]
    assert not db.pages_known(rec)
    lo, hi = db.page_range(rec)
    assert lo == 218 and hi > 218 + 5


_TATE = ("We decide the question on the following ground. We overrule Pritchard v. Cedar River Management, "
         "407 Dun. Rep. 3d 800, on the point addressed here. A physically feasible use must also be "
         "reasonably probable before it can affect the valuation. We leave its separate rule concerning "
         "the scope of relief undisturbed.")


def _scope_db(later_text):
    from brief_auditor.casedb import CaseDB
    return CaseDB([_rec("old", "Pritchard v. Cedar River Management", "407 Dun. Rep. 3d 800", "2024-01-01"),
                   _rec("new", "Tate v. Juniper Lane Council", "408 Dun. Rep. 3d 75", "2025-09-09", later_text)])


def test_overrule_edge_keeps_scope_sentences_and_left_in_force():
    """"... on the point addressed here" + "left undisturbed": partial, scope text after the evidence sentence."""
    db = _scope_db(_TATE)
    (e,) = db.overruled_index["old"]
    assert e["left_in_force"] is True and e["partial"] is True
    assert e["scope_end"] > e["sentence_end"]
    assert _TATE[e["sentence_start"]:e["sentence_end"]].startswith("We overrule Pritchard")
    assert _TATE[e["sentence_start"]:e["sentence_end"]].endswith("addressed here.")
    assert _TATE[:e["scope_end"]].endswith("undisturbed.")


def test_plain_one_sentence_overruling_has_no_scope():
    db = _scope_db("We overrule Pritchard v. Cedar River Management, 407 Dun. Rep. 3d 800.")
    (e,) = db.overruled_index["old"]
    assert e["left_in_force"] is False and e["partial"] is False
    assert e["scope_end"] == e["sentence_end"]


def test_ordinary_text_after_an_overruling_is_not_left_in_force():
    db = _scope_db("We overrule Pritchard v. Cedar River Management, 407 Dun. Rep. 3d 800. "
                   "The separate action for costs is dismissed. The judgment is reversed.")
    (e,) = db.overruled_index["old"]
    assert e["left_in_force"] is False and e["partial"] is False


# ------------------------------------------------------------------ real-record dissent headings
import pytest as _pytest
from brief_auditor import config as _config


@_pytest.mark.parametrize("heading", [
    "MR. JUSTICE BRANDEIS, dissenting.",
    "Mr. Justice Stone,\ndissenting.",
    "Mr. Chief Justice Vinson,\ndissenting.",
    "KING, Circuit Judge,\ndissenting:",
    "BENHAM, Justice, dissenting.",
    "White, C. J.,\ndissenting.",
    "WATSON, Justice (dissenting).",
    "COPE, J. (dissenting).",
    "*540B JUSTICE POWELL, with whom THE CHIEF JUSTICE and JUSTICE REHNQUIST join, dissenting.",
    "Mr. Justice Harlan,\nwhom Mr. Justice Stewart and Mr. Justice White join,\ndissenting.",
    "*156Justice Blackmun,\ndissenting.",
    "      ROSS, Circuit Judge, concurring in part and dissenting in part.",
    "JUSTICE ORWIN, dissenting.",
])
def test_dissent_heading_forms_of_real_records(heading):
    """The heading forms of federal and state records start a dissent (27 of 39 were missed)."""
    assert _config.DISSENT_RE.search(heading)


@_pytest.mark.parametrize("line", [
    "(Harlan, J., dissenting) (If, in order to insulate",
    "Marshall, J., dissenting).",
    "Link, 370 U.S. at 649 (Black, J., dissenting).",
    "FRIEDMAN, Judge, joins in this dissenting opinion.",
    "SULLIVAN, J., dissents with separate opinion.",
    "Justice EAKIN joins this concurring and dissenting opinion.",
    "Sweeney, J., concurs in the foregoing dissenting opinion.",
])
def test_cited_dissents_are_not_headings(line):
    """A dissent named in a citation or a joining note does not start a dissent span."""
    assert not _config.DISSENT_RE.search(line)


def test_dissent_of_first_copy_does_not_cover_the_second_copy():
    """A record that holds the ruling twice: the first copy's dissent ends where the copy restarts.

    The second copy has no majority heading. Before, the first dissent ran over it and the
    second copy's holding was marked dissent (365 F.3d 1108).
    """
    from brief_auditor.casedb import CaseDB
    majority = ("The district court granted summary judgment for the agency on every claim. "
                "We have reviewed the record with care and find the following facts. ") * 30
    holding = "We hold that the agency waived the privilege by its disclosure.\n"
    copy = "SMITH v. JONES\n" + majority + holding + "\n\nKING, Circuit Judge,\ndissenting:\nI would affirm.\n"
    text = copy + "\n" + copy
    db = CaseDB([{"case_id": "x", "case_name": "Smith v. Jones", "citations": ["1 F.4th 1"],
                  "court": "Fourth Circuit", "date_filed": "2020-01-01", "text_status": "available", "text": text}])
    rec = db.by_id["x"]
    second_holding = text.rindex("We hold that")
    first_dissent = text.index("KING, Circuit Judge")
    assert db.opinion_kind(rec, first_dissent + 40) == "dissent"
    assert db.opinion_kind(rec, second_holding) == "majority"


def test_dissent_heading_with_a_first_name():
    """"Judge Elena Varga, dissenting." opens a dissent like "Judge Varga, dissenting."."""
    from brief_auditor import config
    assert config.DISSENT_RE.search("text.\nJudge Elena Varga, dissenting. The majority errs.")
    assert config.DISSENT_RE.search("text.\nJudge Varga, dissenting. The majority errs.")
