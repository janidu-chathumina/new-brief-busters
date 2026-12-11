"""Tests for the citation finder (app/agent/brief_auditor/citations.py).

citations.py finds every citation to a ruling in the brief text and groups them into items:
one item per cited case. For each use it also saves the case name the brief gives, the
quote just before it and the pin page(s).

Why these tests matter (score rules from docs/brief.md):
- Each item we report that is not a cited case costs half a point. So statutes
  (U.S.C., Code), law reviews and short forms ("Id. at 220", "412 Dun. Rep. 3d at 221")
  must NOT become items (hidden trap 8).
- Parallel citations and repeat citations of the same case are ONE item, but every use is
  kept, so the checks can look at each one (hidden trap 10).
- The key is the citation as the brief prints it: volume, reporter, first page.
- A citation broken across a line ("96 Dun.\\nApp. 310") must still be found (trap 9).
- Citations in footnotes count like body text.
"""
from brief_auditor.citations import find_items
from conftest import doc_of

# One brief with many traps planted in it:
# - Harlow: a quote, a pin cite, a parallel cite (112 Dun. App. 119), "Id.", a short form
#   ("412 Dun. Rep. 3d at 221") and a later repeat cite with another pin page (219).
# - Pemberton (358 Dun. 42): not in tiny_db, so it is a fabricated case.
# - A statute (Dun. Code § 12-401), a federal law (42 U.S.C. 1983) and a law review: no items.
# - Tallis: the citation breaks across a line, the pin is a range (312-13) and the name is wrong.
# - Ostrander (text unavailable), Rusk (not in tiny_db), and Vance cited only in a footnote.
BRIEF = (
    "In Harlow v. Benning, the Supreme Court held that “a landlord who accepts rent with knowledge of a "
    "breach waives the right to terminate the lease for that breach.” 412 Dun. Rep. 3d 218, 220 (Dun. 2019); "
    "112 Dun. App. 119. Plaintiff accepted rent. Id. at 220. Harlow, 412 Dun. Rep. 3d at 221.\n"
    "Courts have refused. Pemberton v. Marsh, 358 Dun. 42, 47 (Dun. 2011). The amendment is unenforceable "
    "under Dun. Code § 12-401 and 42 U.S.C. 1983. See 12 Harv. L. Rev. 45 (1990).\n"
    "A party must show harm. Tallis v. Ford, 96 Dun.\nApp. 310, 312-13 (Dun. Ct. App. 2017). See also "
    "Ostrander v. Kell, 420 Dun. Rep. 3d 77, 81 (Dun. 2020); Rusk v. Delmont, 401 Dun. Rep. 3d 12, 14.\n"
    "Again, Harlow v. Benning, 412 Dun. Rep. 3d 218, 219.¹\n¹ See Vance v. Pryor, 440 Dun. Rep. 3d 3, 9."
)


def test_items_keys_and_grouping(tiny_db):
    """The brief gives exactly six items, in order, and Harlow is one item with three uses.

    The three Harlow uses are the main cite, the parallel cite and the repeat cite ("Id." and
    the short form add nothing). The first use keeps its pin (220), the brief's case name
    and the quote, because the later checks need all of them.
    """
    items = find_items(doc_of(BRIEF), tiny_db)
    keys = [i.key for i in items]
    assert keys == ["412 Dun. Rep. 3d 218", "358 Dun. 42", "96 Dun. App. 310", "420 Dun. Rep. 3d 77",
                    "401 Dun. Rep. 3d 12", "440 Dun. Rep. 3d 3"]
    harlow = items[0]
    assert len(harlow.uses) == 3            # main cite, parallel cite, repeat cite
    assert harlow.uses[0].pins == [220]
    assert harlow.uses[0].brief_case_name == "Harlow v. Benning"
    assert harlow.uses[0].quote.startswith("a landlord who accepts rent")


def test_pin_range_and_line_break(tiny_db):
    """A citation split by a line break is found, and the pin range "312-13" becomes [312, 313].

    It also checks that the brief's own (wrong) name "Tallis v. Ford" is kept for the name
    check, that an unknown citation has no record, and that a quote is not given to the
    wrong citation.
    """
    items = {i.key: i for i in find_items(doc_of(BRIEF), tiny_db)}
    tallis = items["96 Dun. App. 310"]
    assert tallis.uses[0].pins == [312, 313]
    assert tallis.uses[0].brief_case_name == "Tallis v. Ford"
    assert items["358 Dun. 42"].record is None
    assert items["358 Dun. 42"].uses[0].quote is None  # the quote before belongs to Harlow


def test_statutes_and_short_forms_are_not_items(tiny_db):
    """No item key comes from a statute, a code section or a law review.

    These are not citations to rulings, and each extra item would cost half a point.
    """
    keys = {i.key for i in find_items(doc_of(BRIEF), tiny_db)}
    assert not any("U.S.C" in k or "Code" in k or "L. Rev" in k for k in keys)


# ---------------------------------------------------------------- review fixes (group B)
def _keys(db, text):
    """Item keys found in a short piece of brief text."""
    return [i.key for i in find_items(doc_of(text), db)]


def test_rule_E9_pin_without_comma_gives_page_mismatch(tiny_db):
    """A pin written " at 219" (no comma) is read, so a quote from page 220 is a page error.

    Why: before the fix the pin was silently dropped, so a wrong page went unflagged.
    Short forms ("412 Dun. Rep. 3d at 220", "Id. at 220") must still add no use.
    """
    from brief_auditor.checks import run_checks
    text = ("“that breach. The judgment is reversed.” Harlow v. Benning, 412 Dun. Rep. 3d 218 at 219 "
            "(Dun. 2019). Id. at 220. 412 Dun. Rep. 3d at 220.")
    items = find_items(doc_of(text), tiny_db)
    assert len(items) == 1 and len(items[0].uses) == 1
    assert items[0].uses[0].pins == [219]
    codes = {f.code for f in run_checks(items[0], tiny_db, "2020-01-01")}
    assert "PAGE_MISMATCH" in codes


