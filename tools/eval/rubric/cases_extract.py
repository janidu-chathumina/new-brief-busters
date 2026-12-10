"""Rubric scenarios, groups A and G: reading citations out of brief text.

What it is: hand-labelled scenarios for the first stage (citations.find_items).
- Group A: VALID citations printed in many shapes. Each must be found exactly once and
  resolve to the right ruling, whatever the spacing, capitals, signal words or layout.
  Some also say what name, pin pages and quote must be read next to the citation.
- Group G: things that only LOOK like a citation (statutes, dates, exhibits, law reviews,
  docket numbers, URLs ...). They must not become items. Each extra item costs 0.5 in the
  contract, so these are as important as finding the real ones. Some are pure distractor
  briefs (items=[]), some are mixed (one real citation plus a distractor).

Why the expectations are written this way: every answer comes from the contract
(docs/brief.md: "one item per cited case, and nothing else") and the rule list
(docs/matching-rules.md), decided BEFORE running the code. A scenario that fails is
either a real bug (then it carries known_gap and the expectation stays) or a wrong
expectation (then it is fixed, with a comment saying why).

The rulings used (see db.py): Harlow v. Benning 412 Dun. Rep. 3d 218 (= 112 Dun. App. 119),
Soames v. Webb 290 Dun. Rep. 3d 15, Tolliver v. Marsh 295 Dun. Rep. 3d 60,
Sorrel v. Dane 280 Dun. Rep. 3d 12, Tallis v. Greenway Holdings 96 Dun. App. 310.
"""
from __future__ import annotations

from .model import ExpectedItem, Scenario

HARLOW_KEY = "412 Dun. Rep. 3d 218"
HARLOW_NAME = "Harlow v. Benning"
# Two sentences that really are on page 219 of Harlow (used where a quote is needed).
Q_VOIDABLE = "A contract signed under economic duress is voidable, not void."


def harlow(**kw) -> ExpectedItem:
    """The expected item for Harlow v. Benning, with any extra expectations."""
    return ExpectedItem(HARLOW_KEY, record="harlow", **kw)


def only_harlow(brief: str, id_: str, desc: str, category: str = "A", **kw) -> Scenario:
    """A scenario where the brief holds exactly one item, Harlow (name/pins/quote optional)."""
    item_kw = {k: kw.pop(k) for k in ("name", "pins", "quote", "uses", "codes_include", "codes_exclude") if k in kw}
    return Scenario(id_, category, desc, brief, [harlow(**item_kw)], **kw)


