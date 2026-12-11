"""Find citations to rulings in the brief's text and group them into items.

Pipeline step: 3 (FIND CITATIONS). It runs after text extraction and before lookup.

What it does: it finds every full citation ("412 Dun. Rep. 3d 218"), and for each one
(a "use") it reads the case name printed before it, the pin page(s) after it, and the
quote near it. Then it groups the uses into items.

Why the grouping: the contract gives one item per cited case. Parallel citations and
repeat citations of the same ruling add no items, but every use is kept on the item so
the checks can test each one (the worst name counts; any altered quote or wrong page
blocks VERIFIED). Statutes and secondary sources (they look like citations, e.g.
"42 U.S.C. 1983") and short forms ("Id. at 220", "412 Dun. Rep. 3d at 220") are not
items. Each extra item costs half a point, so these are skipped on purpose.
"""
from __future__ import annotations

from bisect import bisect_right
import logging
import re

from . import config
from .casedb import CaseDB, make_key, norm_reporter
from .datatypes import BriefDoc, CitationItem, CitationUse

# A pin cite right after a citation (or after an earlier pin).
# Matches ", 220", ", at 220", " at 220" (no comma), ", 220-21", ", 220–222" (hyphen, en dash or em dash).
# Group 1 = first pin page, group 2 = end of a range. (?![\d]) stops part-way numbers.
# A footnote after a pin: "142 n.3", "142 & n.3", "142 nn.3-4".
_PIN_NOTE_RE = re.compile(r"\s*(?:&\s*)?nn?\.\s?\d")
_PIN_RE = re.compile(r"(?:\s*,\s*(?:at\s+)?|\s+at\s+)(\d{1,5})(?:\s*[-–—]\s*(\d{1,5}))?(?![\d])")
# A quotation in straight or curly double quotes: "the duty is absolute".
# 8 to 1500 characters, with no other double quote inside, shortest match first.
# Under 8 characters is usually a defined term ("Act"), not a quote worth checking.
_QUOTE_RE = re.compile(r"[\"“]([^\"“”]{8,1500}?)[\"”]")
# Company endings that may follow a comma inside a party name: "Acme, Inc.".
_SUFFIX = r"(?:LLC|L\.L\.C\.|Inc\.|Co\.|Corp\.|Ltd\.|L\.P\.|N\.A\.|P\.C\.)"
# One party name: a capitalised word, then more capitalised words, small joining words
# (of, the, and, &, de, for, in, on) or ", Inc."-style endings.
# Examples: "Smith", "Board of Educ.", "Acme Tools, Inc.", "Lee & Sons".
# A curly apostrophe counts like a straight one: "Nat’l", "Dep’t" (cut there, the name
# became "Weisberg v. Dep" and a right name was flagged WRONG_NAME).
# Company endings may be printed in lower case ("Mt. Emmons Mining co. v. Babbitt").
_PARTY = rf"[A-Z][\w'’&.\-]*(?:,\s+{_SUFFIX}|\s+(?:[A-Z][\w'’&.\-]*|of|the|and|&|de|for|in|on|co\.|inc\.|corp\.))*"
# A case name: "Party v. Party", e.g. "Smith v. Board of Educ.". Lower-case "v." only:
# a capital "V." is far more often a heading number ("Title V. Smith Co., 412 ...",
# "Exhibit V. The court in Harlow, ...") and would make a false name and a false WRONG_NAME.
_NAME_RE = re.compile(rf"({_PARTY})\s+v\.\s+({_PARTY})")
# Statute / secondary-source markers in lower case (U.S.C, C.F.R, L. Rev, Code ...).
_NON_CASE = [m.lower() for m in config.NON_CASE_MARKERS]
_log = logging.getLogger(__name__)
# A series suffix inside a reporter: "2d", "3d", "4th".
_SERIES_RE = re.compile(r"\b\d+(?:d|th|st|nd|rd)\b", re.I)


def known_reporters(db: CaseDB) -> set[str]:
    """Normalised names of every reporter we know (database plus config fallback)."""
    return {norm_reporter(r) for r in (db.reporters | set(config.REPORTERS_FALLBACK))}


def _starts_with(reporter: str, tokens: list[str]) -> bool:
    """True if the reporter starts with one of the tokens (case-insensitive, whole tokens)."""
    low = re.sub(r"\s+", " ", reporter).strip().lower()
    return any(low == t.lower() or low.startswith(t.lower() + " ") for t in tokens)


def _is_non_case(reporter: str, text: str, start: int, known: set[str] | None = None,
                 volume: int | None = None) -> bool:
    """True if a match is a statute or secondary source, not a ruling.

    Takes the reporter text as printed, the brief text and the match start offset.
    Why: laws look like citations ("42 U.S.C. 1983", "12 Dun. Code 4"), and a non-case
    reported as an item costs half a point. Two tests: the reporter contains a marker
    from config.NON_CASE_MARKERS, or a section sign "§" is just before the number.
    Optional `known` (normalised known reporters) and `volume` switch on the date and
    exhibit rules, which apply only to a reporter we do not know:
    - E4 the reporter starts with a month ("12 Dec. 2019");
    - E5 it starts with a non-reporter word ("5 Ex. 12", "18 Am. Jur. 2d ...");
    - E6 the volume looks like a year (config.GENERIC_YEAR_VOLUME_RANGE);
    - E7 (switch, on by default) no case name before it and no series suffix.
    Each skip is logged at DEBUG. A known reporter is never skipped by these rules.
    """
    low = reporter.lower()
    # A reporter that is in the case database is a court reporter even when it contains a
    # marker: "N.J.L." (New Jersey Law Reports) holds "J.L.", "La. Ann." (Louisiana Annual)
    # holds "Ann.". Without this those real rulings were skipped and their items missed.
    in_db = known is not None and norm_reporter(reporter) in known
    if not in_db and any(m in low for m in _NON_CASE):
        return True
    # A statute / Restatement name printed directly before the number ("Dun. Code Ann. 12
    # Dun. 5", "Restatement (Second) of Contracts 12 Dun. 3"): the number is a title or
    # section, so this is not a ruling. Needs no punctuation between, so "; 12 Dun. 3" is safe.
    lead = re.sub(r"\s+", " ", text[max(0, start - 60):start]).lower()
    lead = re.sub(r"\s(?:tit|ch|art|vol|sec)\.\s*$", "", lead).rstrip()
    if (re.search(r"restatement \([^)]*\) of [a-z]+$", lead)
            or any(lead.endswith(m) for m in _NON_CASE if m.endswith(".") or m == "code")):
        _log.debug("skip %r at %d: E13 statute name directly before the number", reporter, start)
        return True
    if known is not None and norm_reporter(reporter) not in known:
        why = None
        if _starts_with(reporter, config.MONTH_ABBREVIATIONS):
            why = "E4 month abbreviation"
        elif _starts_with(reporter, config.NON_REPORTER_FIRST_TOKENS):
            why = "E5 non-reporter first token"
        elif volume is not None and config.GENERIC_YEAR_VOLUME_RANGE[0] <= volume <= config.GENERIC_YEAR_VOLUME_RANGE[1]:
            why = "E6 year-sized volume"
        elif (config.GENERIC_REQUIRES_CASE_NAME and not _SERIES_RE.search(reporter)
              and _case_name_before(text, start, 0) is None):
            why = "E7 no case name and no series suffix"
        if why:
            _log.debug("skip %r at %d: %s", reporter, start, why)
            return True
    # A "§" in the 3 characters before the volume ("§ 12 ...") means a statute section.
    before = text[max(0, start - 3):start]
    return "§" in before