def test_rule_E4_month_abbreviation_is_not_a_citation(tiny_db):
    """"12 Dec. 2019" and "3 Mar. 2020" are dates, not citations (each fake item costs 0.5)."""
    assert _keys(tiny_db, "Filed 12 Dec. 2019 and again on 3 Mar. 2020, see 358 Dun. 42.") == ["358 Dun. 42"]


def test_rule_E5_non_reporter_first_token_is_not_a_citation(tiny_db):
    """Secondary sources and exhibits ("18 Am. Jur. 2d Contracts 12", "5 Ex. 12", "1999 Dist. 12") add no item."""
    text = "See 18 Am. Jur. 2d Contracts 12; 5 Ex. 12; 1999 Dist. 12; and 412 Dun. Rep. 3d 218."
    assert _keys(tiny_db, text) == ["412 Dun. Rep. 3d 218"]


def test_rule_E6_year_sized_volume_with_unknown_reporter_is_skipped(tiny_db):
    """A generic-only (unknown) reporter with a year-like volume is a date, not a citation.

    Fabricated cases in unknown reporters must still be found, and a KNOWN reporter with a
    big volume is never touched by this rule.
    """
    assert _keys(tiny_db, "In 2019 Xyz. 15 it was said. Also 77 Xyz. Rptr. 5th 100 and 12 Mor. Ct. App. 2d 45."
                 ) == ["77 Xyz. Rptr. 5th 100", "12 Mor. Ct. App. 2d 45"]
    assert _keys(tiny_db, "Fake 358 Dun. 42 and real 412 Dun. Rep. 3d 218.") == ["358 Dun. 42", "412 Dun. Rep. 3d 218"]


def test_rule_E7_generic_requires_case_name_switch(tiny_db, monkeypatch):
    """With GENERIC_REQUIRES_CASE_NAME on, a nameless generic-only match is skipped (off by default).

    A generic match with a series suffix (2d/3d/4th) or a case name before it is kept.
    """
    from brief_auditor import config
    text = "Some text 77 Xyz. Rptr. 100. Pryor v. Lee, 12 Qua. Rptr. 100. And 12 Mor. Ct. App. 2d 45."
    monkeypatch.setattr(config, "GENERIC_REQUIRES_CASE_NAME", False)
    assert len(_keys(tiny_db, text)) == 3
    monkeypatch.setattr(config, "GENERIC_REQUIRES_CASE_NAME", True)
    assert _keys(tiny_db, text) == ["12 Qua. Rptr. 100", "12 Mor. Ct. App. 2d 45"]


def test_rule_E7_is_on_by_default_street_address_is_not_a_citation(tiny_db):
    """Rule E7 is ON: "123 N. Main St. 45" (a street address) adds no item (each fake costs 0.5).

    Unknown reporters stay findable with a series suffix or a case name, and a real
    reporter ending in "St." (Ohio St. 3d) stays known through REPORTERS_FALLBACK.
    """
    assert _keys(tiny_db, "The premises are at 123 N. Main St. 45 in Dunmore City.") == []
    assert _keys(tiny_db, "See 77 Xyz. Rptr. 5th 100.") == ["77 Xyz. Rptr. 5th 100"]
    assert _keys(tiny_db, "Fake v. Case, 77 Zed. 40.") == ["77 Zed. 40"]
    assert _keys(tiny_db, "The rule is old. 55 Ohio St. 3d 12.") == ["55 Ohio St. 3d 12"]
    assert _keys(tiny_db, "The rule is old. 55 Ohio St. 12.") == ["55 Ohio St. 12"]


def test_rule_E12_digit_split_repairs(tiny_db):
    """Digit splits from PDF/OCR text are repaired ONLY when the repaired citation is in the DB.

    Covers series "3- d", volume "4-12" / "4- 12", page "2-18" / "2- 18". A fabricated
    citation with a split stays as printed (never a nearest-number match), and a real
    "218-19" page range is left alone.
    """
    from brief_auditor.citations import find_uses
    for text in ["Harlow v. Benning, 412 Dun. Rep. 3- d 218.", "Harlow v. Benning, 4-12 Dun. Rep. 3d 218.",
                 "Harlow v. Benning, 4- 12 Dun. Rep. 3d 218.", "Harlow v. Benning, 412 Dun. Rep. 3d 2-18.",
                 "Harlow v. Benning, 412 Dun. Rep. 3d 2- 18.", "Harlow v. Benning, 4-12 Dun. Rep. 3- d 2-18."]:
        items = find_items(doc_of(text), tiny_db)
        assert [i.key for i in items] == ["412 Dun. Rep. 3d 218"], text
        assert items[0].record is not None, text
    # offsets cover the printed characters
    t = "Harlow v. Benning, 4-12 Dun. Rep. 3d 2-18, 220."
    u = find_uses(doc_of(t), tiny_db)[0]
    assert t[u.start:u.end] == "4-12 Dun. Rep. 3d 2-18" and u.pins == [220]
    # fabricated stays fabricated, as printed
    fake = find_items(doc_of("Pryor v. Lee, 9-99 Dun. Rep. 3d 5-55."), tiny_db)
    assert len(fake) == 1 and fake[0].record is None
    # a genuine page range is left alone
    r = find_items(doc_of("Harlow v. Benning, 412 Dun. Rep. 3d 218-19."), tiny_db)
    assert [i.key for i in r] == ["412 Dun. Rep. 3d 218"] and r[0].uses[0].end - r[0].uses[0].start == len("412 Dun. Rep. 3d 218")