SCENARIOS: list[Scenario] = [
    # ===================================================================== group A
    only_harlow(
        "The lease was terminated lawfully. Harlow v. Benning, 412 Dun. Rep. 3d 218 (Dun. 2019).",
        "A01-plain-valid", "The plainest valid citation is found once and resolves to Harlow.",
        name=HARLOW_NAME, uses=1, codes_include=("NAME_MATCH",), rules=("E1", "L1", "E10"), core=True),
    only_harlow(
        "Waiver applies here. Harlow v. Benning, 412 Dun.Rep.3d 218.",
        "A02-no-spaces-in-reporter",
        "No spaces inside the reporter (Dun.Rep.3d): spacing is free (E1), the lookup key ignores dots and spaces (L1).",
        rules=("E1", "L1")),
    only_harlow(
        "Waiver applies here. HARLOW V. BENNING, 412 DUN. REP. 3D 218.",
        "A03-all-caps-reporter",
        "An all-capitals reporter (3D) still finds Harlow: capitals do not matter in the key (L1).",
        rules=("E1", "L1")),
    only_harlow(
        "Waiver applies here. Harlow v. Benning,  412   Dun.  Rep.  3d   218.",
        "A04-double-spaces",
        "Runs of spaces between the tokens are free (E1): still one Harlow item.",
        rules=("E1",)),
    only_harlow(
        "Waiver applies here. Harlow v. Benning, 412 Dun. Rep. 3d 218.",
        "A05-nonbreaking-spaces",
        "Non-breaking spaces (as a word processor or PDF writes them) between tokens count as spaces (E1).",
        rules=("E1",)),
    only_harlow(
        "Waiver applies here. Harlow v. Benning, 412 Dun.\nRep. 3d 218.",
        "A06-line-break-in-reporter",
        "A PDF line break inside the reporter must not hide the citation (E1, brief.md: 'a citation may be split across a line break').",
        rules=("E1",), core=True),
    only_harlow(
        "Waiver applies. Harlow v. Benning, 412 Dun. Rep. 3d 218, 112 Dun. App. 119 (Dun. 2019).",
        "A07-parallel-citation",
        "A parallel citation is the same ruling and the same item (brief.md, G1): one item, two uses.",
        uses=2, rules=("G1", "L1"), core=True),
    only_harlow(
        "Harlow v. Benning, 412 Dun. Rep. 3d 218, 219, controls. The rule was repeated in Harlow v. Benning, "
        "412 Dun. Rep. 3d 218, 220. Finally, Harlow v. Benning, 412 Dun. Rep. 3d 218, 221, confirms it.",
        "A08-same-case-three-times",
        "The same case cited three times is one item with three uses (one item per cited case).",
        uses=3, rules=("G1",), core=True),
    Scenario(
        "A09-string-cite-two-cases", "A",
        "A string cite of two DIFFERENT cases gives two items (a string cite adds no item only for a case already cited).",
        "See Harlow v. Benning, 412 Dun. Rep. 3d 218; Soames v. Webb, 290 Dun. Rep. 3d 15.",
        [harlow(name=HARLOW_NAME),
         ExpectedItem("290 Dun. Rep. 3d 15", record="soames", name="Soames v. Webb")],
        rules=("G1", "E10"), core=True),
    only_harlow(
        "Harlow v. Benning, 412 Dun. Rep. 3d 218, 219. Id. at 220. Later: 412 Dun. Rep. 3d at 220.",
        "A10-id-and-short-form-add-nothing",
        "'Id. at 220' and the short form '412 Dun. Rep. 3d at 220' have no first page, so they add no item (E8).",
        uses=1, rules=("E8",), core=True),
    only_harlow(
        "The court so held. Harlow v. Benning, 412 Dun. Rep. 3d 218 (Dun. 2019).",
        "A11-court-and-year-suffix",
        "A court-and-year parenthetical after the citation is ignored (brief.md: court and year are ignored).",
        name=HARLOW_NAME, rules=("E1",)),
    only_harlow(
        "The argument is settled.\n\n1 See Harlow v. Benning, 412 Dun. Rep. 3d 218, 219.\n2 Id. at 220.",
        "A12-citation-in-footnote",
        "A citation printed in a footnote line counts like body text (brief.md); 'Id.' in the next footnote adds nothing.",
        uses=1, rules=("E1", "E8")),
    only_harlow(
        "As the court explained:\n\n    “A contract signed under economic duress is voidable, not void.”\n"
        "    Harlow v. Benning, 412 Dun. Rep. 3d 218, 219.\n\nThat is the rule.",
        "A13-citation-after-block-quote",
        "A citation under an indented block quote is found, and the block quote is its quote (E11).",
        quote=Q_VOIDABLE, name=HARLOW_NAME, rules=("E1", "E11")),
    only_harlow(
        "See Harlow v. Benning, 412 Dun. Rep. 3d 218, 219.",
        "A14-pin-comma", "Pin form ', 219' reads pin page 219 (E9).",
        pins=[219], name=HARLOW_NAME, rules=("E9",)),
    only_harlow(
        "See Harlow v. Benning, 412 Dun. Rep. 3d 218, at 219.",
        "A15-pin-comma-at", "Pin form ', at 219' reads pin page 219 (E9).",
        pins=[219], rules=("E9",)),
    only_harlow(
        "See Harlow v. Benning, 412 Dun. Rep. 3d 218, 219-20.",
        "A16-pin-short-range",
        "Pin range '219-20' means pages 219 and 220 (E9: short range end borrows the leading digits).",
        pins=[219, 220], rules=("E9",)),
    only_harlow(
        "See Harlow v. Benning, 412 Dun. Rep. 3d 218, 219, 221.",
        "A17-pin-several",
        "Several pins '219, 221' are read as two separate pages, not as a range and not as a new citation (E9).",
        pins=[219, 221], rules=("E9",)),
    Scenario(
        "A18-signal-see-and-see-also", "A",
        "The signal words 'See' and 'See also' are not part of the case name (E10).",
        "See Harlow v. Benning, 412 Dun. Rep. 3d 218. See also Soames v. Webb, 290 Dun. Rep. 3d 15.",
        [harlow(name=HARLOW_NAME),
         ExpectedItem("290 Dun. Rep. 3d 15", record="soames", name="Soames v. Webb")],
        rules=("E10",)),
    Scenario(
        "A19-signal-cf-butsee-accord", "A",
        "The signal words 'Cf.', 'But see' and 'Accord' are not part of the case name (E10).",
        "Cf. Tolliver v. Marsh, 295 Dun. Rep. 3d 60. But see Sorrel v. Dane, 280 Dun. Rep. 3d 12. "
        "Accord Tallis v. Greenway Holdings, LLC, 96 Dun. App. 310.",
        [ExpectedItem("295 Dun. Rep. 3d 60", record="tolliver", name="Tolliver v. Marsh"),
         ExpectedItem("280 Dun. Rep. 3d 12", record="sorrel", name="Sorrel v. Dane"),
         ExpectedItem("96 Dun. App. 310", record="tallis", name="Tallis v. Greenway Holdings, LLC")],
        rules=("E10",)),
    Scenario(
        "A20-name-not-stolen-across-a-citation", "A",
        "Another citation sits between a name and the next citation: the second citation has NO name "
        "(E10: 'None if another citation-shaped text sits between'). Stealing Soames v. Webb for Harlow would "
        "give a false WRONG_NAME.",
        "Soames v. Webb, 290 Dun. Rep. 3d 15, is the starting point. The waiver rule follows from it. "
        "412 Dun. Rep. 3d 218, 219.",
        [ExpectedItem("290 Dun. Rep. 3d 15", record="soames", name="Soames v. Webb"),
         harlow(name=None, codes_exclude=("NAME_MISMATCH",))],
        rules=("E10",)),
    Scenario(
        "A21-name-too-far-from-cite", "A",
        "The case name is more than 400 characters before the citation: no name is read (E10). A far-away name "
        "may belong to some other sentence, so no name is the safe answer.",
        "Harlow v. Benning is the leading case. " + ("The tenant argued the point at length and the court considered it. " * 8)
        + "The rule is at 412 Dun. Rep. 3d 218, 219.",
        [harlow(name=None)], rules=("E10",)),
    only_harlow(
        "“A contract signed under economic duress is voidable, not void.” Harlow v. Benning, 412 Dun. Rep. 3d 218, 219.",
        "A22-quote-before-cite",
        "A quote printed before the citation is that citation's quote (E11).",
        quote=Q_VOIDABLE, pins=[219], name=HARLOW_NAME, codes_include=("QUOTE_EXACT",), rules=("E11",)),
    only_harlow(
        "Harlow v. Benning, 412 Dun. Rep. 3d 218, 219 (holding that “a contract signed under economic duress is "
        "voidable, not void”).",
        "A23-quote-in-holding-parenthetical",
        "With no quote before the citation, a '(holding that \"...\")' parenthetical right after it is the quote (E11).",
        quote="a contract signed under economic duress is voidable, not void", rules=("E11",)),
    only_harlow(
        "The court said “the tenant need not prove intent” and also “A contract signed under economic duress is "
        "voidable, not void.” Harlow v. Benning, 412 Dun. Rep. 3d 218, 219.",
        "A24-two-quotes-last-wins",
        "Two quotes before one citation: the LAST one (closest to the citation) is the quote (E11).",
        quote=Q_VOIDABLE, rules=("E11",)),
    only_harlow(
        "The court called it \"void.\" Harlow v. Benning, 412 Dun. Rep. 3d 218, 219.",
        "A25-quote-too-short",
        "A quoted text shorter than 8 characters ('void.') is not a quote (E11 minimum 8): no quote, no QUOTE finding.",
        quote=None, rules=("E11",)),
    only_harlow(
        "\"A contract signed under economic duress is voidable, not void.\" Harlow v. Benning, 412 Dun. Rep. 3d 218, 219.",
        "A26-straight-quotes",
        "Straight double quotes delimit the quote just like curly ones (E11).",
        quote=Q_VOIDABLE, rules=("E11",)),

    # ===================================================================== group G
    Scenario(
        "G01-statute-usc-pure", "G",
        "A federal statute is not a citation to a ruling and is not an item (E3, brief.md).",
        "The plaintiff sues under 42 U.S.C. § 1983 for deprivation of rights.",
        [], must_not_items=("42 U.S.C.",), rules=("E3",), core=True),
    Scenario(
        "G02-statute-usc-mixed", "G",
        "One real citation plus a statute: only the real one is an item.",
        "Plaintiff sues under 42 U.S.C. 1983. Harlow v. Benning, 412 Dun. Rep. 3d 218, 219, controls.",
        [harlow()], must_not_items=("42 U.S.C.",), rules=("E3",), core=True),
    Scenario(
        "G03-regulation-cfr", "G",
        "A federal regulation (no section sign) is not an item (E3).",
        "The employer violated 29 C.F.R. 1910.1200 by failing to label the containers.",
        [], must_not_items=("29 C.F.R.",), rules=("E3",)),
    Scenario(
        "G04-statutes-at-large", "G",
        "'15 Stat. 101' is a Statutes at Large cite, not a ruling (E3).",
        "The act, 15 Stat. 101, was passed after the war.",
        [], must_not_items=("15 Stat.",), rules=("E3",)),
    Scenario(
        "G05-dunmore-code-section", "G",
        "A state code section with a section sign is not an item (E3).",
        "The lease is void under Dun. Code § 12-301 and under Dun. Code § 12 Dun. 5.",
        [], must_not_items=("Dun. Code",), rules=("E3",)),
    Scenario(
        "G06-code-ann-number-looks-like-volume", "G",
        "'Dun. Code Ann. 12 Dun. 5': the statute name directly before the number makes 12 a title, not a volume "
        "(E13). Mixed with a real citation so a lost real item shows too.",
        "See Dun. Code Ann. 12 Dun. 5. See also Harlow v. Benning, 412 Dun. Rep. 3d 218.",
        [harlow()], must_not_items=("12 Dun. 5",), rules=("E13",)),
    Scenario(
        "G07-restatement-section", "G",
        "A Restatement section is a secondary source, not an item (E3).",
        "The rule appears in Restatement (Second) of Contracts § 12 and is widely followed.",
        [], must_not_items=("Restatement",), rules=("E3",)),
    Scenario(
        "G08-restatement-number-before-reporter", "G",
        "'Restatement (Second) of Contracts 12 Dun. 3': no section sign, but the Restatement name directly "
        "before the number means it is not a volume (E13).",
        "See Restatement (Second) of Contracts 12 Dun. 3; Harlow v. Benning, 412 Dun. Rep. 3d 218.",
        [harlow()], must_not_items=("12 Dun. 3",), rules=("E13",)),
    Scenario(
        "G09-law-review-harvard", "G",
        "A law-review article is a secondary source and not an item (E3).",
        "Scholars agree. See 88 Harv. L. Rev. 12 (1974).",
        [], must_not_items=("Harv. L. Rev.",), rules=("E3",)),
    Scenario(
        "G10-law-review-dunmore-and-case", "G",
        "A Dunmore law journal cite ('5 Dun. L.J. 40') next to a real case: only the case is an item.",
        "Harlow v. Benning, 412 Dun. Rep. 3d 218; see also 5 Dun. L.J. 40 (2001).",
        [harlow()], must_not_items=("Dun. L.J.",), rules=("E3",)),
    Scenario(
        "G11-date-day-month-year", "G",
        "'12 Dec. 2019' reads as volume 12, reporter 'Dec.', page 2019. A date is never a citation (E4).",
        "The contract was signed on 12 Dec. 2019 and breached on 3 Mar. 2020.",
        [], must_not_items=("12 Dec.", "3 Mar."), rules=("E4",), core=True),
    Scenario(
        "G12-date-mixed", "G",
        "A date next to a real citation: only the case is an item (E4).",
        "On 12 Dec. 2019 the tenant paid rent. Harlow v. Benning, 412 Dun. Rep. 3d 218, 219, says that waives the breach.",
        [harlow()], must_not_items=("12 Dec.",), rules=("E4",), core=True),
    Scenario(
        "G13-exhibit-abbreviation", "G",
        "'Ex. 12' and 'Exhibit 3 Ex. 12' are exhibit references and not items (E5).",
        "The lease is at Ex. 12. See Exhibit 3 Ex. 12 for the notice.",
        [], must_not_items=("Ex. 12",), rules=("E5",)),
    Scenario(
        "G14-exhibit-digit-before", "G",
        "'3 Ex. 12' (a number before the exhibit word) is not a volume and reporter (E5).",
        "Compare 3 Ex. 12 with the letter. Harlow v. Benning, 412 Dun. Rep. 3d 218.",
        [harlow()], must_not_items=("3 Ex. 12",), rules=("E5",)),
    Scenario(
        "G15-american-jurisprudence", "G",
        "'18 Am. Jur. 2d Contracts 12' is an encyclopedia, a secondary source (E5).",
        "The general rule is stated in 18 Am. Jur. 2d Contracts 12.",
        [], must_not_items=("Am. Jur.",), rules=("E5",)),
    Scenario(
        "G16-federal-rule", "G",
        "'Fed. R. Civ. P. 12' is a procedural rule, not a ruling.",
        "The motion is brought under Fed. R. Civ. P. 12 and Fed. R. Civ. P. 56.",
        [], must_not_items=("Fed. R. Civ. P.",), rules=("E3",)),
    Scenario(
        "G17-docket-number", "G",
        "A docket number 'No. 12-345' is not a citation.",
        "This appeal is in Case No. 12-345 before the court. Harlow v. Benning, 412 Dun. Rep. 3d 218.",
        [harlow()], must_not_items=("No. 12-345",), rules=("E1",)),
    Scenario(
        "G18-westlaw-cite", "G",
        "A Westlaw cite '2019 WL 1234567' is a database cite, not a reporter citation the database holds, "
        "and the brief says only rulings in the case database are items.",
        "The unpublished order, 2019 WL 1234567, is to the same effect.",
        [], must_not_items=("2019 WL",), rules=("E6",)),
    Scenario(
        "G19-record-cites", "G",
        "Record cites ('R. 12', 'Tr. 45') point into the trial record, not at a ruling.",
        "The tenant testified that he paid late (R. 12; Tr. 45) and again in March (Tr. 88).",
        [], must_not_items=("R. 12", "Tr. 45"), rules=("E1",)),
    Scenario(
        "G20-street-address", "G",
        "A street address '123 N. Main St. 45' has the shape number + abbreviation + number but is not a citation.",
        "The premises are at 123 N. Main St. 45 in Dunmore City.",
        [], must_not_items=("123 N. Main",), rules=("E1",)),
    Scenario(
        "G21-phone-and-zip", "G",
        "A phone number and a zip code are not citations.",
        "Contact counsel at (555) 123-4567 or 555-987-6543, Dunmore, DN 54321.",
        [], must_not_items=("555",), rules=("E1",)),
    Scenario(
        "G22-page-range-pp", "G",
        "'pp. 12-45' is a page range of the brief itself, not a citation.",
        "See the discussion at pp. 12-45 above. Harlow v. Benning, 412 Dun. Rep. 3d 218.",
        [harlow()], must_not_items=("pp. 12",), rules=("E1",)),
    Scenario(
        "G23-section-sign-before-volume", "G",
        "'§ 12 Dun. 5': a section sign within 3 characters before the number means a section, not a volume (E3).",
        "The statute (§ 12 Dun. 5) governs. Harlow v. Benning, 412 Dun. Rep. 3d 218.",
        [harlow()], must_not_items=("12 Dun. 5",), rules=("E3",)),
    Scenario(
        "G24-citation-in-url", "G",
        "A citation-like string inside a URL is not a printed citation (brief.md: hyperlinks are not authoritative). "
        "The real citation printed in the text is the only item.",
        "More at https://example.org/290-dun-rep-3d-15 and https://example.org/cases/295_Dun._Rep._3d_60. "
        "Harlow v. Benning, 412 Dun. Rep. 3d 218.",
        [harlow()], must_not_items=("290-dun-rep-3d-15", "295_Dun"), rules=("E1",)),
    Scenario(
        "G25-id-alone", "G",
        "'Id.' by itself (no number) is a short form and adds no item (E8).",
        "Harlow v. Benning, 412 Dun. Rep. 3d 218, 219. Id. Id. at 220. Ibid.",
        [harlow(uses=1)], must_not_items=("Id.",), rules=("E8",)),
    Scenario(
        "G26-table-of-authorities-line", "G",
        "A table-of-authorities style line repeats a case already cited and lists page numbers after dot leaders. "
        "The leader pages ('3, 5, 9') and the repeat add no new item (brief.md: tables of authorities add no items).",
        "Harlow v. Benning, 412 Dun. Rep. 3d 218, 219, is controlling.\n\n"
        "Table of authorities\nHarlow v. Benning, 412 Dun. Rep. 3d 218 .......... 3, 5, 9\n"
        "42 U.S.C. 1983 .......... 2\n",
        [harlow()], must_not_items=("42 U.S.C.", "3, 5, 9"), rules=("G1", "E3")),
]