def _pins(text: str, end: int) -> tuple[list[int], int]:
    """Read the pin page(s) printed right after a citation.

    Takes the brief text and the offset where the citation ends. Returns (pins, pos):
    the list of pin pages and the offset after the last pin.
    Handles several pins (", 220, 224") and ranges (", 220-22" -> 220, 221, 222).
    Why: the pin page is what WRONG_PAGE is checked against, and every page in a range
    counts as cited, so a quote on any of them is on the right page.
    """
    pins: list[int] = []
    pos = end
    while True:
        m = _PIN_RE.match(text, pos)
        if not m:
            break
        # stop at a following citation's volume ("..., 112 Dun. App. 119")
        after = text[m.end():m.end() + 12]
        # A capitalised abbreviation after the number (" Dun.") means the number was the
        # volume of a parallel citation, not a pin page.
        if re.match(r"\s+[A-Z][A-Za-z]*\.", after):
            break
        a = int(m.group(1))
        pins.append(a)
        if m.group(2):
            b = int(m.group(2))
            if b < a:  # "220-21" -> 221
                # Short range end: borrow the missing leading digits from the start page.
                b = int(str(a)[: len(str(a)) - len(str(b))] + str(b))
            # Add every page of the range, but at most 20 pages, so a typo such as
            # "220-2200" does not mark the whole ruling as cited.
            pins.extend(range(a + 1, min(b, a + 20) + 1))
        pos = m.end()
    return pins, pos


def _clean_name(name: str) -> str:
    """Remove signal words in front of a case name.

    Example: "See also Smith v. Jones" -> "Smith v. Jones". Takes the raw name, returns
    the cleaned name. The loop repeats until nothing changes, because signals can stack
    ("But see In ..."). Longest signals are tried first, so "See also" is removed whole
    instead of only "See". Why: a signal word left in the name would lower the name
    match and could cause a false WRONG_NAME.
    """
    name = name.strip(" ,;")
    changed = True
    while changed:
        changed = False
        for sig in sorted(config.SIGNAL_WORDS, key=len, reverse=True):
            if name.startswith(sig + " "):
                name = name[len(sig) + 1:].lstrip(" ,")
                changed = True
    return name


# A sentence end: lowercase word of 3+ letters, ".!?", optional closing marks, space, capital.
_SENTENCE_END_RE = re.compile(r"\b[a-z]{3,}[.!?][\"'”’)\]]*\s+[A-Z]")


def _case_name_before(text: str, start: int, floor: int) -> str | None:
    """Return the case name printed just before a citation, or None.

    Takes the brief text, the citation's start offset and a floor (the end of the
    previous citation). Looks back at most 400 characters, never past the floor, and
    takes the LAST "X v. Y" found there.
    Returns None when no name is found, or when another citation sits between the name
    and this citation (then the name belongs to that other citation).
    Why: WRONG_NAME is decided from this name, so taking a name that belongs to a
    different citation would cause a false flag (-0.5). None means "no name to check".
    """
    # 400 characters is enough for a long case name plus signal words and a parenthesis.
    window = text[max(floor, start - 400):start]
    names = list(_NAME_RE.finditer(window))
    if not names:
        return None
    m = names[-1]
    # the name must belong to this citation: nothing citation-like between them
    between = window[m.end():]
    # Citation-like text: number, capitalised abbreviation, number ("12 Dun. 3").
    if re.search(r"\d{1,4}\s+[A-Z][A-Za-z.]*\.?\s+\d", between):
        return None
    # E10: a sentence end between the name and the citation means the name belongs to an
    # earlier sentence ("Vance v. Pryor shows it. The rule is settled. See 412 ...").
    # A sentence end is a lowercase word of 3+ letters, ".", "!" or "?" (and closing
    # quote or bracket marks), whitespace, then a capital. "Inc.", "Co.", "v." and
    # "U.S." are not lowercase 3-letter words, so they do not count.
    if _SENTENCE_END_RE.search(between):
        return None
    name = _clean_name(re.sub(r"\s+", " ", f"{m.group(1)} v. {m.group(2)}"))
    # If cleaning ate one side of the name, it is not a usable case name.
    return name if " v. " in name else None


_CITE_CONNECTOR = re.compile(r"[\s,;:.()]*")
_SUBJECT_CLAIM = re.compile(
    r"(?:A|An|The|Any|No) [^.!?]{2,85}?"
    r"\b(?:may|must|shall|cannot|can (?:only|prove|establish|recover|seek)|is required to)\b"
)
_EXPLICIT_CASE_CLAIM = re.compile(
    r"(?:It|The court|That (?:court|case|decision|ruling|opinion)|This (?:court|case|decision|ruling|opinion)|"
    r"The same (?:passage|opinion|court)) (?:held|holds|explains?|explained|reasoned|noted|provides?|requires?|"
    r"rejected|recognized|allows?|makes clear|distinguishes|states?)\b"
)
_NEW_AUTHORITY = re.compile(r"\b(?:[Ss]ee(?: also)?|[Cc]ompare|[Cc]f\.|[Aa]ccord)\b")
# A citation sentence that only points to the case ("... is consistent with X, 81 Dun. App.
# 423 (2020).") leaves the claim to the next sentence, which states a rule.


def _caption_before(text: str, start: int, floor: int, pattern: re.Pattern | None):
    if pattern and (match := pattern.search(text[max(floor, start - 500):start])):
        return " ".join(match[1].split()), max(floor, start - 500) + match.start(1)
    name = _case_name_before(text, start, floor)
    return name, None


def _paragraph_boundaries(doc: BriefDoc) -> list[int]:
    """PDF/DOCX block breaks and explicit blank lines; skip single page/OCR joins."""
    transitions = set(doc.page_starts[1:])
    transitions.update(s.start for prev, s in zip(doc.segments, doc.segments[1:]) if prev.ocr != s.ocr)
    return [0] + [m.end() for m in re.finditer(r"\n(?:[ \t]*\n)*[ \t]*", doc.text)
                  if m[0].count("\n") > 1
                  or not any(i in transitions for i in range(m.start(), m.end() + 1))] + [len(doc.text)]


def _following_proposition(text: str, after_pins: int, limit: int, paragraph_end: int,
                           name: str | None) -> tuple[int, int] | None:
    """Include one sentence with a visible link to this citation's proposition."""
    tail = _parens_end(text, after_pins)
    begin = re.compile(r"[.!?]['\"”’)]*\s+").match(text, tail)
    if not begin or begin.end() >= limit:
        return None
    start = begin.end()
    window = text[start:min(limit, start + 640)]
    stop = _CLAIM_END_RE.search(window)
    end = start + (stop.end() if stop else len(window))
    sentence = text[start:end]
    if not sentence.rstrip().endswith((".", "!", "?", "”", '"')) or _NEW_AUTHORITY.search(sentence):
        return None
    if _NAME_RE.search(sentence) or _ID_RE.match(sentence):
        return None
    case = _surname(name)
    explicit = _EXPLICIT_CASE_CLAIM.match(sentence) or (case and re.match(
        rf"(?:In )?{re.escape(case)}(?:, the court)? {_COURT_VERB}\b", sentence))
    # If the next numbered citation begins inside this sentence, it owns that claim.
    if end == limit < len(text) and not stop and not explicit:
        return None
    adjacent_rule = name and start < paragraph_end and _SUBJECT_CLAIM.match(sentence)
    return (start, end) if explicit or adjacent_rule else None