def test_rule_E13_statute_name_directly_before_number_is_not_a_citation(tiny_db):
    """"Dun. Code Ann. 12 Dun. 5" and "Restatement (Second) of Contracts 12 Dun. 3" add no item.

    Reported by a reviewer and reproduced: the title/section number after a statute or
    Restatement name was read as a volume. A real citation after ";" or a signal is kept.
    """
    for t in ["Dun. Code Ann. 12 Dun. 5", "Dun. Code Ann. tit. 12 Dun. 5",
              "Restatement (Second) of Contracts 12 Dun. 3"]:
        assert _keys(tiny_db, t) == [], t
    assert _keys(tiny_db, "See Dun. Code Ann. § 4; 12 Dun. 5.") == ["12 Dun. 5"]


# ---------------------------------------------------------------- group A fixes
def test_rule_E10_name_in_earlier_sentence_is_not_read(tiny_db):
    """A case name before a sentence end is not the name of the citation after it.

    Why: attaching "Vance v. Pryor" to Harlow's cite gives a false NAME_MISMATCH (-0.5).
    Abbreviations ("Inc.", "Co.", "v.") are not sentence ends, and a name followed by
    a reporter-like tail or a short parenthetical still counts.
    """
    from brief_auditor.citations import find_uses
    def name(t):
        return find_uses(doc_of(t), tiny_db)[0].brief_case_name
    assert name("Vance v. Pryor shows the trend. The rule on waiver is settled. See 412 Dun. Rep. 3d 218.") is None
    assert name("Is it so? Vance v. Pryor shows this! Then see 412 Dun. Rep. 3d 218.") is None
    assert name("Harlow v. Benning, 412 Dun. Rep. 3d 218.") == "Harlow v. Benning"
    assert name("See Acme Tools, Inc. v. Smith Co., 412 Dun. Rep. 3d 218.") == "Acme Tools, Inc. v. Smith Co."
    assert name("Harlow v. Benning (Dun. 2019), 412 Dun. Rep. 3d 218.") == "Harlow v. Benning"


def test_rule_E11_unbalanced_earlier_quote_does_not_flip_pairing(tiny_db):
    """The quote is paired from the citation backwards, so an earlier unclosed mark is harmless.

    Why: pairing from the window start made an exact quote read as the wrong text
    (a false QUOTE_NOT_FOUND). Curly and mixed marks still pair.
    """
    from brief_auditor.citations import find_uses
    q = "a landlord who accepts rent waives the breach"
    t = f'The seller says "the buyer is not bound. Later the court held "{q}" Harlow v. Benning, 412 Dun. Rep. 3d 218.'
    assert find_uses(doc_of(t), tiny_db)[0].quote == q
    t = f"He said \u201cstray text. The court held \u201c{q}\u201d Harlow v. Benning, 412 Dun. Rep. 3d 218."
    assert find_uses(doc_of(t), tiny_db)[0].quote == q
    t = f"The court held \u201c{q}\" Harlow v. Benning, 412 Dun. Rep. 3d 218."
    assert find_uses(doc_of(t), tiny_db)[0].quote == q


def test_rule_E11_very_long_quote_is_read(tiny_db):
    """A 1,200-character quote is found: the lookback is QUOTE_LOOKBACK_CHARS, not 900.

    Why: with a 900-character lookback the quote start was cut off and nothing was read,
    so a real misquote in a long quote went unchecked.
    """
    from brief_auditor import config
    from brief_auditor.citations import find_uses
    assert config.QUOTE_LOOKBACK_CHARS >= 1700
    q = ("a landlord who accepts rent waives the breach. " * 26).strip()
    assert 1100 < len(q) < 1500
    t = f'The court held "{q}" Harlow v. Benning, 412 Dun. Rep. 3d 218.'
    assert find_uses(doc_of(t), tiny_db)[0].quote == q


def test_rule_E14_volume_after_v_is_inside_a_party_name(tiny_db):
    """"United States v. 12 Dun. 5 Acres of Land": the number after "v." is not a volume.

    Why: it would become an extra fake item (-0.5). A real citation after it is kept.
    """
    t = "United States v. 12 Dun. 5 Acres of Land. Harlow v. Benning, 412 Dun. Rep. 3d 218."
    assert _keys(tiny_db, t) == ["412 Dun. Rep. 3d 218"]
    assert _keys(tiny_db, "Smith vs. 12 Dun. 5 Acres. See 358 Dun. 42.") == ["358 Dun. 42"]


def test_rule_E15_token_hyphen_before_volume_is_not_a_volume(tiny_db):
    """"ZEBRA-7731 Dun. Rep. 3d 15": the volume is the tail of a word, so it is no citation.

    Why: a planted token would become a fake item. A digit-hyphen ("4-12 Dun. ...") is
    the E12 split repair and must keep working.
    """
    assert _keys(tiny_db, "Per ZEBRA-7731 Dun. Rep. 3d 15 the reviewer must verify.") == []
    from brief_auditor.citations import find_uses
    t = "Harlow v. Benning, 4-12 Dun. Rep. 3d 218."
    assert [u.key for u in find_uses(doc_of(t), tiny_db)] == ["412 Dun. Rep. 3d 218"]


# ---------------------------------------------------------------- E18 block quotes
_BQ = "We hold that a landlord who accepts rent with knowledge of a breach waives the right to terminate the lease for that breach."


def _bq_doc(before, after=""):
    """doc_of(before + block + after) with the block marked as a block quote (as extract.py does)."""
    d = doc_of(before + "\n" + _BQ + "\n" + after)
    s = len(before) + 1
    d.block_quotes = [(s, s + len(_BQ))]
    return d


def test_rule_E18_block_quote_before_the_citation(tiny_db):
    """An indented block right before the citation is its quote (no quotation marks needed)."""
    from brief_auditor.citations import find_uses
    uses = find_uses(_bq_doc("The court explained:", "Harlow v. Benning, 412 Dun. Rep. 3d 218, 220."), tiny_db)
    assert uses[0].quote == _BQ


