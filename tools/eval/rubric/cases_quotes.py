"""Rubric scenarios, groups E and F: quotations, and overruled rulings with the as_of date.

What it is: hand-labelled briefs. Each one prints a quotation (group E) or cites a ruling
that a later ruling overrules (group F), and says what the RIGHT result is.

Why it exists: the contract (docs/brief.md) says what a correct audit does with a quote
and with an overruling. The expected answers below were written from that contract and
from docs/matching-rules.md (E11, M4, M5, M7) BEFORE the code was run, and quote the
invented rulings in db.py word for word. A scenario that fails is either a real bug in the
app (then it carries known_gap) or a wrong expectation (then it was fixed and commented).

Reading guide:
- Group E: the quote is printed right before the citation. QUOTE_EXACT means the words are
  in the ruling; QUOTE_ALTERED / QUOTE_NOT_FOUND mean they are not (a MISQUOTE);
  QUOTE_KEYWORD_CHANGE means the difference flips the meaning (void / voidable, a dropped
  "not"); QUOTE_ELLIPSIS means "..." hides words and the judge must check the meaning.
- Group F: a ruling overruled AFTER as_of is still good law for the audit, so it must
  get no overruling finding; on or before as_of it must get OVERRULE_CANDIDATE. An
  overruling "on other grounds" is its own finding. Only a ruling that DID overrule counts:
  "we decline to overrule" and "a party asks us to overrule" are not overrulings.
"""
from __future__ import annotations

from .db import RECORDS, _rec, build_db  # noqa: F401  (build_db / _rec kept for special databases)
from .model import ExpectedItem, Scenario

# The cited ruling in most group E scenarios.
HARLOW_CITE = "Harlow v. Benning, 412 Dun. Rep. 3d 218"
HARLOW_KEY = "412 Dun. Rep. 3d 218"

# Sentences of Harlow v. Benning (db.py), copied word for word.
WE_HOLD = ("We hold that a landlord who accepts rent after a known breach waives the right "
           "to terminate the lease for that breach.")
DURESS = "A contract signed under economic duress is voidable, not void."
NEED_NOT = "The tenant need not prove that the landlord intended to give up the right; the conduct is enough."
DISSENT = "I would hold that acceptance of rent never waives a breach."
RESERVATION = ("Our holding does not reach a landlord who accepts rent under an express written "
               "reservation of rights.")


def _harlow(quote: str, tail: str = "", lead: str = "The court said so. ") -> str:
    """A one-sentence brief: lead-in, the quote in straight double quotes, the Harlow cite."""
    return f'{lead}"{quote}" {HARLOW_CITE}{tail} (2019).'


def _long_quote() -> str:
    """About 1000 characters taken from page 30 of Longfield v. Marsh (db.py), joined by spaces."""
    return " ".join(
        f"Paragraph 30.{k} concerns the farm lease and the notice that the owner sent to the "
        f"tenant before the harvest of that year." for k in range(1, 10))


def _quote_item(quote, include=(), exclude=(), key=HARLOW_KEY, record="harlow", **kw):
    """One expected item with a quote check."""
    return ExpectedItem(key, record, codes_include=tuple(include), codes_exclude=tuple(exclude),
                        quote=quote, **kw)


# ---- group F14-F25: wording of overrulings, each in its own small database
# The cited ruling is Tolliver v. Marsh (2001); a later ruling (2019) holds the sentence under
# test. No shared Harlow edge is touched.
TOL_KEY = "295 Dun. Rep. 3d 60"
_COURT = "Supreme Court of Dunmore"


def _tolliver():
    """The old ruling cited in F14-F25."""
    return _rec("tol", "Tolliver v. Marsh", [TOL_KEY], _COURT, "2001-05-01",
                "TOLLIVER v. MARSH\n*60 OPINION\nA guarantor is released when the terms change.\n")