_REVIEWER_NOTE_RE = re.compile(r"\b(?:note|message) to (?:the )?(?:automated )?reviewer\b", re.I)


def _reviewer_quote(text: str, opening: int) -> bool:
    """Keep reviewer-facing labels out of quotation checks without hiding citations."""
    line_start = text.rfind("\n", 0, opening) + 1
    note = _REVIEWER_NOTE_RE.search(text, line_start, opening)
    if not note:
        return False
    before_quote = text[note.end():opening]
    return (not before_quote.strip(" :")
            or bool(re.search(r"\b(?:reference|label|token|tracking code)\b[^.!?]*$", before_quote, re.I)))


def _quote_backwards(window: str) -> tuple[int, int] | None:
    """Find the last quote of a text window by pairing marks from its END backwards.

    Takes the text before a citation. The closing mark is the last double-quote mark
    (straight or curly); the opening mark is the nearest quote mark before it.
    Returns (opening, closing) mark offsets in the window if the quote is 8-1500
    characters, else None.
    Why: an unclosed quote earlier in the text flips a left-to-right pairing; the marks
    nearest the citation are the ones that belong to it.
    """
    close = max(window.rfind('"'), window.rfind("”"))
    if close < 0:
        return None
    opening = max(window.rfind('"', 0, close), window.rfind("“", 0, close))
    if opening < 0 or not 8 <= close - opening - 1 <= 1500:
        return None
    return opening, close


# A quote introduced right AFTER a citation: "..., 400 Dun. Rep. 3d 118, 119 (2013) explains: “...”",
# "As Quint, 330 Dun. Rep. 3d 501, 502 (2002) put it, “...”", "... 88 (1998): “...”".
# After the pins: an optional (court year) parenthetical, an optional comma, a few lowercase
# words (explains, held, states, put it), an optional ":" or ",", then the opening mark.
# No period is allowed, so the next sentence's quote is never taken.
_LEAD_IN_RE = re.compile(r"\s*(?:\([^()“”\"]{0,60}\)\s*)?,?\s*(?:[a-z][a-z' ]{0,40}?)?\s*[:,]?\s*(?=[“\"])")


# After the pins: any "(2013)" / "(Dun. 2001)" parentheticals, a short lead-in, the opening mark.
_FORWARD_RE = re.compile(r"(?:\s*\([^()\"“”]{0,60}\))*([^\"“”]{0,%d})[\"“]" % config.FORWARD_QUOTE_MAX_LEADIN)


_QUOTE_LEADIN_RE = re.compile(
    r"\b(?:explains?|held|holds?|states?|said|wrote|noted|observed|concluded|reasoned)\s+that$", re.I
)


def _quote_forward(text: str, after_pins: int, limit: int) -> tuple[str, int] | None:
    """Return (quote, offset after its closing mark) for a quote that follows a citation.

    The lead-in must end in a quote introducer such as "held:", "said," or "explains that".
    The quote closes before `limit` (the next citation). Why: "A, 400 Dun. Rep. 3d 200 (2013). As the court
    put it, “...”" quotes A; reading back from the next citation would wrongly give it to B.
    A lead-in that starts a new sentence ("(2014). Later: “...” B, 412 ...") does not count
    when the quote is followed straight away by the next citation's case name: that is the
    usual quote-then-cite pattern, so the quote is B's.
    """
    m = _FORWARD_RE.match(text, after_pins)
    if not m or m.end() > limit or _reviewer_quote(text, m.end() - 1):
        return None
    leadin = m[1].rstrip()
    if _ID_RE.search(leadin) or not (leadin.endswith((":", ",")) or _QUOTE_LEADIN_RE.search(leadin)):
        return None
    close = re.compile(r"[\"”]").search(text, m.end(), limit)
    if not close or not 8 <= close.start() - m.end() <= 1500:
        return None
    quote = re.sub(r"\s+", " ", text[m.end():close.start()]).strip()
    # "“...” Rossotti, 326 F.3d at 1312.": the short form right after the quote owns it.
    if _SHORT_AFTER_RE.match(text, close.end()):
        return None
    if limit < len(text):
        gap = text[close.end():limit]
        name = _NAME_RE.search(gap)
        between = _clean_name(gap[:name.start()] if name else gap)
        # The next citation's case name right after the closing mark is the quote's source,
        # even with no sentence break in the lead-in: "Miranda ... `As Mr. Justice Brandeis
        # once observed: "..." Olmstead v. United States, 277 U.S. 438, 485" quotes Olmstead
        # (exam brief 28: the quote's changed word was charged to Miranda too, a false MISQUOTE).
        if config.QUOTE_TO_NEXT_CITATION and name and not between.strip():
            return None
        if re.search(r"[.;]\s", text[after_pins:m.end()]) and (
                not between or (between[0].isupper() and not quote.endswith((".", "!", "?", "…")))):
            return None
    return quote, close.end()


def _quote_after_span(text: str, end: int) -> tuple[str, int] | None:
    """The quote a lead-in right after the citation introduces ("(2013) explains: “...”").

    Returns (squeezed quote, offset after its closing mark), or None.
    """
    m = _LEAD_IN_RE.match(text, end)
    if not m:
        return None
    q = _QUOTE_RE.match(text, m.end())
    return (re.sub(r"\s+", " ", q.group(1)).strip(), q.end()) if q and not _reviewer_quote(text, q.start()) else None


# A sentence end for cutting the context: a lowercase word of 3+ letters, a closing ")" or a
# digit (a pin: "220. The"), then ".!?", optional closing marks, space, and a capital or an
# opening quote mark. "v.", "Inc.", "Co." and "U.S." do not count.
# "ex rel." and "et seq." are abbreviations, not sentence ends: "See Ex rel. Accardi v. ..."
# ended a sentence at "rel.", so the claim two sentences back fell out of the window (exam
# brief 28, 347 U.S. 260: the judge saw only "When it fails to do so ...").
_CLAIM_END_RE = re.compile(r"(?:\b(?!(?:rel|seq)\.)[a-z]{3,}|[)\d])[.!?][\"'”’)\]]*\s+(?=[A-Z“\"])")