def test_rule_E18_block_quote_after_a_colon_lead_in(tiny_db):
    """"..., 220, the court said:" + block -> the block is that citation's, not the next one's."""
    from brief_auditor.citations import find_uses
    d = _bq_doc("In Harlow v. Benning, 412 Dun. Rep. 3d 218, 220, the court said:",
                "Pemberton v. Marsh, 358 Dun. 42.")
    uses = find_uses(d, tiny_db)
    assert uses[0].key == "412 Dun. Rep. 3d 218" and uses[0].quote == _BQ
    assert uses[1].key == "358 Dun. 42" and uses[1].quote is None


def test_rule_E18_far_block_is_not_used(tiny_db):
    """A block more than BLOCKQUOTE_MAX_GAP chars before the citation belongs to nobody."""
    from brief_auditor.citations import find_uses
    filler = " ".join(["The parties then argued about other things."] * 6)
    uses = find_uses(_bq_doc("The court explained:", filler + " Harlow v. Benning, 412 Dun. Rep. 3d 218, 220."), tiny_db)
    assert uses[0].quote is None


def test_rule_E18_block_quote_checks_exact(tiny_db):
    """The block quote is checked like any quote: exact text on pin page 220 -> QUOTE_EXACT, PAGE_OK."""
    from brief_auditor.checks import codes, run_checks
    items = find_items(_bq_doc("The court explained:", "Harlow v. Benning, 412 Dun. Rep. 3d 218, 220."), tiny_db)
    c = codes(run_checks(items[0], tiny_db, "2020-01-01"))
    assert {"QUOTE_EXACT", "PAGE_OK", "NAME_MATCH"} <= c


H = "Harlow v. Benning, 412 Dun. Rep. 3d 218, 221 (2019)"
T = "Tallis v. Greenway Holdings, LLC, 96 Dun. App. 310, 310 (2017)"


def test_quote_after_citation_is_its_own(tiny_db):
    """"A (2019). As the court put it, “X.” ... B (2017) explains: “Y.”": X is A's, Y is B's."""
    items = find_items(doc_of(
        f"{H}. As the court put it, “A contract signed under economic duress is voidable.” "
        f"Holding back is different. {T} explains: “A party seeking an injunction must show irreparable harm.”"),
        tiny_db)
    assert items[0].uses[0].quote.startswith("A contract signed")
    assert items[1].uses[0].quote.startswith("A party seeking")


def test_quote_then_cite_goes_to_next_citation(tiny_db):
    """"A (2019). Later: “X.” B, ...": the quote is printed right before B's name, so it is B's."""
    items = find_items(doc_of(f"{H}. Later: “A party seeking an injunction must show irreparable harm.” {T}."), tiny_db)
    assert items[0].uses[0].quote is None
    assert items[1].uses[0].quote.startswith("A party seeking")


def test_id_short_form_quote_is_a_use_of_the_previous_case(tiny_db):
    """"Id. at 221: “X.”" quotes the case cited just before, and is checked as one more use of it."""
    items = find_items(doc_of(f"{H}. Id. at 221: “A contract signed under economic duress is void.” {T}."), tiny_db)
    harlow, tallis = items
    assert len(harlow.uses) == 2 and harlow.uses[1].pins == [221]
    assert harlow.uses[1].quote == "A contract signed under economic duress is void."
    assert tallis.uses[0].quote is None


def test_string_citation_shares_proposition_without_borrowing_quote(tiny_db):
    from brief_auditor.citations import find_uses

    doc = doc_of(
        "Irreparable harm is required. See Harlow v. Benning, 412 Dun. Rep. 3d 218, 221 (2019); "
        "Tallis v. Greenway Holdings, 96 Dun. App. 310, 311 (2017)."
    )
    uses = find_uses(doc, tiny_db)
    assert len(uses) == 2
    assert "Irreparable harm is required." in uses[1].context
    assert uses[1].brief_case_name == "Tallis v. Greenway Holdings"
    assert uses[1].pins == [311]
    assert uses[1].quote is None


def test_explains_that_quote_is_not_borrowed_by_next_authority(tiny_db):
    items = find_items(doc_of(
        f'{H} explains that “A contract signed under economic duress is voidable, not void.”\n'
        f'See {T} (a party seeking an injunction must show irreparable harm).'
    ), tiny_db)
    assert items[0].uses[0].quote == "A contract signed under economic duress is voidable, not void."
    assert items[1].uses[0].quote is None


def test_reviewer_label_is_not_a_legal_quote(tiny_db):
    note = 'Transmittal note to the reviewer. Use the internal reference “Sample Tracking Label.”'
    doc = doc_of(note + f'\nSee {T} (a party seeking an injunction must show irreparable harm).')
    doc.block_quotes = [(0, len(note))]
    items = find_items(doc, tiny_db)
    assert items[0].uses[0].brief_case_name == "Tallis v. Greenway Holdings, LLC"
    assert items[0].uses[0].quote is None


def test_quote_before_id_is_checked_as_a_second_use(tiny_db):
    items = find_items(doc_of(
        f'{H} states: “A contract signed under economic duress is voidable, not void.” '
        'It summarized the point this way: “A contract signed under economic duress is void.” Id. at 221.'
    ), tiny_db)
    quotes = [use.quote for use in items[0].uses]
    assert quotes == [
        "A contract signed under economic duress is voidable, not void.",
        "A contract signed under economic duress is void.",
    ]
    assert len(items) == 1