def _later_db(sentence, *extra, by_date="2019-03-11"):
    """A function that builds a small database: Tolliver, `extra` records, and a later ruling with `sentence`."""
    later = _rec("later", "Quarry v. Dane", ["412 Dun. Rep. 3d 500"], _COURT, by_date,
                 f"QUARRY v. DANE\n*500 OPINION\nThe lease ended in May. {sentence}\n")
    return lambda: build_db([_tolliver(), *extra, later])


def _tol_scenario(sid, desc, sentence, include=(), exclude=(), *extra, as_of="2026-06-30", rules=("M7",)):
    """One F14-F25 scenario: cite Tolliver, with `sentence` in the later ruling."""
    return Scenario(sid, "F", desc, f"Tolliver v. Marsh, {TOL_KEY} (2001).",
                    [ExpectedItem(TOL_KEY, "tol", codes_include=tuple(include), codes_exclude=tuple(exclude))],
                    as_of=as_of, rules=rules, db=_later_db(sentence, *extra))


_NOT_CAND = ("OVERRULE_CANDIDATE",)
_NONE = ("OVERRULE_CANDIDATE", "OVERRULE_HINT", "OVERRULED_OTHER_GROUNDS")


SCENARIOS: list[Scenario] = [
    # ============================================================ E: quotes
    Scenario(
        "E01-exact-quote", "E",
        "A sentence copied word for word from Harlow, pin on the right page: exact, page ok.",
        _harlow(WE_HOLD, ", 219"),
        [_quote_item(WE_HOLD, ("QUOTE_EXACT", "PAGE_OK"), ("QUOTE_ALTERED", "QUOTE_NOT_FOUND", "QUOTE_KEYWORD_CHANGE"))],
        rules=("E11", "M4"), core=True),
    Scenario(
        "E02-curly-quotes-apostrophe", "E",
        "Curly outer quotes and a curly apostrophe in the brief, straight in the ruling "
        "(Tolliver, \"guarantor's\"). The contract forgives quote style: exact.",
        "The court held “A guarantor is released when the creditor changes the terms of the "
        "loan without the guarantor’s consent.” Tolliver v. Marsh, 295 Dun. Rep. 3d 60 (2011).",
        [_quote_item("A guarantor is released when the creditor changes the terms of the loan without the "
                     "guarantor’s consent.", ("QUOTE_EXACT",), ("QUOTE_ALTERED", "QUOTE_NOT_FOUND"),
                     key="295 Dun. Rep. 3d 60", record="tolliver")],
        rules=("M4",)),
    Scenario(
        "E03-whitespace-line-break", "E",
        "The quote has a line break and double spaces inside (as text from a PDF often does): "
        "whitespace is forgiven, so exact.",
        'The court said "We hold that a landlord who accepts rent after a known breach\nwaives the  right '
        f'to terminate the lease\nfor that breach." {HARLOW_CITE} (2019).',
        [_quote_item(WE_HOLD, ("QUOTE_EXACT",), ("QUOTE_ALTERED", "QUOTE_NOT_FOUND"))],
        rules=("E11", "M4")),
    Scenario(
        "E04-void-vs-voidable", "E",
        "The brief says a contract signed under duress is \"void\"; the ruling says it is "
        "\"voidable, not void\". That flips the meaning: a MISQUOTE, altered with a keyword change, "
        "never exact.",
        _harlow("A contract signed under economic duress is void."),
        [_quote_item("A contract signed under economic duress is void.",
                     ("QUOTE_ALTERED", "QUOTE_KEYWORD_CHANGE"), ("QUOTE_EXACT",))],
        rules=("M4", "M5"), core=True),
    Scenario(
        "E05-voidable-prefix-trap", "E",
        "The brief quotes only \"...is voidable\", which is a true, shorter piece of the ruling's "
        "sentence. It must be exact (no false MISQUOTE).",
        _harlow("A contract signed under economic duress is voidable"),
        [_quote_item("A contract signed under economic duress is voidable",
                     ("QUOTE_EXACT",), ("QUOTE_ALTERED", "QUOTE_NOT_FOUND", "QUOTE_KEYWORD_CHANGE"))],
        rules=("M4",), core=True),
    Scenario(
        "E06-dropped-not", "E",
        "The brief drops \"not\" from \"Our holding does not reach a landlord ...\": the opposite "
        "meaning. Altered with a keyword change.",
        _harlow("Our holding does reach a landlord who accepts rent under an express written reservation of rights."),
        [_quote_item("Our holding does reach a landlord who accepts rent under an express written reservation of rights.",
                     ("QUOTE_ALTERED", "QUOTE_KEYWORD_CHANGE"), ("QUOTE_EXACT",))],
        rules=("M5",)),
    Scenario(
        "E07-added-word", "E",
        "The brief adds one word (\"severe\") to a ruling sentence. Not word for word: must not be exact.",
        _harlow("A contract signed under severe economic duress is voidable, not void."),
        [_quote_item("A contract signed under severe economic duress is voidable, not void.",
                     ("QUOTE_ALTERED",), ("QUOTE_EXACT",))],
        rules=("M4", "M5")),
    Scenario(
        "E08-changed-number", "E",
        "Sorrel says \"within thirty days\"; the brief says \"sixty days\". A changed number is a "
        "misquote: not exact.",
        "The rule is \"Notice of a claim must be given within sixty days of the loss.\" "
        "Sorrel v. Dane, 280 Dun. Rep. 3d 12 (2016).",
        [_quote_item("Notice of a claim must be given within sixty days of the loss.",
                     ("QUOTE_ALTERED",), ("QUOTE_EXACT",), key="280 Dun. Rep. 3d 12", record="sorrel")],
        rules=("M4", "M5")),
    Scenario(
        "E09-changed-name", "E",
        "The ruling says the landlord, Harlow, kept accepting rent; the brief swaps in Benning. "
        "A changed name is a misquote: not exact.",
        _harlow("The landlord, Benning, kept accepting rent for eight months."),
        [_quote_item("The landlord, Benning, kept accepting rent for eight months.",
                     ("QUOTE_ALTERED",), ("QUOTE_EXACT",))],
        rules=("M4", "M5")),
    Scenario(
        "E10-ellipsis-harmless", "E",
        "An ellipsis drops \"who accepts rent after a known breach\" (harmless words). Exact, "
        "and the ellipsis finding tells the judge what was left out.",
        _harlow("We hold that a landlord ... waives the right to terminate the lease for that breach."),
        [_quote_item("We hold that a landlord ... waives the right to terminate the lease for that breach.",
                     ("QUOTE_EXACT", "QUOTE_ELLIPSIS"), ("QUOTE_ALTERED", "QUOTE_NOT_FOUND"))],
        rules=("M4",), core=True),
    Scenario(
        "E11-ellipsis-drops-unless", "E",
        "Calder: \"bears the loss unless the customer failed to examine the statement\". The brief "
        "uses an ellipsis that hides \"unless\", flipping the rule. Code cannot judge meaning, but "
        "it must at least raise QUOTE_ELLIPSIS so the judge sees what was omitted.",
        "The rule is \"A bank that honors a forged check bears the loss ... the customer failed to "
        "examine the statement.\" Calder v. Wexford Bank, N.A., 123 F.3d 456 (1998).",
        [_quote_item("A bank that honors a forged check bears the loss ... the customer failed to examine the statement.",
                     ("QUOTE_ELLIPSIS",), (), key="123 F.3d 456", record="calder")],
        rules=("M4",)),
    Scenario(
        "E12-ellipsis-drops-not", "E",
        "The ellipsis hides \"does not\" in \"Our holding does not reach a landlord ...\": the "
        "quote then says the opposite. At least QUOTE_ELLIPSIS must be raised for the judge.",
        _harlow("Our holding ... reach a landlord who accepts rent under an express written reservation of rights."),
        [_quote_item("Our holding ... reach a landlord who accepts rent under an express written reservation of rights.",
                     ("QUOTE_ELLIPSIS",), ())],
        rules=("M4",)),
    Scenario(
        "E13-bracket-t", "E",
        "\"[t]he tenant need not prove ...\": a bracketed capital change is allowed. Exact.",
        _harlow("[t]he tenant need not prove that the landlord intended to give up the right; the conduct is enough."),
        [_quote_item("[t]he tenant need not prove that the landlord intended to give up the right; the conduct is enough.",
                     ("QUOTE_EXACT",), ("QUOTE_ALTERED", "QUOTE_NOT_FOUND"))],
        rules=("M4",)),
    Scenario(
        "E14-emphasis-added", "E",
        "A bracketed \"[emphasis added]\" inside the quote adds no ruling words: the rest is "
        "verbatim, so it must be exact.",
        _harlow("A landlord who accepts rent after a known breach waives [emphasis added] the right to "
                "terminate the lease for that breach."),
        [_quote_item("A landlord who accepts rent after a known breach waives [emphasis added] the right to "
                     "terminate the lease for that breach.",
                     ("QUOTE_EXACT",), ("QUOTE_ALTERED", "QUOTE_NOT_FOUND"))],
        rules=("M4",)),
    Scenario(
        "E15-quote-too-short", "E",
        "A quote of 7 characters (\"is void\") is below the 8-character floor: no quote is read and "
        "no QUOTE_ finding is made (too short to check safely).",
        _harlow("is void"),
        [_quote_item(None, (), ("QUOTE_EXACT", "QUOTE_ALTERED", "QUOTE_NOT_FOUND", "QUOTE_KEYWORD_CHANGE"))],
        rules=("E11",)),
    Scenario(
        "E16-quote-not-in-any-ruling", "E",
        "An invented sentence that is in no ruling at all: not found, never exact.",
        _harlow("A tenant may always withhold rent whenever the roof leaks in winter."),
        [_quote_item("A tenant may always withhold rent whenever the roof leaks in winter.",
                     ("QUOTE_NOT_FOUND",), ("QUOTE_EXACT",))],
        rules=("M5",), core=True),
    Scenario(
        "E17-quote-from-other-ruling", "E",
        "A real sentence from Tallis, but cited to Harlow. The words are not in the cited "
        "ruling: not exact.",
        _harlow("A party seeking an injunction must show irreparable harm."),
        [_quote_item("A party seeking an injunction must show irreparable harm.",
                     ("QUOTE_NOT_FOUND",), ("QUOTE_EXACT",))],
        rules=("M4", "M5")),
    Scenario(
        "E18-quote-from-dissent", "E",
        "The quote is Justice Orwin's dissent (\"acceptance of rent never waives a breach\"): the "
        "words are in the ruling, but not the court's holding. IN_DISSENT.",
        _harlow(DISSENT),
        [_quote_item(DISSENT, ("QUOTE_EXACT", "IN_DISSENT"), ())],
        rules=("M7",)),
    Scenario(
        "E19-quote-across-page-marker", "E",
        "One sentence that runs over the *220 page marker in the ruling. The marker must not "
        "break the match: exact.",
        _harlow("Acceptance of rent after notice of the breach is conduct that is inconsistent with an "
                "intent to terminate and so it operates as a waiver.", ", 219-20"),
        [_quote_item("Acceptance of rent after notice of the breach is conduct that is inconsistent with an "
                     "intent to terminate and so it operates as a waiver.",
                     ("QUOTE_EXACT",), ("QUOTE_ALTERED", "QUOTE_NOT_FOUND", "PAGE_MISMATCH"))],
        rules=("M4", "M8")),
    Scenario(
        "E20-stray-star-in-quote", "E",
        "Quill's text really contains \"clause *7\" (not a page marker). A brief quoting it "
        "verbatim, star included, is exact, and the *7 must not break the page map.",
        "The lease says \"The lease says in clause *7 that rent is due on the first of the month.\" "
        "Quill v. Fenner, 270 Dun. Rep. 3d 301, 301 (2006).",
        [_quote_item("The lease says in clause *7 that rent is due on the first of the month.",
                     ("QUOTE_EXACT",), ("QUOTE_ALTERED", "QUOTE_NOT_FOUND", "PAGE_MISMATCH", "PIN_OUT_OF_RANGE"),
                     key="270 Dun. Rep. 3d 301", record="quill")],
        rules=("M4", "M8")),
    Scenario(
        "E21-all-caps-quote", "E",
        "The whole quote is in capitals. The contract forgives letter case: exact.",
        _harlow(WE_HOLD.upper()),
        [_quote_item(WE_HOLD.upper(), ("QUOTE_EXACT",), ("QUOTE_ALTERED", "QUOTE_NOT_FOUND"))],
        rules=("M4",)),
    Scenario(
        "E22-quote-twice-in-ruling", "E",
        "\"a landlord who accepts rent after a known breach\" is printed twice in Harlow (page 218 and "
        "219). With the pin on 219 it is exact and on the pin page: no WRONG_PAGE.",
        _harlow("a landlord who accepts rent after a known breach", ", 219"),
        [_quote_item("a landlord who accepts rent after a known breach",
                     ("QUOTE_EXACT", "PAGE_OK"), ("PAGE_MISMATCH", "QUOTE_ALTERED"))],
        rules=("M4", "M6")),
    Scenario(
        "E23-very-long-quote", "E",
        "A quote of about 1000 characters (Longfield page 30), inside the 8 to 1500 character "
        "limit. It must be read whole and be exact, with the pin on page 30 ok.",
        f'The court wrote "{_long_quote()}" Longfield v. Marsh, 260 Dun. Rep. 3d 1, 30 (2007).',
        [_quote_item(_long_quote(), ("QUOTE_EXACT", "PAGE_OK"), ("QUOTE_ALTERED", "QUOTE_NOT_FOUND"),
                     key="260 Dun. Rep. 3d 1", record="longfield")],
        rules=("E11", "M4")),
    Scenario(
        "E24-nested-single-quote", "E",
        "Quill's ruling has \"the sum of five dollars per day is too vague to enforce,\" inside a "
        "sentence. A brief that quotes the sentence turns the inner double quotes into single "
        "quotes (standard style). Same words: must not be a MISQUOTE.",
        "The court said \"The trial court wrote that 'the sum of five dollars per day is too vague to "
        "enforce,' and we agree.\" Quill v. Fenner, 270 Dun. Rep. 3d 301 (2006).",
        [_quote_item("The trial court wrote that 'the sum of five dollars per day is too vague to "
                     "enforce,' and we agree.",
                     ("QUOTE_EXACT",), ("QUOTE_NOT_FOUND",), key="270 Dun. Rep. 3d 301", record="quill")],
        rules=("E11", "M4")),
    Scenario(
        "E25-two-quotes-last-used", "E",
        "Two quotes before one citation: the LAST one is the quote of this cite (E11). The first "
        "one is the brief's own words from elsewhere and is not in Harlow. The last is exact.",
        'Courts say "freedom of contract is the general rule in this state" but here the court said '
        f'"{NEED_NOT}" {HARLOW_CITE} (2019).',
        [_quote_item(NEED_NOT, ("QUOTE_EXACT",), ("QUOTE_NOT_FOUND", "QUOTE_ALTERED"))],
        rules=("E11",)),
    Scenario(
        "E26-lowercase-quote", "E",
        "The brief prints the sentence in lower case (no capital at the start): letter case is "
        "forgiven, so exact.",
        _harlow(WE_HOLD[0].lower() + WE_HOLD[1:]),
        [_quote_item(WE_HOLD[0].lower() + WE_HOLD[1:], ("QUOTE_EXACT",), ("QUOTE_ALTERED", "QUOTE_NOT_FOUND"))],
        rules=("M4",)),
    Scenario(
        "E27-unicode-ellipsis", "E",
        "The brief uses the single character … for the ellipsis (harmless words dropped): "
        "exact plus QUOTE_ELLIPSIS.",
        _harlow("We hold that a landlord who accepts rent … waives the right to terminate the lease for that breach."),
        [_quote_item("We hold that a landlord who accepts rent … waives the right to terminate the lease for that breach.",
                     ("QUOTE_EXACT", "QUOTE_ELLIPSIS"), ("QUOTE_ALTERED", "QUOTE_NOT_FOUND"))],
        rules=("M4",)),

    # ============================================================ F: overruled / as_of
    # Contract: OVERRULED needs a later ruling, decided on or before as_of, that overruled
    # the cited one. "A ruling overruled after [as_of] is still good law for this audit."
    Scenario(
        "F01-overruled-after-as-of", "F",
        "Vance (2025-02-14) overrules Harlow. The audit date is 2025-02-13, one day BEFORE: "
        "Harlow is still good law, so no overruling finding.",
        f"{HARLOW_CITE} (2019).",
        [ExpectedItem(HARLOW_KEY, "harlow", codes_exclude=("OVERRULE_CANDIDATE", "OVERRULED_OTHER_GROUNDS"))],
        as_of="2025-02-13", rules=("M7",), core=True),
    Scenario(
        "F02-overruled-on-the-as-of-date", "F",
        "Vance is decided on 2025-02-14 and the audit date is that same day. The contract says "
        "\"on or before the as_of date\": the overruling counts.",
        f"{HARLOW_CITE} (2019).",
        [ExpectedItem(HARLOW_KEY, "harlow", codes_include=("OVERRULE_CANDIDATE",))],
        as_of="2025-02-14", rules=("M7",), core=True),
    Scenario(
        "F03-overruled-before-as-of", "F",
        "The audit date is 2026-06-30, long after Vance overruled Harlow: OVERRULE_CANDIDATE.",
        f"{HARLOW_CITE} (2019).",
        [ExpectedItem(HARLOW_KEY, "harlow", codes_include=("OVERRULE_CANDIDATE",))],
        as_of="2026-06-30", rules=("M7",), core=True),
    Scenario(
        "F04-other-grounds-before-date", "F",
        "Rhodes (2018-05-01) overrules Pruitt on other grounds. The audit date is 2017: neither "
        "overruling finding.",
        "Pruitt v. Alder Corp., 88 Dun. App. 640 (2014).",
        [ExpectedItem("88 Dun. App. 640", "pruitt",
                      codes_exclude=("OVERRULE_CANDIDATE", "OVERRULED_OTHER_GROUNDS"))],
        as_of="2017-12-31", rules=("M7",)),
    Scenario(
        "F05-other-grounds-after-date", "F",
        "Rhodes overrules Pruitt ON OTHER GROUNDS (its rule on interest). The audit date is 2019: "
        "OVERRULED_OTHER_GROUNDS, and it must NOT be OVERRULE_CANDIDATE (the point cited may still "
        "be good law: \"A case overruled on other grounds is still good law for the points that "
        "were not overruled\").",
        "Pruitt v. Alder Corp., 88 Dun. App. 640 (2014).",
        [ExpectedItem("88 Dun. App. 640", "pruitt", codes_include=("OVERRULED_OTHER_GROUNDS",),
                      codes_exclude=("OVERRULE_CANDIDATE",))],
        as_of="2019-06-30", rules=("M7",)),
    Scenario(
        "F06-decline-to-overrule", "F",
        "Keene says \"We decline to overrule Soames v. Webb\". Declining is not overruling: no "
        "overruling finding at any date.",
        "Soames v. Webb, 290 Dun. Rep. 3d 15 (2012).",
        [ExpectedItem("290 Dun. Rep. 3d 15", "soames",
                      codes_exclude=("OVERRULE_CANDIDATE", "OVERRULED_OTHER_GROUNDS"))],
        as_of="2026-06-30", rules=("M7",), core=True),
    Scenario(
        "F07-party-asks-to-overrule", "F",
        "Dray: \"Lund asks us to overrule Tolliver ... we do not reach it\". A party asking is not "
        "an overruling (the court did not overrule): no finding.",
        "Tolliver v. Marsh, 295 Dun. Rep. 3d 60 (2011).",
        [ExpectedItem("295 Dun. Rep. 3d 60", "tolliver",
                      codes_exclude=("OVERRULE_CANDIDATE", "OVERRULED_OTHER_GROUNDS"))],
        as_of="2026-06-30", rules=("M7",)),
    Scenario(
        "F08-no-longer-good-law-by-name", "F",
        "Prewitt (2022-04-04) calls Sorrel v. Dane \"no longer good law\", naming it without a "
        "citation. The audit date is 2023: OVERRULE_CANDIDATE.",
        "Sorrel v. Dane, 280 Dun. Rep. 3d 12 (2016).",
        [ExpectedItem("280 Dun. Rep. 3d 12", "sorrel", codes_include=("OVERRULE_CANDIDATE",))],
        as_of="2023-01-01", rules=("M7",)),
    Scenario(
        "F09-no-longer-good-law-too-early", "F",
        "Same as F08 but the audit date is 2021, before Prewitt: no overruling finding.",
        "Sorrel v. Dane, 280 Dun. Rep. 3d 12 (2016).",
        [ExpectedItem("280 Dun. Rep. 3d 12", "sorrel",
                      codes_exclude=("OVERRULE_CANDIDATE", "OVERRULED_OTHER_GROUNDS"))],
        as_of="2021-12-31", rules=("M7",)),
    Scenario(
        "F10-overruled-by-parallel-cite", "F",
        "Harlow cited only by its parallel citation (112 Dun. App. 119): it is the same ruling, "
        "so Vance's overruling still applies.",
        "Harlow v. Benning, 112 Dun. App. 119 (2019).",
        [ExpectedItem("112 Dun. App. 119", "harlow", codes_include=("OVERRULE_CANDIDATE",))],
        as_of="2026-06-30", rules=("M7", "L1")),
    Scenario(
        "F11-never-overruled", "F",
        "Tallis is cited by no later ruling: it never gets an overruling finding.",
        "Tallis v. Greenway Holdings, LLC, 96 Dun. App. 310 (2017).",
        [ExpectedItem("96 Dun. App. 310", "tallis",
                      codes_exclude=("OVERRULE_CANDIDATE", "OVERRULED_OTHER_GROUNDS"))],
        as_of="2026-06-30", rules=("M7",)),
    Scenario(
        "F12-other-grounds-on-the-date", "F",
        "Rhodes is decided 2018-05-01 and the audit date is the same day: on the date counts, so "
        "OVERRULED_OTHER_GROUNDS (not a plain candidate).",
        "Pruitt v. Alder Corp., 88 Dun. App. 640 (2014).",
        [ExpectedItem("88 Dun. App. 640", "pruitt", codes_include=("OVERRULED_OTHER_GROUNDS",),
                      codes_exclude=("OVERRULE_CANDIDATE",))],
        as_of="2018-05-01", rules=("M7",)),
    Scenario(
        "F13-the-overruling-ruling-itself", "F",
        "Vance is the ruling that overruled Harlow. Citing Vance itself must not mark Vance as "
        "overruled.",
        "Vance v. Pryor, 440 Dun. Rep. 3d 3 (2025).",
        [ExpectedItem("440 Dun. Rep. 3d 3", "vance",
                      codes_exclude=("OVERRULE_CANDIDATE", "OVERRULED_OTHER_GROUNDS"))],
        as_of="2026-06-30", rules=("M7",)),

    # ============================================================ F14-F25: wording of overrulings
    # Contract: OVERRULED means a later ruling, decided on or before as_of, overruled the cited
    # one on the point cited. Clear wording gives OVERRULE_CANDIDATE; vague wording gives only
    # the non-blocking OVERRULE_HINT; a case's own result or a name that cannot be pinned to one
    # ruling gives nothing.
    _tol_scenario("F14-short-name-overrule", "The later ruling says only \"We overrule Tolliver.\" "
                  "Tolliver is the one ruling with that first party: OVERRULE_CANDIDATE.",
                  "We overrule Tolliver.", ("OVERRULE_CANDIDATE",)),
    _tol_scenario("F15-is-overturned", "\"Tolliver v. Marsh is overturned.\" is vague wording: a hint "
                  "for the judge, not a hard candidate.",
                  "Tolliver v. Marsh is overturned.", ("OVERRULE_HINT",), _NOT_CAND),
    _tol_scenario("F16-no-longer-controlling", "\"Tolliver v. Marsh is no longer controlling.\": a hint.",
                  "Tolliver v. Marsh is no longer controlling.", ("OVERRULE_HINT",), _NOT_CAND),
    _tol_scenario("F17-we-abandon-the-rule", "\"We abandon the rule of Tolliver v. Marsh.\" (active: the "
                  "target follows the cue): a hint.",
                  "We abandon the rule of Tolliver v. Marsh.", ("OVERRULE_HINT",), _NOT_CAND),
    _tol_scenario("F18-wrongly-decided-reversed", "\"Tolliver v. Marsh was wrongly decided and is hereby "
                  "reversed.\": a hint.",
                  "Tolliver v. Marsh was wrongly decided and is hereby reversed.", ("OVERRULE_HINT",), _NOT_CAND),
    _tol_scenario("F19-recede-from", "\"We recede from Tolliver v. Marsh.\" is a clear overruling.",
                  "We recede from Tolliver v. Marsh.", ("OVERRULE_CANDIDATE",), ("OVERRULE_HINT",)),
    _tol_scenario("F20-not-good-law", "\"Tolliver v. Marsh is not good law.\" is a clear overruling.",
                  "Tolliver v. Marsh is not good law.", ("OVERRULE_CANDIDATE",), ("OVERRULE_HINT",)),
    _tol_scenario("F21-past-tense-own-result", "\"In Tolliver v. Marsh we overturned the court of appeals' "
                  "judgment.\" describes what a case decided, it does not overrule anything: no finding.",
                  "In Tolliver v. Marsh we overturned the court of appeals' judgment.", (), _NONE),
    _tol_scenario("F22-ambiguous-short-name", "\"We overrule Tolliver.\" while two rulings have the first "
                  "party Tolliver: it cannot be pinned to one, so no finding (a guess could flag a good case).",
                  "We overrule Tolliver.", (), _NONE,
                  _rec("tol2", "Tolliver v. Quinn", ["296 Dun. Rep. 3d 10"], _COURT, "2002-01-01",
                       "TOLLIVER v. QUINN\n*10 OPINION\nAnother holding.\n")),
    Scenario("F23-generic-short-name", "F",
             "\"We overrule State.\" names no ruling: \"State\" is a generic word, so State v. Hale gets "
             "no finding.",
             "State v. Hale, 300 Dun. Rep. 3d 5 (2003).",
             [ExpectedItem("300 Dun. Rep. 3d 5", "hale", codes_exclude=_NONE)],
             db=_later_db("We overrule State.",
                          _rec("hale", "State v. Hale", ["300 Dun. Rep. 3d 5"], _COURT, "2003-01-01",
                               "STATE v. HALE\n*5 OPINION\nAn old holding.\n")),
             rules=("M7",)),
    Scenario("F24-the-overruler-is-not-marked", "F",
             "A ruling says \"In Vance v. Pryor, 440 Dun. Rep. 3d 3, we overruled Tolliver v. Marsh.\" "
             "Tolliver is overruled; Vance, the ruling that did the overruling, is not.",
             "Vance v. Pryor, 440 Dun. Rep. 3d 3 (2010).",
             [ExpectedItem("440 Dun. Rep. 3d 3", "vance", codes_exclude=_NONE)],
             db=_later_db("In Vance v. Pryor, 440 Dun. Rep. 3d 3, we overruled Tolliver v. Marsh.",
                          _rec("vance", "Vance v. Pryor", ["440 Dun. Rep. 3d 3"], _COURT, "2010-01-01",
                               "VANCE v. PRYOR\n*3 OPINION\nWe overruled Tolliver v. Marsh.\n")),
             rules=("M7",)),
    _tol_scenario("F25-vague-cue-after-as-of", "\"Tolliver v. Marsh is overturned.\" is decided 2019-03-11 "
                  "and the audit date is 2018: it counts for nothing yet.",
                  "Tolliver v. Marsh is overturned.", (), _NONE, as_of="2018-12-31"),
]