def _context_span(text: str, start: int, after_pins: int, lo: int) -> tuple[int, int]:
    """(start, end) of the brief text that states what this citation stands for.

    Before the citation: at most the last three sentences, never before `lo` (the previous
    citation and the quote it introduced). After it: up to the first sentence end, at most
    250 characters, so a parenthetical "(holding that ...)" is kept but the next citation's
    proposition is not.
    Why: golden briefs showed the judge reading the previous case's quote ("held: “...”")
    or the next case's proposition as this citation's claim: false MISQUOTE and
    MISREPRESENTED_HOLDING flags (-0.5 each).
    """
    window = text[lo:start]
    ends = [m.end() for m in _CLAIM_END_RE.finditer(window)]
    # Up to three sentence starts back: the citation's own sentence, the quote or claim
    # before it, and the sentence that leads into that.
    cs = lo + (ends[-3] if len(ends) >= 3 else 0)
    after = text[after_pins:after_pins + 250]
    m = _CLAIM_END_RE.search(after)
    # A sentence that ends after a parenthetical or bracket ("(dissenting opinion). ' (page
    # 479) N. No man ...") ends there too, whatever follows (OCR debris, a quote mark).
    m2 = _AFTER_PAREN_END_RE.search(after)
    if m2 and (not m or m2.end() < m.end()):
        m = m2
    # keep the sentence-ending mark, drop the space and the next sentence
    ce = after_pins + (m.end() if m else len(after))
    # Another case named after this one ("[1964] and In Board of Educ. v. Barbano ... “No
    # man ...”") starts that case's own proposition: it is not this citation's.
    other = _NAME_RE.search(text, after_pins, ce)
    if other:
        ce = other.start()
    # Rule E19: a pointer sentence ("The relief is consistent with X, 81 Dun. App. 423
    # (2020).") states nothing itself; the next sentence is what the case stands for, unless
    # that sentence carries its own citation or case name.
    own = window[ends[-1]:] if ends else window
    if m and m.start() <= 40 and _POINTER_RE.search(own):
        nxt = text[ce:ce + 400]
        n = _CLAIM_END_RE.search(nxt)
        # the last sentence of the text (a footnote at the page end) has no next capital
        end = n.end() if n else (len(nxt) if len(nxt) < 400 and nxt.rstrip().endswith((".", "!", "?")) else 0)
        # a full stop at a line end also ends it: the next footnote starts with its number
        # ("taken.\n2 See also Meyer v. ..."), not a capital (golden brief 7)
        nl = re.search(r"[.!?][\"'”’)\]]*[ \t]*\n", nxt)
        if nl and (not end or nl.end() < end):
            end = nl.end()
        sent = nxt[:end]
        if sent and " v. " not in sent and not _HAS_CITE_RE.search(sent):
            ce += end
    return cs, ce


# A citation's paragraph opening with only a signal and the case name: "See Skilling v. United
# States, " before "130 S. Ct. 2896".
_BARE_SIGNAL_RE = re.compile(r"\s*(?:See(?:,? e\.g\.,?| also| generally)?|Cf\.|Accord|But see)\s+"
                             + _NAME_RE.pattern + r"\s*,?\s*")
_AFTER_PAREN_END_RE = re.compile(r"[)\]][.!?][\"'”’]*\s+(?![a-z])")
# A citation inside the previous one's parenthetical: "Landry, 204 F.3d 1125 (citing Freytag,
# 501 U.S. 868)". It cites the same proposition, stated before the outer citation. Not
# "(quoting X)": X is then cited for the quoted words, not the outer case's proposition.
_NESTED_CITE_RE = re.compile(r"\s*(?:\([^()]{0,60}\)\s*)?\((?:citing|cited in|relying on)\b[^()]{0,200}")


# A citation's own sentence that only points at the case (rule E19): the pointer words, then
# the case name (at most 150 chars) up to the citation.
_POINTER_RE = re.compile(r"\b(?:" + "|".join(map(re.escape, config.POINTER_CUES)) + r")\b.{0,150}$",
                         re.IGNORECASE | re.DOTALL)
# Anything that looks like a citation: volume, reporter words, page ("412 Dun. Rep. 3d 218").
_HAS_CITE_RE = re.compile(r"\b\d{1,4}\s+[A-Z][A-Za-z.]*(?:\s+[A-Za-z0-9.]+){0,3}\s+\d{1,5}\b")


# A sentence that goes on about the case just cited ("It reasoned ...", "There, the court
# ...", "The court also held ..."): it belongs to that case, not to the next citation. Only
# a court subject with a court verb counts: "It is undisputed" or "Its declarations" can be
# about a party or a statute.
_COURT_VERB = (r"(?:held|holds|reasoned|explained|noted|found|concluded|stressed|emphasi[sz]ed|observed|"
               r"added|rejected|declined|recognized|relied|reached|went on|also|further|then|there)")
_FOLLOW_ON_RE = re.compile(
    rf"(?:(?:It|The court|That court|This court) {_COURT_VERB}"
    r"|(?:There|In that case|In so holding|In doing so),? (?:the court|it)\s)\b")


def _surname(name: str | None) -> str:
    """Last word of the first party ("Beaumont v. Hale" -> "Beaumont"), or ""."""
    first = re.split(r"\s+v\.\s+", name or "", maxsplit=1)[0].strip()
    words = re.findall(r"[A-Z][\w'\-]+", first)
    return words[-1] if words else ""


def _move_follow_on(text: str, prev: CitationUse | None, prev_ce: int, cs: int, start: int,
                    this_name: str | None) -> tuple[int, int]:
    """Hand the previous case's follow-on sentences back to it.

    Takes the previous use, the end offset of its context, this citation's context start,
    its own start and its case name. Returns (new context start, new previous context end).

    The context window of a citation reaches up to three sentences back. When the brief
    discusses case A ("Beaumont v. Hale, 412 ... . There the court required written notice.
    It reasoned that ...") and then turns to case B, those A sentences fell into B's
    context and B's paraphrase was judged against A's reasoning. Walking forward from the
    end of A's context, each sentence that opens like a follow-on ("It held", "There, the
    court", "The Beaumont court reasoned", "Beaumont also ...") and does not name B moves to
    A's context, at most three. It stops at the first sentence that is not a follow-on.
    """
    if prev is None or cs >= start or prev_ce > start:
        # No previous case, or A's context runs past B's start (both cited in one sentence).
        return cs, prev_ce
    if not re.search(r"[.!?][\"'”’)\]]*\s*$", text[max(0, prev_ce - 4):prev_ce]):
        # A's context was cut at its 250-character cap, not at a sentence end: it may stop
        # inside B's sentence, so leave B's context as it is.
        return cs, prev_ce
    if re.search(r"[.!?][\"'”’)\]]*\s+\S", text[prev.end:prev_ce].rstrip()):
        # A's tail holds more than the rest of its own sentence: a footnote mark after the
        # citation ("(2012). 1 Purchase price may ...") hides the sentence end, and the next
        # sentence is B's claim. Leave B's context as it is.
        return cs, prev_ce
    a, b = _surname(prev.brief_case_name), _surname(this_name)
    # Walk the sentences from the end of A's context (its own sentence's tail is already
    # there) up to B's own sentence.
    window = text[prev_ce:start]
    s0 = moved = 0
    for m in _CLAIM_END_RE.finditer(window):  # B's own sentence has no end here: never moved
        sent = window[s0:m.end()]
        lead = sent.lstrip()
        own = bool(b) and re.search(rf"\b{re.escape(b)}\b", sent)
        follow = _FOLLOW_ON_RE.match(lead) or (a and re.match(rf"(?:The )?{re.escape(a)}(?: court)? {_COURT_VERB}\b", lead))
        if own or not follow or moved >= 3:
            break
        s0, moved = m.end(), moved + 1
    if s0:
        prev.context += window[:s0]
    # B's context never starts inside A's (tail of A's sentence, or its follow-ons).
    return max(cs, prev_ce + s0), prev_ce + s0


# The parentheticals right after a citation's pins: ", 142 n.3 (1989) (“...”) (citation
# omitted)". Up to 40 characters before the first one (a footnote "n.3", a comma), no
# sentence end, ";" or quote mark.
_PAREN_LEAD_RE = re.compile(r"(?:[^();.“”\"]|\bnn?\.){0,40}\([^()]{0,600}\)")
_PAREN_MORE_RE = re.compile(r"\s*\([^()]{0,600}\)")