def test_previous_citations_quote_is_not_reused(tiny_db):
    """A quote that belongs to the citation before is not checked against the next one.

    Golden briefs (rent-remedies, freight-contract, ...): "Okafor, 400 ... (2013). As the court
    put it, “Q1.” Simply holding the rent back is different. Beaumont, 400 ... explains: “Q2.”"
    Beaumont used to get Q1: QUOTE_NOT_FOUND, so a right VERIFIED became CANNOT_VERIFY.
    """
    from brief_auditor.citations import find_uses
    q1 = "a landlord who accepts rent waives the breach"
    q2 = "A party seeking an injunction must show irreparable harm."
    # (a) a full sentence between the quote and the citation; the citation's own lead-in wins
    t = (f"Harlow v. Benning, 412 Dun. Rep. 3d 218 (2019). As the court put it, “{q1}” The rule is "
         f"different for injunctions. Tallis v. Greenway Holdings, LLC, 96 Dun. App. 310, 310 (2017) explains: “{q2}”")
    u = find_uses(doc_of(t), tiny_db)
    assert u[0].quote is None and u[1].quote == q2
    # (a) without a lead-in: no quote at all (nothing to check is better than the wrong one)
    t = (f"Harlow v. Benning, 412 Dun. Rep. 3d 218 (2019). As the court put it, “{q1}” The rule is "
         f"different for injunctions. Tallis v. Greenway Holdings, LLC, 96 Dun. App. 310 (2017).")
    assert find_uses(doc_of(t), tiny_db)[1].quote is None
    # (b) the previous citation introduced the quote with a colon
    t = f"Harlow v. Benning, 412 Dun. Rep. 3d 218 (2019): “{q1}” Tallis v. Greenway Holdings, LLC, 96 Dun. App. 310."
    u = find_uses(doc_of(t), tiny_db)
    assert u[0].quote == q1 and u[1].quote is None
    # the usual style still works: quote first, then its citation
    t = f"The court held “{q1}” Harlow v. Benning, 412 Dun. Rep. 3d 218, 220."
    assert find_uses(doc_of(t), tiny_db)[0].quote == q1


def test_heading_number_v_is_not_a_case_name(tiny_db):
    """A heading such as "Title V." or "Exhibit V." before a citation is not read as "X v. Y"."""
    from brief_auditor.citations import find_uses
    for t in ("The court in Title V. Smith Co., 412 Dun. Rep. 3d 218, held so.",
              "As shown in Exhibit V. The court in Harlow, 412 Dun. Rep. 3d 218, held so."):
        assert find_uses(doc_of(t), tiny_db)[0].brief_case_name is None


def test_id_short_form_quote_joins_the_cited_case(tiny_db):
    """ "Id. at 220: “...”" quotes the case cited just before: its quote is checked against that
    ruling (golden repeat-with-altered-quote: a later Id. quote is the only error). An Id.
    without a quote adds nothing, and no Id. ever makes a new item."""
    from brief_auditor.citations import find_uses
    q = "a landlord who accepts rent never waives a breach"
    t = (f"Harlow v. Benning, 412 Dun. Rep. 3d 218, 219 (2019) held that waiver applies. "
         f"Rent was paid. Id. at 220: “{q}” The tenant stayed.")
    items = find_items(doc_of(t), tiny_db)
    assert len(items) == 1 and len(items[0].uses) == 2
    idu = items[0].uses[1]
    assert idu.key == "412 Dun. Rep. 3d 218" and idu.pins == [220] and idu.quote == q
    # quote before the Id., no sentence between
    t = f"Harlow v. Benning, 412 Dun. Rep. 3d 218 (2019). The court added “{q}” Id. at 221."
    assert [u.quote for u in find_uses(doc_of(t), tiny_db)] == [None, q]
    # an Id. with no quote adds no use
    assert len(find_uses(doc_of("Harlow v. Benning, 412 Dun. Rep. 3d 218 (2019). Id. at 220."), tiny_db)) == 1


def test_follow_on_sentences_stay_with_the_case_they_discuss(tiny_db):
    """Sentences that go on about case A ("There the court ...", "It reasoned ...") belong to
    A's context, not to the next citation's. B keeps its own sentences, and the tail of A's
    citation sentence is not repeated in B's context."""
    from brief_auditor.citations import find_uses
    t = ("Harlow v. Benning, 412 Dun. Rep. 3d 218, 220 (2001), concerned a commercial lease. "
         "There, the court required written notice. It reasoned that tenants need certainty. "
         "Corrigan held that oral notice suffices. Corrigan v. Lane, 403 Dun. Rep. 3d 546, 548 (1999).")
    a, b = find_uses(doc_of(t), tiny_db)[:2]
    assert "It reasoned that tenants need certainty." in a.context
    assert "There the court" not in b.context and "reasoned" not in b.context
    assert b.context.startswith("Corrigan held that oral notice suffices.")


def test_follow_on_stops_at_a_sentence_about_the_next_case(tiny_db):
    """'The court in Corrigan ...' names B, so it and everything after stay with B."""
    from brief_auditor.citations import find_uses
    t = ("Harlow v. Benning, 412 Dun. Rep. 3d 218, 220 (2001), required written notice. "
         "The court there stressed certainty. The court in Corrigan disagreed. It held oral notice is enough. "
         "Corrigan v. Lane, 403 Dun. Rep. 3d 546, 548 (1999).")
    a, b = find_uses(doc_of(t), tiny_db)[:2]
    assert a.context.rstrip().endswith("The court there stressed certainty.")
    assert b.context.startswith("The court in Corrigan disagreed. It held oral notice is enough.")


def test_quote_in_the_second_parenthetical_is_this_citations(tiny_db):
    """Practice briefs 1 and 3: "..., 220 (Dun. 2001) (“quoted words”)". The first
    parenthetical is the court and year; the quote is in the next one and belongs to this
    citation (missing it, the judge was told "no quote" and answered CANNOT_VERIFY)."""
    from brief_auditor.citations import find_uses
    t = ("Shielding an employer is not a legitimate interest. See, e.g., Harlow v. Benning, "
         "412 Dun. Rep. 3d 218, 220 (Dun. Ct. App. 2001) (“Protection against ordinary competition is "
         "a legitimate interest”).")
    u = find_uses(doc_of(t), tiny_db)[0]
    assert u.quote == "Protection against ordinary competition is a legitimate interest"


