"""Rubric scenarios, groups B, C, D and I: lookup, names, pins and database oddities.

What it is: hand-labelled scenarios. Each one is a short brief text plus the RIGHT answer
(which cited cases exist, which ruling each resolves to, which findings must or must not
appear). The expected answers were decided from docs/brief.md and docs/matching-rules.md
BEFORE the code was run; where the code disagrees and the code is wrong, the scenario
keeps the right answer and carries a known_gap tag.

Groups:
- B  NOT FOUND / FABRICATED: citations that match no ruling, near misses that must never
     be matched to the nearest number, and citations that look like a near miss but are
     real rulings (same page in another volume).
- C  NAMES: the case name printed before a real citation (NAME_MATCH / NAME_MISMATCH).
- D  PINS AND PAGES: a quote from the ruling plus a pin cite (PAGE_OK, PAGE_MISMATCH ...).
- I  DATABASE-SIDE ODDITIES: small special databases with strange records. Principle:
     never crash, never invent a match.

Harlow v. Benning (412 Dun. Rep. 3d 218) is the workhorse: its text has page markers
*218 to *221, the holding sentence sits on page 219 and one sentence crosses the break
from 219 to 220 (see db.py).
"""
from __future__ import annotations

from .db import RECORDS, _rec, build_db
from .model import ExpectedItem, Scenario

HARLOW = "412 Dun. Rep. 3d 218"

# Sentences from the Harlow ruling (copied from db.py, so QUOTE_EXACT is expected).
HOLDING = ("We hold that a landlord who accepts rent after a known breach waives the right "
           "to terminate the lease for that breach.")  # page 219
CROSSING = ("Acceptance of rent after notice of the breach is conduct that is inconsistent "
            "with an intent to terminate and so it operates as a waiver.")  # pages 219-220
ON_218 = "We granted review to decide whether a landlord who accepts rent after a known breach may still terminate the lease."
ON_221 = ("A lease may be terminated at once when the breach goes to the root of the "
          "agreement and the tenant has been told so in writing.")  # page 221
STAR_SENTENCE = ("The tenant, Benning, stopped paying for repairs in 2016. The landlord, "
                 "Harlow, kept accepting rent for eight months.")  # page 218, has a stray star

NAME_CODES = ("NAME_MATCH", "NAME_MISMATCH", "NAME_UNSURE")
PAGE_CODES = ("PAGE_OK", "PAGE_MISMATCH", "PIN_OUT_OF_RANGE", "PAGE_UNCHECKED")


def _small(*records: dict):
    """A function that builds a small special database from the given records."""
    return lambda: build_db(list(records))


def _harlow(**kw) -> ExpectedItem:
    """The expected Harlow item, with whatever extra expectations the scenario adds."""
    return ExpectedItem(HARLOW, record="harlow", **kw)


def _fake(key: str, **kw) -> ExpectedItem:
    """An expected item with no ruling behind it: must be NOT_FOUND."""
    kw.setdefault("codes_include", ("NOT_FOUND",))
    return ExpectedItem(key, record=None, **kw)


def _pin_brief(quote: str, pin_text: str) -> str:
    """A one-sentence brief: a quote from Harlow followed by its citation and pin text."""
    return (f'The court held that "{quote}" '
            f"Harlow v. Benning, 412 Dun. Rep. 3d 218{pin_text} (2019).")


def _name_brief(name: str, cite: str = HARLOW) -> str:
    """A brief that prints a case name right before a citation."""
    return f"The rule is settled. {name}, {cite} (2019)."