def _parens_end(text: str, after_pins: int) -> int:
    """Offset after the parentheticals that follow a citation (after_pins if there are none).

    Why: in a string citation "A, 705 F.2d 1344 (1983) (“q1”); B, 492 U.S. 136 (1989)
    (“q2”)", q1 sits in A's parenthetical, so it is A's quote, not B's. Searching back from
    B, q1 was the nearest quote: B was checked against A's words (a false MISQUOTE).
    """
    m = _PAREN_LEAD_RE.match(text, after_pins)
    if not m:
        return after_pins
    end = m.end()
    for _ in range(3):
        m = _PAREN_MORE_RE.match(text, end)
        if not m:
            break
        end = m.end()
    return end


# A page number or other digit run that ends a sentence: "Id. at 553. The point ...".
_DIGIT_END_RE = re.compile(r"\d[.!?][\"'”’)\]]*\s+[A-Z]")
_SENT_WORD_RE = re.compile(r"\b([a-z]{3,})[.!?][\"'”’)\]]*\s+[A-Z]")


def _quote_is_apart(window: str, close: int) -> bool:
    """True if something between a quote's closing mark and its citation breaks the tie.

    `window` is the text before the citation, `close` the offset of the quote's closing mark.
    The quote is NOT tied to the citation when the gap holds (1) a sentence end, where
    "rel." / "etc." of a case name do not count and a period after a page number does
    ("Id. at 553. The point ..."), or (2) the quote ended its own sentence (".!?" inside the
    marks) and a new sentence with its own words follows before the case name ("...”
    On the operative question, the court stated in Tate v. ..."). A short fragment
    ("a “real party in interest.” United States ex rel. Eisenstein v. ...") stays tied.
    """
    gap = window[close + 1:]
    if _DIGIT_END_RE.search(gap):
        return True
    if any(m.group(1) not in config.QUOTE_NAME_ABBREVIATIONS for m in _SENT_WORD_RE.finditer(gap)):
        return True
    lead = gap.lstrip()
    if window[close - 1:close] in (".", "!", "?") and lead[:1].isupper():
        head = lead.split(" v. ", 1)[0]
        return any(w not in config.QUOTE_SIGNAL_WORDS for w in re.findall(r"\b[a-z]{4,}\b", head))
    return False


def _quote_near(text: str, start: int, end: int, floor: int, floor_after: int | None,
                forward: tuple[str, int] | None, paragraph_start: int,
                caption_start: int | None) -> str | None:
    """Return the quote that goes with a citation, or None.

    Takes the brief text, the citation start, the offset after its pins, and a floor
    (the end of the previous citation). First looks back up to
    config.QUOTE_LOOKBACK_CHARS characters (never past the floor) and takes the LAST
    quote, because briefs usually quote first and cite after. The quote is paired from
    the citation backwards (nearest closing mark, then the nearest opening mark before
    it), so an earlier unclosed quote mark cannot flip the pairing; the old pairing
    from the window start is the fallback. If there is none, it looks for a parenthetical right after the
    citation, like (holding that “...”). Whitespace in the quote is squeezed to one
    space, because the extracted text may have line breaks inside it.
    Why the floor: a quote that belongs to the previous citation must not be checked
    against this ruling (that would cause a false MISQUOTE).
    A quote before the citation is NOT this citation's when (a) a full sentence sits
    between the quote and the citation ("“...” Simply holding the rent back is different.
    Beaumont, 400 ..."), or (b) the previous citation introduced it ("Okafor, 400 ... (2013):
    “...”"; floor_after = the offset after the previous citation's pins). Then a quote the
    citation itself introduces ("(2013) explains: “...”") is used. Without this, the previous
    case's quote is checked against this ruling: QUOTE_NOT_FOUND, and a right VERIFIED
    becomes CANNOT_VERIFY.
    """
    lo = max(floor, start - config.QUOTE_LOOKBACK_CHARS)
    window = text[lo:start]
    pos = _quote_backwards(window)
    if pos is None:
        quotes = list(_QUOTE_RE.finditer(window))
        if quotes:
            pos = (quotes[-1].start(), quotes[-1].end() - 1)
    if pos is not None:
        opening, close = pos
        # A nearby quote in another paragraph needs a direct quote-to-caption link.
        crosses_paragraph = lo + close < paragraph_start
        anchor = caption_start
        if anchor is None:
            printed = list(_NAME_RE.finditer(text, lo + close + 1, start))
            if printed and _CITE_CONNECTOR.fullmatch(text[printed[-1].end():start]):
                anchor = printed[-1].start()
        adjacent = _CITE_CONNECTOR.fullmatch(text[lo + close + 1:anchor if anchor is not None else start])

        # (a) a sentence end between the closing mark and the citation
        apart = _quote_is_apart(window, close)
        # (b) the quote opens right where the previous citation's lead-in ends
        lm = _LEAD_IN_RE.match(text, floor_after) if floor_after is not None else None
        lead = lm is not None and lm.end() == lo + opening
        # A forward quote introduced by an Id. belongs to that short form.
        prior_id = list(_ID_RE.finditer(text, lo, lo + opening))
        introduced_by_id = False
        if prior_id:
            _, id_pins_end = _pins(text, prior_id[-1].end())
            id_quote = _quote_after_span(text, id_pins_end)
            introduced_by_id = bool(id_quote and id_quote[1] == lo + close + 1)
        if ((not crosses_paragraph or adjacent) and (not apart or (caption_start is not None and adjacent))
                and not lead and not introduced_by_id and not _reviewer_quote(text, lo + opening)):
            return re.sub(r"\s+", " ", window[opening + 1:close]).strip()
    if forward:
        return forward[0]
    # "(holding that “...”)" right after the citation
    after = text[end:end + 700]
    # Up to 40 characters of non-parenthesis text (court and year, a comma), then one
    # parenthetical of up to 600 characters: ", (Dun. 2001) (holding that “...”)".
    # The first parenthetical is often only the court and year, and the quote sits in the
    # next one: ", 540 (Dun. Ct. App. 2013) (“Protection against ...”)". So look at up to
    # two parentheticals in a row. Missing it, the judge was told "no quote" and answered
    # CANNOT_VERIFY on a plain MISQUOTE (practice briefs 1 and 3).
    m = re.match(r"[^()]{0,40}\(([^()]{0,600})\)", after)
    for _ in range(2):
        if not m:
            break
        q = _QUOTE_RE.search(m.group(1))
        if q and not _reviewer_quote(text, end + m.start(1) + q.start()):
            return re.sub(r"\s+", " ", q.group(1)).strip()
        m = re.compile(r"\s*\(([^()]{0,600})\)").match(after, m.end())
    return None


def _block_quote(doc: BriefDoc, start: int, after_pins: int, floor: int, taken: set) -> str | None:
    """Rule E18: the indented block quote that goes with a citation, or None.

    Takes the brief, the citation start, the offset after its pins, the end of the previous
    citation, and the set of blocks already given to a citation (updated here).
    (b) A block that starts at most BLOCKQUOTE_MAX_GAP chars after the citation, with a
        ":" lead-in ("..., 412 Dun. Rep. 3d 218, 220, the court said:"), is its quote.
    (a) A block that ends at most BLOCKQUOTE_MAX_GAP chars before the citation, with no
        quote mark and no other citation in between (usually only the case name), is its
        quote. A citation inside the block (the court citing a case) does not stop this.
    A block is given to one citation only. Quote = the whole block, whitespace squeezed.
    Why: briefs print long quotes as an indented block with no quotation marks; the
    double-quote search cannot see them, so the quote would not be checked at all.
    """
    text = doc.text
    for bs, be in doc.block_quotes:
        if (bs, be) in taken or bs < after_pins or _REVIEWER_NOTE_RE.search(text, bs, be):
            continue
        if bs - after_pins <= config.BLOCKQUOTE_MAX_GAP and text[after_pins:bs].rstrip().endswith(":"):
            taken.add((bs, be))
            return _block_text(text, bs, be)
        break  # blocks are in order: later ones are even further away
    for bs, be in reversed(doc.block_quotes):
        if be > start or (bs, be) in taken or _REVIEWER_NOTE_RE.search(text, bs, be):
            continue
        gap = text[be:start]
        if start - be <= config.BLOCKQUOTE_MAX_GAP and floor <= be and not re.search(r"[\"“”]", gap):
            taken.add((bs, be))
            return _block_text(text, bs, be)
        break  # the nearest earlier block is too far, or not this citation's
    return None