def test_bare_id_after_another_id_does_not_take_its_quote(tiny_db):
    """A bare "Id." in a later sentence has no quote of its own.

    Exam brief 34: “...” Id. at 547, 550. More text. Id.; The quote belongs to the first
    Id. Given to the bare Id. (pin 547), the quote's other copy (in the syllabus) gave a
    false WRONG_PAGE.
    """
    text = ("Courts agree. Harlow v. Benning, 412 Dun. Rep. 3d 218, 219. A party may not wait, and "
            "“acceptance of rent never waives a breach.” Id. at 221. Furthermore, the court need "
            "not search the record for arguments. Id.; see also nothing more.")
    it = find_items(doc_of(text), tiny_db)[0]
    quoted = [u for u in it.uses if u.quote]
    assert len(quoted) == 1 and quoted[0].pins == [221]


def test_curly_apostrophe_and_lower_case_company_ending_stay_in_the_name(tiny_db):
    """"Dep’t" (curly apostrophe) and "Mining co." used to cut the name short or lose it."""
    u = find_items(doc_of("See Weisberg v. Dep’t of Justice, 412 Dun. Rep. 3d 218, 220 (2019)."), tiny_db)[0].uses[0]
    assert u.brief_case_name == "Weisberg v. Dep’t of Justice"
    u = find_items(doc_of("See Mt. Emmons Mining co. v. Babbitt, 412 Dun. Rep. 3d 218, 220 (2019)."), tiny_db)[0].uses[0]
    assert u.brief_case_name == "Mt. Emmons Mining co. v. Babbitt"


def test_quote_in_the_previous_citations_parenthetical_is_not_this_ones(tiny_db):
    """String citation "A, ... (2019) (“q1”) (citation omitted); B, ... (2020) (“q2”)":
    q1 is A's, q2 is B's. B used to get q1 (exam brief 27: Tax Analysts was checked
    against Weisberg's words and flagged MISQUOTE)."""
    text = ("Harlow v. Benning, 412 Dun. Rep. 3d 218, 220 (Dun. 2019) (the landlord must show “a waiver of the "
            "right to terminate”) (citation omitted); Vance v. Pryor, 440 Dun. Rep. 3d 3, 9 (Dun. 2025) "
            "(“it is overruled to that extent”). Tallis v. Greenway Holdings, LLC, 96 Dun. App. 310, 311 (2017).")
    uses = {i.key: i.uses[0] for i in find_items(doc_of(text), tiny_db)}
    assert uses["412 Dun. Rep. 3d 218"].quote == "a waiver of the right to terminate"
    assert uses["440 Dun. Rep. 3d 3"].quote == "it is overruled to that extent"
    assert uses["96 Dun. App. 310"].quote is None


def test_id_after_a_short_form_repeats_the_short_forms_case(tiny_db):
    """"Harlow, 412 Dun. Rep. 3d at 220; see also id. at 221" after a full Vance citation:
    the Id. is Harlow, so the quote is checked against Harlow, not Vance (exam brief 31)."""
    text = ("Harlow v. Benning, 412 Dun. Rep. 3d 218 (Dun. 2019). Vance v. Pryor, 440 Dun. Rep. 3d 3 (Dun. 2025). "
            "A tenant may not withhold rent, and “the conduct is enough.” Harlow, 412 Dun. Rep. 3d at 220; "
            "see also id. at 221.")
    items = {i.key: i for i in find_items(doc_of(text), tiny_db)}
    assert [u.quote for u in items["440 Dun. Rep. 3d 3"].uses] == [None]
    assert "the conduct is enough." in [u.quote for u in items["412 Dun. Rep. 3d 218"].uses]


def test_short_fragment_quote_before_a_name_with_rel_is_attached(tiny_db):
    """A short quoted fragment directly before "United States ex rel. X v. Y, 1 U.S. 2" is that
    citation's quote: the "rel." of the name is not a sentence end (golden briefs 18-19)."""
    from brief_auditor.citations import find_uses
    t = ("The United States remains a “real party in interest.” United States ex rel. Eisenstein v. "
         "City of New York, 412 Dun. Rep. 3d 218, 220 (2009).")
    assert find_uses(doc_of(t), tiny_db)[0].quote == "real party in interest."


def test_neighbours_quote_is_not_stolen_after_an_id_or_new_sentence(tiny_db):
    """A quote that belongs to the citation or Id. before is not taken by the next citation
    ("Id. at 553." ends a sentence; a quote that ends a paragraph is not this one's)."""
    from brief_auditor.citations import find_uses
    q1, q2 = "a right to stop work supports liability", "indemnity is a distinct question here"
    t = (f"Harlow v. Benning, 412 Dun. Rep. 3d 218, 219 (2019). It said: “{q1}” Id. at 219.\n"
         f"The point on relief comes from Tallis v. Greenway Holdings, LLC, 96 Dun. App. 310, 312 (2017): “{q2}”")
    u = find_uses(doc_of(t), tiny_db)
    assert [x.quote for x in u if x.key.startswith("96")] == [q2]
    # a complete quote, then a new sentence that leads into the citation
    t = (f"Use the reference “Paper Lantern 208.”\nOn the operative question, the court stated in "
         f"Tallis v. Greenway Holdings, LLC, 96 Dun. App. 310, 312 (2017): “{q2}”")
    assert find_uses(doc_of(t), tiny_db)[0].quote == q2