SCENARIOS: list[Scenario] = [
    # ================================================================== B: NOT FOUND
    Scenario("B01-page-off-by-one", "B",
             "Right reporter, page one too high: 219 is not 218. Never match the nearest number.",
             "A landlord who accepts rent waives the breach. Harlow v. Benning, 412 Dun. Rep. 3d 219 (2019).",
             [_fake("412 Dun. Rep. 3d 219", name="Harlow v. Benning")],
             rules=("L4",), core=True),
    Scenario("B02-wrong-volume", "B",
             "Volume 411 instead of 412: no such ruling.",
             "A landlord who accepts rent waives the breach. See 411 Dun. Rep. 3d 218 (2019).",
             [_fake("411 Dun. Rep. 3d 218")], rules=("L4",)),
    Scenario("B03-page-zero", "B",
             "Page 0 cannot be a real first page. Reported as a citation with no ruling (an AI "
             "tool printed it as if real); contract is silent, a fabricated cite is flagged.",
             "A landlord who accepts rent waives the breach. See 412 Dun. Rep. 3d 0 (2019).",
             [_fake("412 Dun. Rep. 3d 0")], rules=("L4",)),
    Scenario("B04-six-digit-page", "B",
             "A 6-digit page is not a citation shape (rule E2: the page must not run on into "
             "another digit); nothing should be reported.",
             "A landlord who accepts rent waives the breach. See 412 Dun. Rep. 3d 123456 (2019).",
             [], rules=("E2",)),
    Scenario("B05-unknown-reporter-plausible-name", "B",
             "An unknown reporter with a plausible case name: still a citation, no ruling behind it.",
             "The tenant keeps possession. Quimby v. Strand, 55 Mor. Ct. App. 2d 45 (2015).",
             [_fake("55 Mor. Ct. App. 2d 45")], rules=("E1", "L4")),
    Scenario("B06-invented-reporter", "B",
             "An invented reporter (`Xyz. Rptr. 5th`): found by the generic reporter shape, then NOT_FOUND.",
             "The tenant keeps possession. See 77 Xyz. Rptr. 5th 100 (2015).",
             [_fake("77 Xyz. Rptr. 5th 100")], rules=("E1", "L4")),
    Scenario("B07-real-style-reporter-wrong-numbers", "B",
             "F.3d is a reporter in the database (123 F.3d 456); 124 F.3d 456 is not a ruling.",
             "A bank bears the loss on a forged check. See 124 F.3d 456 (1998).",
             [_fake("124 F.3d 456")], rules=("L4",)),
    Scenario("B08-same-page-other-volume-dorrit", "B",
             "413 Dun. Rep. 3d 218 IS a real ruling (Dorrit v. Hale), not Harlow. The brief "
             "wrongly names Harlow, so the right answer is dorrit with a name mismatch.",
             "The rule is settled. Harlow v. Benning, 413 Dun. Rep. 3d 218 (2011).",
             [ExpectedItem("413 Dun. Rep. 3d 218", record="dorrit",
                           codes_include=("NAME_MISMATCH",), codes_exclude=("NOT_FOUND", "NAME_MATCH"))],
             rules=("L1", "M1")),
    Scenario("B09-same-volume-page-other-reporter-fenwick", "B",
             "412 Dun. App. 218 IS a real ruling (Fenwick v. Roe): same volume and page as "
             "Harlow, other reporter. It must not resolve to Harlow and is not fabricated.",
             "A driver who runs a red light is negligent. Fenwick v. Roe, 412 Dun. App. 218 (2012).",
             [ExpectedItem("412 Dun. App. 218", record="fenwick",
                           codes_include=("NAME_MATCH",), codes_exclude=("NOT_FOUND",))],
             rules=("L1",), core=True),
    Scenario("B10-unavailable-ruling", "B",
             "A cite to the ruling whose text is not available: it exists, but cannot be checked.",
             "The sale was void. Ostrander v. Kell, 420 Dun. Rep. 3d 77 (2020).",
             [ExpectedItem("420 Dun. Rep. 3d 77", record="ostrander",
                           codes_include=("UNAVAILABLE",), codes_exclude=("NOT_FOUND",))],
             rules=("L1",)),
    Scenario("B11-fabricated-cite-twice", "B",
             "The same fabricated citation printed twice is ONE item (two uses).",
             "A landlord waives the breach. See 412 Dun. Rep. 3d 219. As noted above, "
             "412 Dun. Rep. 3d 219 settles the point.",
             [_fake("412 Dun. Rep. 3d 219", uses=2)], rules=("G1",)),
    Scenario("B12-fabricated-next-to-real", "B",
             "A fabricated citation in the same paragraph as a real one: two items, only one fake.",
             "Rent accepted after a breach waives it. Harlow v. Benning, 412 Dun. Rep. 3d 218 (2019). "
             "Rent paid under protest does not. Quimby v. Strand, 412 Dun. Rep. 3d 230 (2020).",
             [_harlow(codes_exclude=("NOT_FOUND",)), _fake("412 Dun. Rep. 3d 230")],
             rules=("G1", "L4")),
    # CORRECTED on review (was: "one item"). The contract says a parallel citation is a
    # citation to a case ALREADY cited. `301 Dun. Rep. 3d 40` matches no ruling, so it is
    # not a parallel of anything: it is its own (fabricated) citation, and `90 Dun. App.
    # 500` is Marlow. Merging them could hide a planted FABRICATED_CASE.
    Scenario("B13-unknown-first-cite-before-known-parallel", "B",
             "Marlow v. Tate printed with a wrong first citation (301 instead of 300) and the "
             "right parallel `90 Dun. App. 500`: two items. The wrong cite matches no ruling, so "
             "it is its own fabricated citation; the parallel resolves to marlow.",
             "Silence about a known defect is fraud. Marlow v. Tate, 301 Dun. Rep. 3d 40, 90 Dun. App. 500 (2014).",
             [ExpectedItem("301 Dun. Rep. 3d 40", record=None, codes_include=("NOT_FOUND",)),
              ExpectedItem("90 Dun. App. 500", record="marlow", codes_exclude=("NOT_FOUND",))],
             rules=("G1", "L1", "L4")),
    Scenario("B14-real-name-wrong-page-by-two", "B",
             "A real case name does not rescue a wrong page: Harlow v. Benning at page 220 "
             "is not a ruling (never match the nearest number).",
             "The rule is settled. Harlow v. Benning, 412 Dun. Rep. 3d 220 (2019).",
             [_fake("412 Dun. Rep. 3d 220", name="Harlow v. Benning")],
             rules=("L4",), core=True),
    Scenario("B15-transposed-digits", "B",
             "Digits swapped (281 for 218): no ruling.",
             "The rule is settled. Harlow v. Benning, 412 Dun. Rep. 3d 281 (2019).",
             [_fake("412 Dun. Rep. 3d 281")], rules=("L4",)),
    Scenario("B16-wrong-series", "B",
             "`Dun. Rep. 2d` is not `Dun. Rep. 3d`: the series is part of the reporter.",
             "The rule is settled. Harlow v. Benning, 412 Dun. Rep. 2d 218 (2019).",
             [_fake("412 Dun. Rep. 2d 218")], rules=("L1", "L4")),
    Scenario("B17-real-name-wrong-volume", "B",
             "Vance v. Pryor is real at 440; volume 441 is not a ruling.",
             "The rule changed. Vance v. Pryor, 441 Dun. Rep. 3d 3 (2025).",
             [_fake("441 Dun. Rep. 3d 3")], rules=("L4",)),
    Scenario("B18-fabricated-with-quote-and-pin", "B",
             "A fabricated citation with a quote and a pin: only NOT_FOUND, nothing to compare.",
             'The court held that "a landlord may always terminate the lease at will." '
             "Quimby v. Strand, 412 Dun. Rep. 3d 230, 231 (2020).",
             [_fake("412 Dun. Rep. 3d 230", codes_exclude=("QUOTE_EXACT", "PAGE_OK", "PAGE_MISMATCH"))],
             rules=("L4",)),

    # ================================================================== C: NAMES
    Scenario("C01-name-exact", "C",
             "The printed name is exactly the ruling's name.",
             _name_brief("Harlow v. Benning"),
             [_harlow(name="Harlow v. Benning", codes_include=("NAME_MATCH",),
                      codes_exclude=("NAME_MISMATCH", "NAME_UNSURE"))],
             rules=("E10", "M1"), core=True),
    Scenario("C02-name-reversed", "C",
             "Parties reversed (Benning v. Harlow) is a match, never a mismatch (rule M3).",
             _name_brief("Benning v. Harlow"),
             [_harlow(name="Benning v. Harlow", codes_include=("NAME_MATCH",),
                      codes_exclude=("NAME_MISMATCH",))],
             rules=("M3",), core=True),
    Scenario("C03-name-reversed-abbreviated", "C",
             "Reversed AND abbreviated: `Dep't of Labor v. Nat'l Ins. Ass'n` for "
             "`Nat'l Ins. Ass'n v. Dep't of Labor`.",
             _name_brief("Dep't of Labor v. Nat'l Ins. Ass'n", "330 Dun. Rep. 3d 100"),
             [ExpectedItem("330 Dun. Rep. 3d 100", record="natl", codes_include=("NAME_MATCH",),
                           codes_exclude=("NAME_MISMATCH",))],
             rules=("M1", "M3")),
    Scenario("C04-name-spelled-out", "C",
             "The name spelled out in full, same order, for a ruling named with abbreviations.",
             _name_brief("National Insurance Association v. Department of Labor", "330 Dun. Rep. 3d 100"),
             [ExpectedItem("330 Dun. Rep. 3d 100", record="natl", codes_include=("NAME_MATCH",),
                           codes_exclude=("NAME_MISMATCH",))],
             rules=("M1",)),
    Scenario("C05-name-spelled-out-reversed", "C",
             "Spelled out AND reversed: `Department of Labor v. National Insurance Association`.",
             _name_brief("Department of Labor v. National Insurance Association", "330 Dun. Rep. 3d 100"),
             [ExpectedItem("330 Dun. Rep. 3d 100", record="natl", codes_include=("NAME_MATCH",),
                           codes_exclude=("NAME_MISMATCH",))],
             rules=("M1", "M3")),
    Scenario("C06-name-without-llc", "C",
             "`Tallis v. Greenway Holdings` for `Tallis v. Greenway Holdings, LLC`: a dropped "
             "company suffix is the same case.",
             _name_brief("Tallis v. Greenway Holdings", "96 Dun. App. 310"),
             [ExpectedItem("96 Dun. App. 310", record="tallis", codes_include=("NAME_MATCH",),
                           codes_exclude=("NAME_MISMATCH",))],
             rules=("M1",)),
    Scenario("C07-name-all-caps", "C",
             "The name printed in capitals (as in a caption).",
             _name_brief("HARLOW v. BENNING"),
             [_harlow(codes_include=("NAME_MATCH",), codes_exclude=("NAME_MISMATCH",))],
             rules=("M1",)),
    Scenario("C08-one-party-wrong", "C",
             "One party right, the other wrong (`Harlow v. Prescott`): a wrong name.",
             _name_brief("Harlow v. Prescott"),
             [_harlow(name="Harlow v. Prescott", codes_include=("NAME_MISMATCH",),
                      codes_exclude=("NAME_MATCH",))],
             rules=("M1", "M3"), core=True),
    Scenario("C09-name-totally-different", "C",
             "A totally different name for a real citation.",
             _name_brief("Whitcombe v. Aldous"),
             [_harlow(codes_include=("NAME_MISMATCH",), codes_exclude=("NAME_MATCH",))],
             rules=("M1",)),
    Scenario("C10-generic-words-hesketh-for-rusk", "C",
             "Two different cases that share generic words (Mills, Holdings, Co.): the "
             "Hesketh name cited with Rusk's citation must be a mismatch, not unsure or a match.",
             _name_brief("Hesketh Mills, Co. v. Moberly Holdings, Corp.", "330 Dun. 14"),
             [ExpectedItem("330 Dun. 14", record="rusk", codes_include=("NAME_MISMATCH",),
                           codes_exclude=("NAME_MATCH", "NAME_UNSURE"))],
             rules=("M3",)),
    Scenario("C11-generic-words-rusk-for-hesketh", "C",
             "The reverse of C10: Rusk's name cited with Hesketh's citation.",
             _name_brief("Rusk Holdings, Co. v. Jorvik Mills", "329 Dun. 88"),
             [ExpectedItem("329 Dun. 88", record="hesketh", codes_include=("NAME_MISMATCH",),
                           codes_exclude=("NAME_MATCH", "NAME_UNSURE"))],
             rules=("M3",)),
    Scenario("C12-signal-see-also", "C",
             "The signal `See also` is not part of the name.",
             "Rent accepted after a breach waives it. See also Harlow v. Benning, 412 Dun. Rep. 3d 218 (2019).",
             [_harlow(name="Harlow v. Benning", codes_include=("NAME_MATCH",))],
             rules=("E10",)),
    Scenario("C13-signal-but-see", "C",
             "The signal `But see` is not part of the name.",
             "Some courts differ. But see Harlow v. Benning, 412 Dun. Rep. 3d 218 (2019).",
             [_harlow(name="Harlow v. Benning", codes_include=("NAME_MATCH",))],
             rules=("E10",)),
    Scenario("C14-signal-cf", "C",
             "The signal `Cf.` is not part of the name.",
             "Compare the rule on leases. Cf. Harlow v. Benning, 412 Dun. Rep. 3d 218 (2019).",
             [_harlow(name="Harlow v. Benning", codes_include=("NAME_MATCH",))],
             rules=("E10",)),
    Scenario("C15-in-re-with-name", "C",
             "`In re Estate of Smith` (the database name has no `v.`): printed correctly, must "
             "not become a mismatch.",
             "A will needs two witnesses. In re Estate of Smith, 77 Dun. App. 15 (2008).",
             [ExpectedItem("77 Dun. App. 15", record="estate", codes_exclude=("NAME_MISMATCH", "NOT_FOUND"))],
             rules=("M1",)),
    Scenario("C16-in-re-without-name", "C",
             "The same ruling cited with no name at all: no name finding, no false alarm.",
             "A will needs two witnesses. See 77 Dun. App. 15 (2008).",
             [ExpectedItem("77 Dun. App. 15", record="estate", name=None, codes_exclude=NAME_CODES)],
             rules=("E10",)),
    Scenario("C17-ex-parte-with-name", "C",
             "`Ex parte Jones` (no `v.` in the database name): printed correctly, no false alarm.",
             "A prisoner may seek review. Ex parte Jones, 301 Dun. Rep. 3d 500 (2013).",
             [ExpectedItem("301 Dun. Rep. 3d 500", record="jones", codes_exclude=("NAME_MISMATCH", "NOT_FOUND"))],
             rules=("M1",)),
    Scenario("C18-ex-parte-without-name", "C",
             "Ex parte Jones cited with no name: no name finding.",
             "A prisoner may seek review. See 301 Dun. Rep. 3d 500 (2013).",
             [ExpectedItem("301 Dun. Rep. 3d 500", record="jones", name=None, codes_exclude=NAME_CODES)],
             rules=("E10",)),
    Scenario("C19-name-with-ave-inv", "C",
             "A name with `Ave.` and `Inv.` (dots that look like the end of a sentence): "
             "printed exactly, so it must be read whole and be a match.",
             "The deposit was kept. Elm Ave. Inv. Co. v. Rowe, 50 Dun. 10 (2015).",
             [ExpectedItem("50 Dun. 10", record="elm", name="Elm Ave. Inv. Co. v. Rowe",
                           codes_include=("NAME_MATCH",), codes_exclude=("NAME_MISMATCH",))],
             db=_small(_rec("elm", "Elm Ave. Inv. Co. v. Rowe", ["50 Dun. 10"], "Supreme Court of Dunmore",
                            "2015-01-01", "ELM AVE. INV. CO. v. ROWE\n*10 OPINION\nA deposit must be returned.\n")),
             rules=("E10", "M1")),
    Scenario("C20-united-states-v-12-dun-5-acres", "C",
             "`United States v. 12 Dun. 5 Acres` has a citation-shaped `12 Dun. 5` inside the "
             "case name; it is not a cited ruling. Only the Harlow cite is an item.",
             "The land was forfeited. United States v. 12 Dun. 5 Acres of Land is a different matter. "
             "Harlow v. Benning, 412 Dun. Rep. 3d 218 (2019).",
             [_harlow(name="Harlow v. Benning", codes_include=("NAME_MATCH",))],
             must_not_items=("12 Dun. 5",), rules=("E1", "E10")),
    Scenario("C21-no-name-no-finding", "C",
             "No case name printed: no NAME finding of any kind (nothing to compare).",
             "A landlord who accepts rent waives the breach. See 412 Dun. Rep. 3d 218 (2019).",
             [_harlow(name=None, codes_exclude=NAME_CODES)], rules=("E10",)),
    Scenario("C22-name-in-earlier-sentence", "C",
             "A case name in an EARLIER sentence is not the name of this citation. Attaching it "
             "would give a false NAME_MISMATCH (-0.5): no name should be read.",
             "Vance v. Pryor shows the trend. The rule on waiver is settled. See 412 Dun. Rep. 3d 218 (2019).",
             [_harlow(name=None, codes_exclude=("NAME_MISMATCH",))],
             rules=("E10",)),
    Scenario("C23-same-case-name-right-then-wrong", "C",
             "The same case cited twice, name right once and wrong once: the worst name counts.",
             "Harlow v. Benning, 412 Dun. Rep. 3d 218 (2019), controls. Later the brief says "
             "Whitcombe v. Aldous, 412 Dun. Rep. 3d 218, again.",
             [_harlow(uses=2, codes_include=("NAME_MISMATCH",))], rules=("M2",)),
    Scenario("C24-name-with-et-al", "C",
             "`et al.` after the name is not a different party.",
             _name_brief("Harlow v. Benning et al."),
             [_harlow(codes_include=("NAME_MATCH",), codes_exclude=("NAME_MISMATCH",))],
             rules=("M1",)),
    Scenario("C25-name-reversed-with-signal", "C",
             "Reversed parties after a signal word.",
             "The rule is settled. See Benning v. Harlow, 412 Dun. Rep. 3d 218 (2019).",
             [_harlow(codes_include=("NAME_MATCH",), codes_exclude=("NAME_MISMATCH",))],
             rules=("M3", "E10")),

    # ================================================================== D: PINS AND PAGES
    Scenario("D01-pin-correct", "D",
             "The holding is on page 219 and the brief pins 219.",
             _pin_brief(HOLDING, ", 219"),
             [_harlow(quote=HOLDING, pins=[219], codes_include=("QUOTE_EXACT", "PAGE_OK"),
                      codes_exclude=("PAGE_MISMATCH", "PIN_OUT_OF_RANGE"))],
             rules=("M6", "E9"), core=True),
    Scenario("D02-pin-wrong", "D",
             "The holding is on page 219, the brief pins 221: wrong page.",
             _pin_brief(HOLDING, ", 221"),
             [_harlow(quote=HOLDING, pins=[221], codes_include=("QUOTE_EXACT", "PAGE_MISMATCH"),
                      codes_exclude=("PAGE_OK",))],
             rules=("M6",), core=True),
    Scenario("D03-pin-with-at-no-comma", "D",
             "` at 219` with no comma is still a pin, and it is read (rule E9).",
             _pin_brief(HOLDING, " at 219"),
             [_harlow(quote=HOLDING, pins=[219], codes_include=("PAGE_OK",), codes_exclude=("PAGE_MISMATCH",))],
             rules=("E9",)),
    Scenario("D04-pin-range-contains-page", "D",
             "A range `219-20` contains page 219 (and short range ends are expanded).",
             _pin_brief(HOLDING, ", 219-20"),
             [_harlow(quote=HOLDING, pins=[219, 220], codes_include=("PAGE_OK",),
                      codes_exclude=("PAGE_MISMATCH",))],
             rules=("E9", "M6")),
    Scenario("D05-quote-crossing-break-pin-first-page", "D",
             "A sentence that crosses the *220 break: pin 219 (where it starts) is right.",
             _pin_brief(CROSSING, ", 219"),
             [_harlow(quote=CROSSING, pins=[219], codes_include=("QUOTE_EXACT", "PAGE_OK"),
                      codes_exclude=("PAGE_MISMATCH",))],
             rules=("M4", "M6")),
    Scenario("D06-quote-crossing-break-pin-second-page", "D",
             "The same sentence with pin 220 (where it ends) is right too.",
             _pin_brief(CROSSING, ", 220"),
             [_harlow(quote=CROSSING, pins=[220], codes_include=("QUOTE_EXACT", "PAGE_OK"),
                      codes_exclude=("PAGE_MISMATCH",))],
             rules=("M4", "M6")),
    Scenario("D07-quote-crossing-break-pin-wrong", "D",
             "The crossing sentence (pages 219-220) with pin 221: wrong page.",
             _pin_brief(CROSSING, ", 221"),
             [_harlow(quote=CROSSING, codes_include=("PAGE_MISMATCH",), codes_exclude=("PAGE_OK",))],
             rules=("M6",)),
    Scenario("D08-pin-outside-ruling", "D",
             "Pin 999 is far outside the ruling (pages 218 to 221).",
             _pin_brief(HOLDING, ", 999"),
             [_harlow(quote=HOLDING, pins=[999], codes_include=("PIN_OUT_OF_RANGE",),
                      codes_exclude=("PAGE_OK",))],
             rules=("M6",)),
    Scenario("D09-pin-in-parallel-reporter", "D",
             "A pin in the PARALLEL reporter (`112 Dun. App. 119, 120`) cannot be checked "
             "against *218 markers: PAGE_UNCHECKED, never PAGE_MISMATCH.",
             f'The court held that "{HOLDING}" Harlow v. Benning, 112 Dun. App. 119, 120 (2019).',
             [ExpectedItem("112 Dun. App. 119", record="harlow", pins=[120],
                           codes_include=("PAGE_UNCHECKED",),
                           codes_exclude=("PAGE_MISMATCH", "PIN_OUT_OF_RANGE", "PAGE_OK"))],
             rules=("M6",)),
    Scenario("D10-footnote-pin", "D",
             "A footnote pin `219 n.3`: the page is 219, the holding is there; no page alarm.",
             _pin_brief(HOLDING, ", 219 n.3"),
             [_harlow(quote=HOLDING, pins=[219], codes_include=("PAGE_OK",), codes_exclude=("PAGE_MISMATCH",))],
             rules=("E9",)),
    Scenario("D11-several-pins-one-right", "D",
             "Several pins, one of them (219) right: the quote is where one pin points.",
             _pin_brief(HOLDING, ", 219, 221"),
             [_harlow(quote=HOLDING, pins=[219, 221], codes_include=("PAGE_OK",),
                      codes_exclude=("PAGE_MISMATCH",))],
             rules=("E9", "M6")),
    Scenario("D12-several-pins-none-right", "D",
             "Several pins, none on the quote's page (219).",
             _pin_brief(HOLDING, ", 220, 221"),
             [_harlow(quote=HOLDING, pins=[220, 221], codes_include=("PAGE_MISMATCH",),
                      codes_exclude=("PAGE_OK",))],
             rules=("E9", "M6")),
    Scenario("D15-no-pin-at-all", "D",
             "A quote with no pin: nothing to compare, so no PAGE finding of any kind.",
             _pin_brief(HOLDING, ""),
             [_harlow(quote=HOLDING, pins=[], codes_include=("QUOTE_EXACT",), codes_exclude=PAGE_CODES)],
             rules=("M6",)),
    Scenario("D16-footnote-star-does-not-move-page", "D",
             "Harlow's page-218 text has a stray footnote star (`2016.*`) and a `*7` after the "
             "dissent. The star must not move the page: the sentence is on 218, pin 218 is right.",
             _pin_brief(STAR_SENTENCE, ", 218"),
             [_harlow(pins=[218], codes_include=("PAGE_OK",), codes_exclude=("PAGE_MISMATCH", "PIN_OUT_OF_RANGE"))],
             rules=("M8",)),
    Scenario("D17-first-page-pin", "D",
             "A quote on the first page (218) with pin 218.",
             _pin_brief(ON_218, ", 218"),
             [_harlow(pins=[218], codes_include=("QUOTE_EXACT", "PAGE_OK"), codes_exclude=("PAGE_MISMATCH",))],
             rules=("M6",)),
    Scenario("D18-last-page-pin", "D",
             "A quote on the last page (221) with pin 221.",
             _pin_brief(ON_221, ", 221"),
             [_harlow(pins=[221], codes_include=("QUOTE_EXACT", "PAGE_OK"), codes_exclude=("PAGE_MISMATCH",))],
             rules=("M6",)),
    Scenario("D19-pin-just-past-last-page", "D",
             "Pin 222 is one past the last page (221) of the ruling.",
             _pin_brief(ON_221, ", 222"),
             [_harlow(pins=[222], codes_include=("PIN_OUT_OF_RANGE",), codes_exclude=("PAGE_OK",))],
             rules=("M6",)),
    Scenario("D20-pin-no-quote-in-range", "D",
             "A pin inside the ruling and no quote: code cannot judge the page, so no page alarm.",
             "A landlord who accepts rent waives the breach. Harlow v. Benning, 412 Dun. Rep. 3d 218, 220 (2019).",
             [_harlow(pins=[220], codes_exclude=("PAGE_MISMATCH", "PIN_OUT_OF_RANGE"))],
             rules=("M6",)),
    Scenario("D21-pin-no-quote-out-of-range", "D",
             "A pin far outside the ruling and no quote: the range check alone catches it.",
             "A landlord who accepts rent waives the breach. Harlow v. Benning, 412 Dun. Rep. 3d 218, 999 (2019).",
             [_harlow(pins=[999], codes_include=("PIN_OUT_OF_RANGE",))],
             rules=("M6",)),

    # ================================================================== I: DATABASE ODDITIES
    Scenario("I01-two-records-same-citation", "I",
             "Two records claim `60 Dun. 1`: the first wins (rule L1), no crash.",
             "The deposit was kept. First v. Case, 60 Dun. 1 (2010).",
             [ExpectedItem("60 Dun. 1", record="r1", codes_exclude=("NOT_FOUND",))],
             db=_small(_rec("r1", "First v. Case", ["60 Dun. 1"], "Supreme Court of Dunmore", "2010-01-01",
                            "FIRST v. CASE\n*1 OPINION\nThe deposit was kept.\n"),
                       _rec("r2", "Second v. Case", ["60 Dun. 1"], "Supreme Court of Dunmore", "2011-01-01",
                            "SECOND v. CASE\n*1 OPINION\nThe deposit was returned.\n")),
             rules=("L1",)),
    Scenario("I02-record-with-no-citations", "I",
             "A record with an empty citation list is unreachable: a citation to some other "
             "number must not land on it.",
             "The deposit was kept. Nocite v. Anyone, 61 Dun. 2 (2010).",
             [_fake("61 Dun. 2")],
             db=_small(_rec("nocite", "Nocite v. Anyone", [], "Supreme Court of Dunmore", "2010-01-01",
                            "NOCITE v. ANYONE\n*2 OPINION\nThe deposit was kept.\n"),
                       _rec("other", "Other v. Case", ["61 Dun. 9"], "Supreme Court of Dunmore", "2010-01-01",
                            "OTHER v. CASE\n*9 OPINION\nText.\n")),
             rules=("L1", "L4")),
    Scenario("I03-unparseable-citation-in-record", "I",
             "A record lists junk (`see volume nine`) next to a good citation: the good one "
             "still resolves, no crash.",
             "The deposit was kept. Junk v. Cite, 62 Dun. 3 (2010).",
             [ExpectedItem("62 Dun. 3", record="junk", codes_exclude=("NOT_FOUND",))],
             db=_small(_rec("junk", "Junk v. Cite", ["see volume nine", "62 Dun. 3"], "Supreme Court of Dunmore",
                            "2010-01-01", "JUNK v. CITE\n*3 OPINION\nThe deposit was kept.\n")),
             rules=("L1",)),
    Scenario("I04-db-reporter-all-caps", "I",
             "The database prints the reporter in capitals, the brief in normal case: same citation.",
             "The deposit was kept. Caps v. Case, 63 Dun. Rep. 3d 4 (2010).",
             [ExpectedItem("63 Dun. Rep. 3d 4", record="caps", codes_exclude=("NOT_FOUND",))],
             db=_small(_rec("caps", "Caps v. Case", ["63 DUN. REP. 3D 4"], "Supreme Court of Dunmore",
                            "2010-01-01", "CAPS v. CASE\n*4 OPINION\nThe deposit was kept.\n")),
             rules=("L1",)),
    Scenario("I05-db-reporter-lower-case", "I",
             "The database prints the reporter in lower case, the brief in normal case.",
             "The deposit was kept. Lower v. Case, 63 Dun. Rep. 3d 5 (2010).",
             [ExpectedItem("63 Dun. Rep. 3d 5", record="lower", codes_exclude=("NOT_FOUND",))],
             db=_small(_rec("lower", "Lower v. Case", ["63 dun. rep. 3d 5"], "Supreme Court of Dunmore",
                            "2010-01-01", "LOWER v. CASE\n*5 OPINION\nThe deposit was kept.\n")),
             rules=("L1",)),
    Scenario("I06-same-page-two-volumes", "I",
             "Same page, two volumes (64 and 65): two different rulings, each cite its own.",
             "One. Alpha v. Beta, 64 Dun. 10 (2010). Two. Gamma v. Delta, 65 Dun. 10 (2011).",
             [ExpectedItem("64 Dun. 10", record="v64", codes_exclude=("NOT_FOUND",)),
              ExpectedItem("65 Dun. 10", record="v65", codes_exclude=("NOT_FOUND",))],
             db=_small(_rec("v64", "Alpha v. Beta", ["64 Dun. 10"], "Supreme Court of Dunmore", "2010-01-01",
                            "ALPHA v. BETA\n*10 OPINION\nText one.\n"),
                       _rec("v65", "Gamma v. Delta", ["65 Dun. 10"], "Supreme Court of Dunmore", "2011-01-01",
                            "GAMMA v. DELTA\n*10 OPINION\nText two.\n")),
             rules=("L1",)),
    Scenario("I07-same-volume-page-two-reporters", "I",
             "Same volume and page, two reporters (`66 Dun. 10` and `66 Dun. App. 10`): two "
             "different rulings.",
             "One. Alpha v. Beta, 66 Dun. 10 (2010). Two. Gamma v. Delta, 66 Dun. App. 10 (2011).",
             [ExpectedItem("66 Dun. 10", record="s66", codes_exclude=("NOT_FOUND",)),
              ExpectedItem("66 Dun. App. 10", record="a66", codes_exclude=("NOT_FOUND",))],
             db=_small(_rec("s66", "Alpha v. Beta", ["66 Dun. 10"], "Supreme Court of Dunmore", "2010-01-01",
                            "ALPHA v. BETA\n*10 OPINION\nText one.\n"),
                       _rec("a66", "Gamma v. Delta", ["66 Dun. App. 10"], "Dunmore Court of Appeals", "2011-01-01",
                            "GAMMA v. DELTA\n*10 OPINION\nText two.\n")),
             rules=("L1",)),
    Scenario("I10-available-but-empty-text", "I",
             "text_status `available` but the text is an empty string: nothing to check, so "
             "UNAVAILABLE (never a crash, never a quote result).",
             'The court said "the deposit was kept by the landlord." Void v. Text, 69 Dun. 1, 1 (2010).',
             [ExpectedItem("69 Dun. 1", record="void", codes_include=("UNAVAILABLE",),
                           codes_exclude=("NOT_FOUND", "QUOTE_EXACT", "PAGE_OK"))],
             db=_small(_rec("void", "Void v. Text", ["69 Dun. 1"], "Supreme Court of Dunmore", "2010-01-01", "")),
             rules=("M6",)),
    Scenario("I11-available-but-text-none", "I",
             "text_status `available` but text is None: UNAVAILABLE, no crash.",
             'The court said "the deposit was kept by the landlord." Null v. Text, 70 Dun. 1, 1 (2010).',
             [ExpectedItem("70 Dun. 1", record="nulltext", codes_include=("UNAVAILABLE",),
                           codes_exclude=("NOT_FOUND", "QUOTE_EXACT", "PAGE_OK"))],
             db=_small(_rec("nulltext", "Null v. Text", ["70 Dun. 1"], "Supreme Court of Dunmore", "2010-01-01", None)),
             rules=("M6",)),
    Scenario("I12-text-only-stars", "I",
             "A ruling whose text is only `*` characters: no pages can be known. The quote is "
             "not there, and no confident page alarm may be raised.",
             'The court said "the deposit was kept by the landlord." Stars v. Only, 71 Dun. 1, 5 (2010).',
             [ExpectedItem("71 Dun. 1", record="stars", codes_include=("QUOTE_NOT_FOUND",),
                           codes_exclude=("NOT_FOUND", "QUOTE_EXACT", "PAGE_OK", "PAGE_MISMATCH", "PIN_OUT_OF_RANGE"))],
             db=_small(_rec("stars", "Stars v. Only", ["71 Dun. 1"], "Supreme Court of Dunmore", "2010-01-01",
                            "***\n*\n**\n*****\n")),
             rules=("M8",)),
    Scenario("I13-marker-inside-quoted-phrase", "I",
             "The ruling text mentions `*219` inside a quoted phrase (a reference to another "
             "report), between real markers *60 and *61. It must not become page 219: pin 60 "
             "is right.",
             'The court said "the old rule appears at *219 of the earlier report." Star v. Quote, 72 Dun. 60, 60 (2010).',
             [ExpectedItem("72 Dun. 60", record="starq", codes_include=("PAGE_OK",),
                           codes_exclude=("PAGE_MISMATCH", "PIN_OUT_OF_RANGE"))],
             db=_small(_rec("starq", "Star v. Quote", ["72 Dun. 60"], "Supreme Court of Dunmore", "2010-01-01",
                            "STAR v. QUOTE\n*60 OPINION\nThe judge wrote that the old rule appears at *219 of the "
                            "earlier report and we agree.\n*61 The judgment is affirmed.\n")),
             rules=("M8",)),
    Scenario("I14-marker-in-quote-pin-is-fake-page", "I",
             "Same ruling as I13: pin 219 is not a page of the ruling (60 to 61), so it must "
             "not be PAGE_OK just because the text mentions `*219`.",
             'The court said "the old rule appears at *219 of the earlier report." Star v. Quote, 72 Dun. 60, 219 (2010).',
             [ExpectedItem("72 Dun. 60", record="starq", codes_exclude=("PAGE_OK",))],
             db=_small(_rec("starq", "Star v. Quote", ["72 Dun. 60"], "Supreme Court of Dunmore", "2010-01-01",
                            "STAR v. QUOTE\n*60 OPINION\nThe judge wrote that the old rule appears at *219 of the "
                            "earlier report and we agree.\n*61 The judgment is affirmed.\n")),
             rules=("M8",)),
]

# RECORDS is imported so a scenario author can read ruling texts next to the scenarios.
_ = RECORDS