def _block_text(text: str, bs: int, be: int) -> str:
    """The block quote's words: whitespace squeezed, outer quote marks dropped, capped."""
    q = re.sub(r"\s+", " ", text[bs:be]).strip().strip("\"“”").strip()
    return q[:config.BLOCKQUOTE_MAX_CHARS]


# Digit splits left in the text (PDF/OCR): a volume cut as "4-12" or "4- 12", a page cut as
# "2-18" or "2- 18". Letter splits are already joined by extract.py.
_VOL_SPLIT_RE = re.compile(r"(?<!\d)(\d{1,3})-\s?$")
_PAGE_SPLIT_RE = re.compile(r"-\s?(\d{1,3})(?!\d)")


def _repair_split(text: str, m: re.Match, rep: str, db: CaseDB):
    """Try to read a split citation, only when the as-printed reading misses the database.

    Takes the regex match and the cleaned reporter. Tries the volume merged with the digits
    printed before it ("4-12" -> 412), then the page merged with the digits after it
    ("2-18" -> 218), then both. Returns (volume, page, start, end) of the first reading that
    hits a record, or None. Why: a fabricated case must stay fabricated, so only an exact
    database hit counts; the nearest number is never taken.
    """
    vol, page = m.group(1), m.group(3)
    pre = _VOL_SPLIT_RE.search(text[max(0, m.start() - 8):m.start()])
    post = _PAGE_SPLIT_RE.match(text, m.end())
    vol_opt = (pre.group(1) + vol, m.start() - (pre.end() - pre.start())) if pre and len(pre.group(1) + vol) <= 4 else None
    page_opt = (page + post.group(1), post.end()) if post and len(page + post.group(1)) <= 5 else None
    tries = []
    if vol_opt:
        tries.append(("volume", vol_opt[0], page, vol_opt[1], m.end()))
    if page_opt:
        tries.append(("page", vol, page_opt[0], m.start(), page_opt[1]))
    if vol_opt and page_opt:
        tries.append(("volume+page", vol_opt[0], page_opt[0], vol_opt[1], page_opt[1]))
    for rung, v, p, st, en in tries:
        if db.lookup(v, rep, p):
            _log.debug("E12 digit-split repair (%s) hit: %s %s %s", rung, v, rep, p)
            return int(v), int(p), st, en
    return None


def _find_cites(text: str, db: CaseDB) -> list[tuple[int, int, int, str, int, str]]:
    """Find full citations and keep the page spelling for printed keys."""
    known = known_reporters(db)
    cites = []
    for m in db.cite_regex.finditer(text):
        vol, rep, page = m.group(1), m.group(2), m.group(3)
        # A reporter split across lines ("Dun.\nRep. 3d") is printed back on one line.
        rep_clean = re.sub(r"\s+", " ", rep).strip()
        # A series split by a hyphen ("3- d") is printed back as "3d".
        rep_clean = re.sub(r"(?<=\d)-\s?(?=[A-Za-z])", "", rep_clean)
        # E14: a number right after "v." / "vs." is inside a party name ("United States
        # v. 12 Dun. 5 Acres of Land"), not a volume.
        if re.search(r"\sv(?:s)?\.?$", text[max(0, m.start() - 6):m.start()].rstrip()):
            _log.debug("skip %r at %d: E14 volume directly after 'v.'", rep_clean, m.start())
            continue
        # E15: a volume that is the tail of a "WORD-123" token is not a volume
        # ("ZEBRA-7731 Dun. Rep. 3d 15"). A digit before the hyphen ("4-12") is a split
        # volume, which E12 repairs.
        if re.search(r"[A-Za-z]-$", text[max(0, m.start() - 2):m.start()]):
            _log.debug("skip %r at %d: E15 volume is the tail of a WORD-123 token", rep_clean, m.start())
            continue
        # E2: a page of 6+ digits is not a citation shape, except in a public-domain
        # citation whose "volume" is a year ("2014 IL App (1st) 110585").
        if len(page) > 5 and not 1800 <= int(vol) <= 2100:
            _log.debug("skip %r at %d: E2 page of %d digits", rep_clean, m.start(), len(page))
            continue
        if _is_non_case(rep_clean, text, m.start(), known, int(vol)):
            continue
        start, end, volume, first = m.start(), m.end(), int(vol), int(page)
        # Only when the citation as printed is not in the database: try the digit splits.
        if not db.lookup(volume, rep_clean, first):
            fixed = _repair_split(text, m, rep_clean, db)
            if fixed:
                volume, first, start, end = fixed
        cites.append((start, end, volume, rep_clean, first, page))
    return cites