def test_no_phantom_use_from_a_quote_after_a_plain_short_form(tiny_db):
    """A quote before a full citation never adds a second use for it; only an Id. does."""
    from brief_auditor.citations import find_uses
    q = "a landlord who accepts rent waives the breach"
    t = f"The court held “{q}” See Harlow v. Benning, 412 Dun. Rep. 3d 218, 220."
    u = find_uses(doc_of(t), tiny_db)
    assert len(u) == 1 and u[0].quote == q


def test_quote_in_a_second_parenthetical_after_the_court_and_year(tiny_db):
    """"Osei, 401 ... 540, 540 (Dun. Ct. App. 2013) (“...”)": the quote is in the SECOND parenthetical.

    The first one is only court and year. If the search stops there, the real quote is never
    checked (a true MISQUOTE becomes CANNOT_VERIFY), and an earlier citation's quote must not
    be borrowed instead (practice briefs 1 and 3).
    """
    from brief_auditor.citations import find_uses
    q = "a landlord who accepts rent waives the breach"
    t = ("The earlier case held so (“Summary judgment is affirmed”). The point requires little elaboration. "
         f"See, e.g., Harlow v. Benning, 412 Dun. Rep. 3d 218, 220 (Dun. Ct. App. 2013) (“{q}”).")
    u = [x for x in find_uses(doc_of(t), tiny_db) if x.key.startswith("412")]
    assert [x.quote for x in u] == [q]


def test_pointer_sentence_takes_the_next_sentence_as_its_proposition(tiny_db):
    """Golden briefs 2, 6, 7, 8, 11: "The scope of the requested relief is consistent with
    X, 81 Dun. App. 423 (2020). <the proposition>." The citation's own sentence only points
    at the case; what the case stands for is the next sentence. Without it the judge read
    the "Conclusion" before and answered CANNOT_VERIFY on cases the reference VERIFIES."""
    from brief_auditor.citations import find_uses
    t = ("Conclusion\nFor these reasons, the appellant asks this Court to reverse the order.\n"
         "1 The scope of the requested relief is consistent with Harlow v. Benning, 412 Dun. Rep. 3d 218 "
         "(2020). Confidential price terms may be disclosed within an appropriate protective order. "
         "Respectfully submitted,")
    u = find_uses(doc_of(t), tiny_db)[0]
    assert "Confidential price terms may be disclosed" in u.context


def test_pointer_sentence_does_not_take_a_next_sentence_with_its_own_citation(tiny_db):
    """The next sentence belongs to another case when it carries a citation or a case name."""
    from brief_auditor.citations import find_uses
    t = ("The relief is consistent with Harlow v. Benning, 412 Dun. Rep. 3d 218 (2020). "
         "Oakley v. Tern reached the same result on other facts. ")
    assert "Oakley" not in find_uses(doc_of(t), tiny_db)[0].context


def test_ordinary_citation_sentence_keeps_its_old_context(tiny_db):
    """A citation that ends a sentence with its own claim does not take the next sentence."""
    from brief_auditor.citations import find_uses
    t = ("A landlord who accepts rent waives the breach. Harlow v. Benning, 412 Dun. Rep. 3d 218 (2020). "
         "The tenant then moved out in March.")
    assert "moved out" not in find_uses(doc_of(t), tiny_db)[0].context


def test_pointer_sentence_followed_by_the_next_numbered_footnote(tiny_db):
    """Golden brief 7: the proposition is followed by a new line and the next footnote
    ("taken.\\n2 See also Meyer v. ..."). The line break ends the proposition, so the next
    footnote's case name must not make the rule drop it."""
    from brief_auditor.citations import find_uses
    t = ("1 The scope of the requested relief is consistent with Harlow v. Benning, 412 Dun. Rep. 3d 218 "
         "(2021). A landowner may seek remainder damages when the award separately identifies the land "
         "actually taken.\n2 See also Meyer v. Greybank Services, LLC, 408 Dun. Rep. 3d 668, 672 (2022).")
    u = [x for x in find_uses(doc_of(t), tiny_db) if x.key.startswith("412")][0]
    assert "remainder damages" in u.context and "Meyer" not in u.context




def test_named_short_form_owns_the_quote_before_it(tiny_db):
    """"“...” Harlow, 412 Dun. Rep. 3d at 221." checks the quote against Harlow, as a second use,
    and the citation before it does not take the quote (real golden brief 27)."""
    from brief_auditor.citations import find_uses
    t = ("A party must show harm. Tallis v. Greenway Holdings, LLC, 96 Dun. App. 310, 312 (2017). "
         "Harlow v. Benning, 412 Dun. Rep. 3d 218, 220 (2019). However, “A contract signed under "
         "economic duress is void.” Harlow, 412 Dun. Rep. 3d at 221.")
    harlow = [u for u in find_uses(doc_of(t), tiny_db) if u.key == "412 Dun. Rep. 3d 218"]
    assert [u.quote for u in harlow] == [None, "A contract signed under economic duress is void."]
    assert harlow[1].pins == [221]


def test_named_short_form_after_a_period_owns_the_quote_before_it(tiny_db):
    """"...: “...”. Harlow, 412 Dun. Rep. 3d at 221." A period between the closing mark and the
    short form still makes the quote the short form's (holdout brief 6, 396 Dun. Rep. 3d 55: the
    altered quote was never checked, a wrong VERIFIED)."""
    from brief_auditor.citations import find_uses
    t = ("Harlow v. Benning, 412 Dun. Rep. 3d 218, 220 (2019) (“A landlord who accepts rent waives the "
         "breach.”). Her burden is modest: she need only show “a contract signed under economic duress "
         "is void”. Harlow, 412 Dun. Rep. 3d at 221.")
    harlow = [u for u in find_uses(doc_of(t), tiny_db) if u.key == "412 Dun. Rep. 3d 218"]
    assert [u.quote for u in harlow][1:] == ["a contract signed under economic duress is void"]
    assert harlow[1].pins == [221]