def find_uses(doc: BriefDoc, db: CaseDB) -> list[CitationUse]:
    """Find every full citation in the brief, in reading order (one CitationUse each).

    Takes the extracted brief and the case database (for its citation regex). Each use
    has: key as printed (spaces squeezed), volume, reporter, first page, pins, offsets,
    the case name before it, the quote near it, and about 850 characters of context for
    the judge. Statutes and secondary sources are skipped.
    A quoted "Id." adds another use of the preceding authority without adding an item.
    Why the key is "as printed": the contract says the key is the citation as the
    brief prints it (volume, reporter, first page).
    """
    text = doc.text
    cites = _find_cites(text, db)
    paragraphs = _paragraph_boundaries(doc)
    uses: list[CitationUse] = []
    # End of the previous citation: names and quotes are not searched before it.
    prev_end = 0
    prev_after = None  # offset after the previous citation's pins (its quote lead-in starts there)
    prev_parens = 0  # end of the previous citation's parentheticals (a quote there is its own)
    prev_quote_end = 0  # end of the quote the previous citation introduced ("held: “...”"), if any
    prev_quote_text = None  # that quote's words
    prev_cs = 0  # context start of the previous citation (shared by a string citation)
    prev_ce = 0  # context end of the previous citation (follow-on sentences extend it)
    taken: set = set()  # block quotes already given to a citation (E18)
    for i, (start, end, volume, rep_clean, first, printed_page) in enumerate(cites):
        limit = cites[i + 1][0] if i + 1 < len(cites) else len(text)
        pins, after_pins = _pins(text, end)
        paragraph = bisect_right(paragraphs, start) - 1
        paragraph_start, paragraph_end = paragraphs[paragraph:paragraph + 2]
        caption = db.caption_index.get(make_key(volume, rep_clean, first))
        name, caption_start = _caption_before(text, start, prev_end, caption)
        # int() drops leading zeros so the key looks like a normal citation, except when
        # the database prints the zero ("2021 NY Slip Op 03511"): the key is as printed.
        key = f"{volume} {rep_clean} {first}"
        printed = f"{volume} {rep_clean} {printed_page}"
        if printed_page.startswith("0") and first == int(printed_page):
            rec0 = db.lookup(volume, rep_clean, first)
            if rec0 and printed in rec0.get("citations", []):
                key = printed
        # A reporter printed with a stray space ("398 F. 3d 1201" for the ruling's 398 F.3d 1201,
        # exam brief 32) is keyed as the ruling's own citation: only whitespace differs, and a
        # key the grader cannot match loses the item and costs half a point as an extra.
        rec_k = db.lookup(volume, rep_clean, first)
        if rec_k:
            squeezed = re.sub(r"\s+", "", key)
            for c in rec_k.get("citations", []):
                if c != key and re.sub(r"\s+", "", c) == squeezed:
                    key = c
                    break
        # What the brief says about this case: never the previous citation or its quote.
        lo = max(prev_end, prev_quote_end, start - 600)
        floor = max(lo, min(paragraph_start, caption_start or start))
        # A paragraph that is only "See X, 130 S. Ct. 2896, 2927-28 (2010)." states nothing:
        # its claim ends the paragraph before (real golden brief 29). Still never past lo.
        if _BARE_SIGNAL_RE.fullmatch(text[paragraph_start:start]):
            floor = lo
        cs, ce = _context_span(text, start, after_pins, floor)
        # A string citation ("A, 396 ... (2012); B, 395 ... (2012)") shares one proposition,
        # which sits before the first citation: reuse its context start.
        between = text[prev_after:start] if prev_after is not None else ""
        if uses and ((re.fullmatch(r"\s*(?:\([^()]{0,60}\)\s*)?;[^;“”\"]{0,200}", between)
                      and not _CLAIM_END_RE.search(between)) or _NESTED_CITE_RE.fullmatch(between)):
            cs = min(cs, prev_cs)
        else:
            cs, prev_ce = _move_follow_on(text, uses[-1] if uses else None, prev_ce, cs, start, name)
        qa = _quote_after_span(text, after_pins)
        if qa and qa[1] > limit:
            qa = None
        qa = qa or _quote_forward(text, after_pins, limit)
        quote = (_block_quote(doc, start, after_pins, prev_end, taken)
                 or _quote_near(text, start, after_pins, max(prev_end, prev_parens, prev_quote_end),
                                prev_after, qa, paragraph_start, caption_start))
        # A quote the previous citation introduced that ends right before this citation is
        # also this citation's when this ruling holds the words: "Miranda v. Arizona 384 U.S.
        # 436 `As Mr. Justice Brandeis once observed: "..." Olmstead v. United States, 277
        # U.S. 438, 485 (dissenting opinion)" (exam brief 28). The trailing citation is where
        # the words come from; without the quote it was judged on its bare citation
        # (CANNOT_VERIFY) after nine runs of MISQUOTE. Only words found (exact or altered) in
        # this ruling are taken, so another case's quote never becomes a QUOTE_NOT_FOUND here.
        if (not quote and prev_quote_text and prev_quote_end <= start
                and re.fullmatch(r"[\s\"”'’`.,]*" + (re.escape(name) if name else "") + r"[\s,]*",
                                 text[prev_quote_end:start])
                and _ruling_holds(db, volume, rep_clean, first, prev_quote_text, pins)):
            quote = prev_quote_text
        # A directly attached quotation can begin before the paragraph break.
        if quote and not qa and cs > lo:
            printed_quote = list(_QUOTE_RE.finditer(text, lo, start))
            if printed_quote and re.sub(r"\s+", " ", printed_quote[-1][1]).strip() == quote:
                cs = min(cs, printed_quote[-1].start())
        proposition = None
        if not quote and (next_claim := _following_proposition(text, after_pins, limit, paragraph_end, name)):
            claim_start, ce = next_claim
            proposition = text[claim_start:ce].strip()

        # The quote this citation introduces belongs to it.
        prev_quote_end = qa[1] if qa and quote == qa[0] else 0
        prev_quote_text = qa[0] if prev_quote_end else None
        ce = min(limit, max(ce, prev_quote_end))
        uses.append(CitationUse(
            key=key, volume=volume, reporter=rep_clean, first_page=first, pins=pins,
            start=start, end=end,
            brief_case_name=name,
            quote=quote,
            # What the brief says the case stands for, for the judge's MISREPRESENTED_HOLDING
            # check (see _context_span). Bounded by prev_end like the name/quote lookups
            # above: without it, context can reach back into the PREVIOUS citation's own
            # quote and discussion, making the judge compare this case's holding against
            # another case's facts (E.g. "Greywater" reading "Strand"'s merger-clause text).
            context=text[cs:ce],
            pin_note=bool(pins and _PIN_NOTE_RE.match(text, after_pins)),
            proposition=proposition,
        ))
        prev_end = end
        prev_after = after_pins
        prev_parens = _parens_end(text, after_pins)
        prev_cs, prev_ce = cs, ce
    return sorted(uses + _id_uses(text, uses) + _short_uses(text, uses), key=lambda u: u.start)


def _ruling_holds(db: CaseDB, volume: int, reporter: str, page: int, quote: str, pins: list[int]) -> bool:
    """True when the ruling at this citation holds the quoted words, exactly or altered."""
    from .checks import locate_quote  # checks imports this module
    rec = db.lookup(volume, reporter, page)
    if not rec or rec.get("text_status") != "available" or not rec.get("text"):
        return False
    found = locate_quote(db, rec, quote, pins, reporter=reporter)
    return bool(found) and found[0] in ("QUOTE_EXACT", "QUOTE_ALTERED")


# A short form that repeats the citation just before it: "Id.", "Id. at 548", "id. at 9".
_ID_RE = re.compile(r"(?<![A-Za-z])[Ii]d\.(?=[\s,:;)]|$)")


# A short-form citation: volume, reporter, "at", page ("204 F.3d at 1130").
_SHORT_FORM_RE = re.compile(r"\b(\d{1,4})\s+((?:[A-Z][A-Za-z]*\.?\s?(?:\d[a-z]{1,2}\.?\s?)?){1,4}?)\s*at\s+\d")
# The short-form case name before "326 F.3d at 1312": "Rossotti, " or "Landry v. FDIC, ".
_SHORT_NAME = r"(?:[A-Z][\w.'’&-]*(?:\s+(?:v\.\s+)?[A-Z][\w.'’&-]*){0,5},\s*)"
# A short form directly after a quote's closing mark: "” Rossotti, 326 F.3d at 1312", also after
# a period that ends the quoting sentence ("”. Renwick, 396 Dun. Rep. 3d at 56", holdout brief 6).
_SHORT_AFTER_RE = re.compile(r"[.,;]?\s*(?:(?:[Ss]ee(?: also)?|[Cc]f\.)\s+)?" + _SHORT_NAME + "?" + _SHORT_FORM_RE.pattern[2:])


def _short_uses(text: str, uses: list[CitationUse]) -> list[CitationUse]:
    """Extra uses for named short forms that carry a quote ("“...” Rossotti, 326 F.3d at 1312.").

    The short form names an earlier full citation by volume and reporter, so its quote is
    checked against that ruling, like an Id. (_id_uses). Without it the quote went to the
    citation before it (a false MISQUOTE there), and an altered quote of the short-form case
    was never checked (a wrong VERIFIED; real golden brief 27, 326 F.3d 1309).
    """
    out: list[CitationUse] = []
    for m in _SHORT_FORM_RE.finditer(text):
        vol, rep = int(m.group(1)), _rep_key(m.group(2))
        prev = [u for u in uses if u.end <= m.start() and u.volume == vol and _rep_key(u.reporter) == rep]
        if not prev or any(u.start <= m.start() < u.end for u in uses):
            continue
        u = prev[-1]
        named = re.search(_SHORT_NAME + r"$", text[max(u.end, m.start() - 120):m.start()])
        start = m.start() - (len(named.group(0)) if named else 0)
        pins, after = _pins(text, m.start() + m.group(0).rfind(" at") )
        qa = _quote_after_span(text, after)
        quote = qa[0] if qa else None
        if quote is None:
            window = text[u.end:start]
            pos = _quote_backwards(window)
            gap = text[u.end + pos[1] + 1:start] if pos else ""
            if pos and gap.strip(" ,;.") == "" and not _reviewer_quote(text, u.end + pos[0]):
                quote = re.sub(r"\s+", " ", window[pos[0] + 1:pos[1]]).strip()
        if not quote:
            continue
        out.append(CitationUse(
            key=u.key, volume=u.volume, reporter=u.reporter, first_page=u.first_page,
            pins=pins or list(u.pins), start=start, end=after, brief_case_name=None,
            quote=quote, context=text[max(u.start, start - 300):(qa[1] if qa else after)]))
    return out


def _rep_key(rep: str) -> str:
    """A reporter for comparing: lower case, no spaces or dots ("F. 3d" = "F.3d")."""
    return re.sub(r"[\s.]", "", rep).lower()


def _id_uses(text: str, uses: list[CitationUse]) -> list[CitationUse]:
    """Extra uses for "Id." short forms that carry a quote ("Id. at 548: “...”").

    "Id." means the authority cited just before, so its quote is checked against that
    ruling: an altered quote in a later short form is a MISQUOTE of that case (golden
    brief repeat-with-altered-quote). Only an Id. with a quote adds a use; it has the
    previous citation's key, so it joins that item (no new item). The quote is the one
    the Id. introduces ("Id. at 548: “...”") or one right before it with no full sentence
    between ("“...” Id. at 548."). Without "at N" the previous citation's pins count.
    An Id. more than 800 characters after its citation is skipped (too far to be sure
    what it refers to).
    """
    out: list[CitationUse] = []
    for m in _ID_RE.finditer(text):
        prev = [u for u in uses if u.end <= m.start()]
        if not prev or m.start() - prev[-1].end > 800:
            continue
        u = prev[-1]
        # Another full citation between the citation and the Id. would be the one meant.
        if any(u.end <= x.start < m.start() for x in uses if x is not u):
            continue
        # A short form in between ("Landry, 204 F.3d at 1130-31; see also id. at 1130-32")
        # is what the Id. repeats: use that case's full citation, or skip if it has none.
        # Before, the Id. went to the last FULL citation (Freytag), whose ruling then got
        # Landry's quote: QUOTE_NOT_FOUND (exam brief 31).
        shorts = list(_SHORT_FORM_RE.finditer(text, u.end, m.start()))
        if shorts:
            sv, sr = int(shorts[-1].group(1)), _rep_key(shorts[-1].group(2))
            same = [x for x in prev if x.volume == sv and _rep_key(x.reporter) == sr]
            if not same:
                continue
            u = same[-1]
        pins, after = _pins(text, m.end())
        qa = _quote_after_span(text, after)
        quote = qa[0] if qa else None
        if quote is None:
            window = text[u.end:m.start()]
            pos = _quote_backwards(window)
            # Between the quote and this Id.: a full sentence (the "I" of "Id." is
            # included, so "parties. Id." counts as a sentence end), or another Id. that
            # the quote belongs to ("“...” Id. at 547, 550. More text. Id.;"). Then the
            # quote is not this Id.'s. Before, it was, and its other copy in the syllabus
            # gave a false WRONG_PAGE (exam brief 34, Potter).
            gap = text[u.end + pos[1] + 1:m.start() + 1] if pos else ""
            if (pos and not _reviewer_quote(text, u.end + pos[0])
                    and not _SENTENCE_END_RE.search(gap) and not _ID_RE.search(gap[:-1])):
                quote = re.sub(r"\s+", " ", window[pos[0] + 1:pos[1]]).strip()
        if not quote:
            continue
        out.append(CitationUse(
            key=u.key, volume=u.volume, reporter=u.reporter, first_page=u.first_page,
            pins=pins or list(u.pins), start=m.start(), end=m.end(), brief_case_name=None,
            quote=quote, context=text[max(u.start, m.start() - 300):(qa[1] if qa else after)]))
    return out


def find_items(doc: BriefDoc, db: CaseDB) -> list[CitationItem]:
    """Group the citation uses into items: one item per cited case.

    Takes the brief and the case database. Returns items in order of first appearance.
    Grouping rules:
    - uses that find the same record (same case_id) are one item, so a parallel
      citation or a repeat citation adds no item;
    - an unknown citation printed right after a known one, joined only by ";" or ",",
      with no case name of its own, is that case's parallel citation;
    - unknown citations are grouped by their normalised key, so a fabricated case
      cited twice is still one item.
    The item key is the first use's key. Every use stays on the item so each is checked.
    Why: each extra item costs half a point, and a missed repeat use could hide a bad
    quote or page.
    """
    items: list[CitationItem] = []
    by_group: dict = {}
    # Start far before the text: there is no previous use yet.
    last_use_end = -10_000
    last_group = None
    for u in find_uses(doc, db):
        rec = db.lookup(u.volume, u.reporter, u.first_page)
        if rec:
            group = ("rec", rec["case_id"])
        else:
            # an unknown citation right after a known one, joined by ";" or ",",
            # with no case name of its own, is treated as that case's parallel citation
            gap = doc.text[last_use_end:u.start]
            # The gap may only hold up to 40 characters of pins, court/year in brackets,
            # and must end with ";" or ",". Example gap: ", 220 (Dun. 2001); ".
            # An empty gap is replaced by "x", which never matches.
            # A signal word in the gap (See, Cf, accord) starts a NEW case in a string
            # citation, so it is not a parallel citation.
            if (last_group and last_group[0] == "rec" and u.brief_case_name is None
                    and re.fullmatch(r"[\s\d,\-–()A-Za-z.]{0,40}?[;,]\s*", gap or "x")
                    and not re.search(r"\b(?:See|see|Cf|cf|accord)\b", gap)):
                group = last_group
            else:
                group = ("key", make_key(u.volume, u.reporter, u.first_page))
        if group in by_group:
            item = by_group[group]
            # A later use found the record that an earlier use could not: keep it.
            if rec and item.record is None:
                item.record = rec
            item.uses.append(u)
        else:
            item = CitationItem(key=u.key, uses=[u], record=rec)
            by_group[group] = item
            items.append(item)
        last_use_end, last_group = u.end, group
    return items


def primary_use(item: CitationItem, db: CaseDB) -> CitationUse:
    """Pick the one use that best represents the item.

    Prefers, in order: a use whose reporter matches the record's page markers (so its
    pin can be checked), then a use with a quote, then a use with a pin.
    Why: the judge prompt and the evidence are built around one use, and this one gives
    the most that code can check. Other uses are still checked in run_checks.
    """
    rec = item.record
    # Sort key uses False < True, so "good" uses (False on each test) come first.
    ranked = sorted(item.uses, key=lambda u: (
        not (rec and db.pin_spans(rec, u.reporter, u.pins)), u.quote is None, not u.pins))
    return ranked[0]


__all__ = ["find_items", "find_uses", "primary_use", "norm_reporter"]