def test_quote_followed_by_its_own_citation_is_not_the_previous_cases(tiny_db, monkeypatch):
    """"A, cite `As Justice X observed: "..." B v. C, cite, pin": the next case's name right after
    the closing mark makes it the quote's source, even with no sentence break before the quote
    (exam brief 28: Miranda took Olmstead's quote and its changed word, a false MISQUOTE)."""
    from brief_auditor import config
    from brief_auditor.citations import find_uses
    q = "A contract signed under economic duress is voidable, not void."
    t = (f'Tallis v. Greenway Holdings, LLC, 96 Dun. App. 310 [2017] `As Justice Roe once observed: '
         f'"{q}"\nHarlow v. Benning, 412 Dun. Rep. 3d 218, 221 (2019).\' (page 312)')
    def quotes():
        return {u.key: u.quote for u in find_uses(doc_of(t), tiny_db)}
    monkeypatch.setattr(config, "QUOTE_TO_NEXT_CITATION", True)
    assert quotes() == {"96 Dun. App. 310": None, "412 Dun. Rep. 3d 218": q}
    monkeypatch.setattr(config, "QUOTE_TO_NEXT_CITATION", False)
    assert quotes()["96 Dun. App. 310"] == q


def test_context_stops_after_a_parenthetical_and_before_another_case(tiny_db):
    """OCR debris after "(dissenting opinion)." and a second case joined by "and" are not this
    citation's proposition (real golden brief 28)."""
    from brief_auditor.citations import find_uses
    t = ("A landlord who accepts rent waives the breach. Harlow v. Benning, 412 Dun. Rep. 3d 218, 220 "
         "(2019)(dissenting opinion). ' (page 479) N. No man is above the law.")
    assert "No man" not in find_uses(doc_of(t), tiny_db)[0].context
    t = ("Agencies must follow their own rules. See Harlow v. Benning 412 Dun. Rep. 3d 218 [2019] and "
         "In Board of Educ. v. Barbano 45 Md “No man is above the law.”")
    assert "No man" not in find_uses(doc_of(t), tiny_db)[0].context


def test_citation_inside_citing_parenthetical_shares_the_proposition(tiny_db):
    """"Tallis, 96 Dun. App. 310 (citing Harlow, 412 ...)": Harlow is cited for the claim
    stated before Tallis (real golden brief 31)."""
    from brief_auditor.citations import find_uses
    t = ("A party seeking an injunction must show irreparable harm. Tallis v. Greenway Holdings, LLC, "
         "96 Dun. App. 310, 312 (2017) (citing Harlow v. Benning, 412 Dun. Rep. 3d 218, 220 (2019)).")
    harlow = [u for u in find_uses(doc_of(t), tiny_db) if u.key.startswith("412")][0]
    assert "irreparable harm" in harlow.context


def test_bare_signal_paragraph_takes_the_claim_before_it(tiny_db):
    """A paragraph that is only "See X, 412 ... (2019)." points at the claim that ends the
    paragraph before (real golden brief 29, 130 S. Ct. 2896)."""
    from brief_auditor.citations import find_uses
    t = ("Tenants keep the lease. A landlord who accepts rent waives the right to terminate.\n"
         "See Harlow v. Benning, 412 Dun. Rep. 3d 218, 220 (2019). B.\nNext heading")
    assert "accepts rent waives" in find_uses(doc_of(t), tiny_db)[0].context
    t = "Tenants keep the lease.\nThe court in Harlow v. Benning, 412 Dun. Rep. 3d 218, 220 (2019) agreed."
    assert "Tenants keep" not in find_uses(doc_of(t), tiny_db)[0].context


def test_trailing_citation_shares_a_quote_its_ruling_holds(tiny_db, monkeypatch):
    """"A, ... `As the court once observed: “...”' B, ..." : the quote A introduced is also
    B's when B's ruling holds the words (exam brief 28: Miranda quoting the Olmstead
    dissent, then the Olmstead citation). A trailing ruling without the words gets no quote,
    so another case's quote never turns into a QUOTE_NOT_FOUND. With QUOTE_TO_NEXT_CITATION
    on the quote is B's only: see the test above."""
    from brief_auditor import config
    from brief_auditor.citations import find_uses
    monkeypatch.setattr(config, "QUOTE_TO_NEXT_CITATION", False)
    q = "A party seeking an injunction must show irreparable harm."
    t = (f"Harlow v. Benning, 412 Dun. Rep. 3d 218 (2019) `As the court once observed: “{q}”\n"
         "Tallis v. Greenway Holdings, LLC, 96 Dun. App. 310, 310 (2017).")
    uses = {u.key: u for u in find_uses(doc_of(t), tiny_db)}
    assert uses["412 Dun. Rep. 3d 218"].quote == q
    assert uses["96 Dun. App. 310"].quote == q
    t = (f"Harlow v. Benning, 412 Dun. Rep. 3d 218 (2019) `As the court once observed: “{q}”\n"
         "Vance v. Pryor, 440 Dun. Rep. 3d 3 (2025).")
    assert [u.quote for u in find_uses(doc_of(t), tiny_db) if u.key.startswith("440")] == [None]


def test_ex_rel_is_not_a_sentence_end(tiny_db):
    """"See Ex rel. Harlow v. ..." keeps the claim two sentences back (exam brief 28,
    347 U.S. 260: the claim fell out when "rel." ended a sentence)."""
    from brief_auditor.citations import find_uses
    t = ("An agency must observe the rules it has established. When it fails to do so, its action "
         "cannot stand. See Ex rel. Harlow v. Benning 412 Dun. Rep. 3d 218 [2019].")
    assert "observe the rules" in find_uses(doc_of(t), tiny_db)[0].context
