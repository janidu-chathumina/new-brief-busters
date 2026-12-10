"""Code checks: everything code can decide exactly, with no AI.

Pipeline step: 5 (CODE CHECKS). It runs after lookup and before the AI judge.

What it does: for each item it compares the brief with the ruling and writes a list of
findings (short facts with a code). The judge and assemble steps read these findings.
code_verdict() also turns findings into a verdict when there is no AI judgement.

Why it exists: "code decides everything it can, the AI only judges meaning". Code is
fast, free and gives the same answer every time (Cost 25%, Speed 15%), and it is exact
on names, quotes and pages, which protects Quality (35%).

Finding codes (what each one means):
  NOT_FOUND             the citation matches no record -> FABRICATED_CASE
  UNAVAILABLE           the record has no text (text_status not "available") -> CANNOT_VERIFY
  NAME_MATCH            the brief's case name matches the database name (score = similarity;
                        parties printed in the other order still match, see name_compare)
  NAME_MISMATCH         clearly a different name -> WRONG_NAME
  NAME_UNSURE           in between (e.g. short forms like "Ass'n"); the judge decides
  QUOTE_EXACT           the quote is in the ruling word for word (brackets/ellipses allowed)
  QUOTE_ALTERED         a close but different passage was found (score = how close)
  QUOTE_NOT_FOUND       no passage is close enough
                        (spans of all QUOTE_* codes are offsets in the ORIGINAL ruling text)
  QUOTE_KEYWORD_CHANGE  the difference flips the meaning: a negation added or dropped,
                        or a key word swapped (void/voidable, shall/may ...)
  QUOTE_ELLIPSIS        the quote is exact but uses "..."; detail = the words left out
  PAGE_OK               the quote is on (one of) the pin page(s)
  PAGE_MISMATCH         the quote is in the ruling but on another page -> WRONG_PAGE
  PIN_OUT_OF_RANGE      the pin page is outside the ruling's pages -> WRONG_PAGE
  PAGE_UNCHECKED        the pin is in a parallel reporter, so its page cannot be checked
  IN_DISSENT            the quoted words are in a dissent -> MISREPRESENTED_HOLDING
  OVERRULE_CANDIDATE    a later ruling (decided on or before as_of) seems to overrule it
  OVERRULED_OTHER_GROUNDS  the same, but "on other grounds" (may still be good law)
                        (record_id = the overruling ruling; span = its overruling sentence)
  OVERRULED_IN_PART     the same, but only one holding ("to the extent X held ...",
                        "insofar as"): not an error by itself, the judge decides
  OVERRULE_HINT         the same, but only vague wording ("we abandon X", "X is overturned"):
                        not an error by itself, the judge decides
"""
from __future__ import annotations

import difflib
import re

from . import config
from .casedb import CaseDB
from .citations import primary_use
from .datatypes import CitationItem, CitationUse, Finding
from .textnorm import norm_loose


# ------------------------------------------------------------------ names
def _name_tokens(party: str) -> set[str]:
    """Turn one party name into a set of clean words for comparing.

    Lower case, dots trimmed, short forms expanded with config.NAME_ABBREVIATIONS
    ("Ass'n" -> "association", "Dep't" -> "department") and filler words dropped
    (config.NAME_STOPWORDS: the, of, inc, company ...).
    Why: briefs abbreviate names in standard ways; without this "Nat'l Bank" and
    "National Bank" would look different and cause a false WRONG_NAME.
    """
    toks = []
    # Words of letters, digits and ' & . (so "ass'n", "l.l.c" and "&" stay whole).
    for t in re.findall(r"[a-z0-9'&.]+", party.lower()):
        t = t.strip(".")
        t = config.NAME_ABBREVIATIONS.get(t, t)
        # split(): an abbreviation mapped to "" (e.g. "inc") disappears here.
        for w in t.split():
            if w and w not in config.NAME_STOPWORDS:
                toks.append(w)
    return set(toks)


def _split_parties(name: str) -> tuple[str, str]:
    """Split a case name into its two parties: 'Smith v. Jones' -> ('Smith', 'Jones').

    Accepts " v. ", " v ", " vs. " and " vs " in either case (OCR of a scanned citation
    can read "v." as "V."). If there is no "v.", returns (name, "") so the caller still
    works.
    """
    parts = re.split(r"\s+v\.?\s+|\s+vs\.?\s+", name, maxsplit=1, flags=re.I)
    return (parts[0], parts[1]) if len(parts) == 2 else (name, "")


def name_compare(brief_name: str, db_name: str) -> tuple[float, bool]:
    """Compare the brief's case name with the database name. Returns (score, reversed).

    Score is 0.0 to 1.0. Each side is compared on its own: shared words / words in the
    SHORTER side ("containment"), and the score is the lower of the two sides.
    Why containment: briefs often shorten names ("Smith v. Jones" for "John Smith v.
    Robert Jones, Inc."), which is not an error, so the shorter name only has to be
    contained in the longer one. Why the lower side: a name with one party right and
    the other wrong is still a wrong name.
    Rule M3, parties reversed: some briefs print "Benning v. Harlow" for "Harlow v.
    Benning". That is the same case, so the score is also computed with the brief's two
    parties swapped, capped at config.NAME_REVERSED_MAX (a reversed order is slightly
    less sure than an exact one). The reversed reading counts only when it is a clear
    match (>= config.NAME_MATCH_MIN); a weak one (different cases that share generic
    words) is ignored. The larger score wins; reversed is True only when the swapped
    score is strictly larger. A really different party still scores low in both orders.
    Rounded to 2 places for stable thresholds.
    """
    p1, p2 = _split_parties(brief_name)
    b1, b2 = _name_tokens(p1), _name_tokens(p2)
    d1, d2 = map(_name_tokens, _split_parties(db_name))

    def contain(a: set[str], b: set[str]) -> float:
        """Share of the smaller word set found in the other one.

        Both empty -> 1.0 (nothing to compare, no conflict). One empty -> 0.0.
        """
        if not a or not b:
            return 0.0 if (a or b) else 1.0
        return len(a & b) / min(len(a), len(b))

    straight = round(min(contain(b1, d1), contain(b2, d2)), 2)
    # A name with no " v. " has nothing to swap (its second party is empty).
    if not p2:
        return straight, False
    swapped = round(min(contain(b2, d1), contain(b1, d2)), 2)
    # The reversed reading only counts when it is a CLEAR match. A weak reversed score
    # (two different cases that share words like "Mills" or "Holdings") must not lift a
    # mismatch into the "unsure" band, or a planted WRONG_NAME would be lost.
    if swapped < config.NAME_MATCH_MIN:
        return straight, False
    swapped = min(swapped, config.NAME_REVERSED_MAX)
    return (swapped, True) if swapped > straight else (straight, False)


def name_similarity(brief_name: str, db_name: str) -> float:
    """Return how well the brief's case name matches the database name (0.0 to 1.0).

    Thin wrapper over name_compare() that keeps only the score (see there for the rules,
    including the reversed-parties case).
    """
    return name_compare(brief_name, db_name)[0]


# ------------------------------------------------------------------ quotes
# Very common words. They are ignored when deciding if a window of the ruling could hold
# the quote (they appear everywhere, so they prove nothing).
_COMMON = {"the", "a", "an", "of", "to", "and", "or", "in", "on", "for", "is", "that", "by", "be",
           "it", "as", "at", "with", "this", "its", "was", "are", "from"}
# An ellipsis with the spaces around it: "...", ". . ." or the single character "…".
_ELLIPSIS = re.compile(r"\s*(?:\.\s?\.\s?\.|…)\s*")
# A bracketed change of up to 40 characters: "[t]he", "[the court]", "[emphasis added]".
_BRACKET = re.compile(r"\[[^\]]{0,40}\]")


def _quote_regex(quote: str) -> tuple[re.Pattern | None, bool]:
    """Build a regex that finds the brief's quote in the normalised ruling text.

    Returns (pattern, has_ellipsis). Pattern is None if the quote is shorter than 6
    characters after cleaning (too short to check safely).
    How the contract's "brackets and ellipses are allowed" rule is handled:
    - an ellipsis may stand for up to 600 characters of left-out text;
    - a [bracket] may stand for up to 4 words of the ruling ("[t]he" for "The").
    The words outside brackets and ellipses must match exactly. Word boundaries at the
    ends stop "void" from matching inside "voidable" (a classic meaning flip).
    Whether the left-out words change the meaning is for the judge (QUOTE_ELLIPSIS).
    """
    # Same clean-up as the ruling text (case, quotes, dashes, spaces, page markers).
    q = norm_loose(quote).strip(" .,;:")
    if len(q) < 6:
        return None, False
    has_ellipsis = bool(_ELLIPSIS.search(q))
    # The pieces of the quote between ellipses.
    frags = [f.strip(" ,;") for f in _ELLIPSIS.split(q) if f.strip(" ,;")]
    parts = []
    for f in frags:
        pieces = _BRACKET.split(f)
        # Between bracket pieces allow 0 to 4 words of any text (lazy, fewest first).
        # Single and double quote marks are interchangeable: legal style puts a quote
        # inside a quote in single marks, while the ruling prints it in double marks.
        pat = r"(?:\S+\s?){0,4}?".join(re.sub(r"\\?['\"]", "[\"']", re.escape(p.strip()))
                                       + (r"\s?" if p.endswith(" ") else "") for p in pieces)
        parts.append(pat)
    # word boundaries: "void" must not match inside "voidable"
    # Fragments are joined by up to 600 characters of any text (what the ellipsis left
    # out). re.S lets "." match newlines too.
    return re.compile(r"(?<![a-z0-9])" + r".{0,600}?".join(parts) + r"(?![a-z0-9])", re.S), has_ellipsis


def _map_span(idx: list[int], s: int, e: int) -> tuple[int, int]:
    """Turn a (start, end) span in the normalised text into original-text offsets.

    `idx` maps each normalised character to its original offset (from db.normed()).
    The end is the original offset of the last character plus one. Why: evidence must
    be cut from the ORIGINAL ruling text to be an exact substring.
    """
    return idx[s], idx[max(s, e - 1)] + 1


def locate_quote(db: CaseDB, rec: dict, quote: str, pins: list[int] | None = None):
    """Find the brief's quote in the ruling.

    Returns (code, span, score, detail), or None if the quote is too short to check.
    - code is QUOTE_EXACT, QUOTE_ALTERED or QUOTE_NOT_FOUND;
    - span is (start, end) in ORIGINAL ruling text offsets (None when not found);
    - score is 1.0 for exact, else the fuzzy similarity (0 to 1);
    - detail is the left-out words (exact with ellipsis) or a word diff (altered).
    When the quote occurs more than once, the occurrence on a pin page wins, so a
    correct pin is not reported as WRONG_PAGE.
    Page markers are removed before matching, so a quote that crosses a page break
    (`*220`) in the ruling is still found.
    """
    norm, idx = db.normed(rec)
    rx, has_ellipsis = _quote_regex(quote)
    if rx is None:
        return None
    ms = list(rx.finditer(norm))
    m = ms[0] if ms else None
    if len(ms) > 1 and pins:
        for cand in ms:
            # Either end of the match on a pin page is enough (quote across a page break).
            if db.page_of(rec, idx[cand.start()]) in pins or db.page_of(rec, idx[cand.end() - 1]) in pins:
                m = cand
                break
    if m:
        detail = ""
        if has_ellipsis:
            detail = _omitted(norm, m, quote)
            # A quote that starts or ends with an ellipsis cuts its sentence short. The
            # cut-off words can flip the meaning ("existed …" drops "long enough that ..."),
            # so the judge gets them too.
            detail = " | ".join(x for x in (_cut_at_ends(norm, m, quote), detail) if x)[:300]
        return "QUOTE_EXACT", _map_span(idx, m.start(), m.end()), 1.0, detail
    # fuzzy: best window over sentence-sized chunks
    # No exact match: slide a window of about the quote's length over the ruling's words
    # and keep the most similar one. This finds MISQUOTE candidates and their place.
    qw = norm_loose(_BRACKET.sub(" ", _ELLIPSIS.sub(" ", quote))).split()
    if not qw:
        return None
    # Every word of the ruling with its start and end offset in the normalised text.
    tw = [(mm.group(0), mm.start(), mm.end()) for mm in re.finditer(r"\S+", norm)]
    words = [w for w, _, _ in tw]
    qset = set(qw) - _COMMON
    n = len(qw)
    # A window must share at least half of the quote's content words (and at least 2)
    # before the slower similarity test runs. This keeps the search fast.
    need = max(2, len(qset) // 2)
    best = (0.0, 0, 0)
    # Move the window by a quarter of the quote length each time.
    step = max(1, n // 4)
    for i in range(0, max(1, len(words) - n // 2), step):
        win = words[i:i + n]
        if len(qset & set(win)) < need:
            continue
        # Try a few window lengths (quote length +/- 2 words, for added/dropped words)
        # and a few start shifts (half a step back and forward) around this spot.
        for L in (n - 2, n, n + 2):
            if L <= 0:
                continue
            for j in (i - step // 2, i, i + step // 2):
                if j < 0:
                    continue
                cand = words[j:j + L]
                # Word-level similarity, 0 to 1 (autojunk off: do not ignore common words).
                r = difflib.SequenceMatcher(None, qw, cand, autojunk=False).ratio()
                if r > best[0]:
                    best = (r, j, j + len(cand))
    score, a, b = best
    # Below config.QUOTE_FUZZY_MIN (0.60) the passage is too different to be "the same
    # quote, altered"; the quote is reported as not found.
    if score < config.QUOTE_FUZZY_MIN or b <= a:
        return "QUOTE_NOT_FOUND", None, round(score, 2), ""
    s, e = tw[a][1], tw[b - 1][2]
    found = words[a:b]
    return "QUOTE_ALTERED", _map_span(idx, s, e), round(score, 2), _word_diff(qw, found)


def _omitted(norm: str, m: re.Match, quote: str) -> str:
    """Return the words an ellipsis left out of an exact quote.

    Takes the normalised ruling text, the exact match and the brief's quote. Returns
    the left-out text, pieces joined by " | ", at most 300 characters.
    Why: "..." is allowed only if the meaning stays the same (e.g. dropping "not" or
    "unless ..." changes it). Code cannot judge meaning, so the judge gets these words.
    """
    frags = [f for f in _ELLIPSIS.split(norm_loose(quote)) if f.strip()]
    span = norm[m.start():m.end()]
    out, pos = [], 0
    for f in frags:
        # Find each fragment in the matched span by its first 20 characters; the text
        # between the end of one fragment and the start of the next was left out.
        k = span.find(f.strip(" ,;")[:20], pos)
        if k > pos and pos:
            out.append(span[pos:k].strip())
        if k >= 0:
            pos = k + len(f.strip(" ,;"))
    return " | ".join(o for o in out if o)[:300]


def _cut_at_ends(norm: str, m: re.Match, quote: str) -> str:
    """The words of the ruling's sentence cut off by an ellipsis at the start or end of a quote.

    Returns "start cut: ... | end cut: ..." (each at most 150 characters), or "" when the
    quote has no ellipsis at its ends or the cut leaves out nothing.
    """
    q = norm_loose(quote).strip(" ,;:\"'")
    out = []
    if re.match(r"(?:\.\s?\.\s?\.|…)", q):
        k = max(norm.rfind(c, 0, m.start()) for c in ".;!?")
        cut = norm[k + 1:m.start()].strip()
        if cut:
            out.append(f"start cut: {cut[-150:]}")
    if re.search(r"(?:\.\s?\.\s?\.|…)[.\s]*$", q):
        ends = [norm.find(c, m.end()) for c in ".;!?"]
        e = min((x for x in ends if x >= 0), default=len(norm))
        cut = norm[m.end():e].strip()
        if cut:
            out.append(f"end cut: {cut[:150]}")
    return " | ".join(out)


# Words that limit or reverse a rule. A quote that stops ("...") before such words states
# the rule without its condition: "evidence that the hazard existed …" drops "long enough
# that ...". Cut at the start or end of a quote, any of these counts; left out in the
# middle, only the strongest (negation and exceptions), because a middle omission often
# just skips a citation or an aside.
_LIMIT_END_RE = re.compile(r"\b(unless|except|only|not|never|no|if|until|provided|enough|without|absent|"
                           r"within|before|after|when|whenever|so long|as long|but|however|subject to)\b", re.I)
_LIMIT_MID_RE = re.compile(r"\b(not|never|no|unless|except|only|without)\b", re.I)


def drops_qualifier(detail: str) -> str | None:
    """The first limiting word an ellipsis drops, or None. `detail` is locate_quote's
    left-out text ("end cut: ... | start cut: ... | middle piece | ...")."""
    for part in (x.strip() for x in detail.split("|")):
        is_end = part.startswith(("end cut:", "start cut:"))
        m = (_LIMIT_END_RE if is_end else _LIMIT_MID_RE).search(part.split(":", 1)[1] if is_end else part)
        if m:
            return m.group(1).lower()
    return None


def _word_diff(brief: list[str], ruling: list[str]) -> str:
    """Describe word differences: "brief 'x' vs ruling 'y'; ...", at most 400 characters.

    Given to the judge as a hint for MISQUOTE (short, so the prompt stays small).
    """
    sm = difflib.SequenceMatcher(None, brief, ruling, autojunk=False)
    out = []
    for op, a0, a1, b0, b1 in sm.get_opcodes():
        if op == "equal":
            continue
        out.append(f"brief '{' '.join(brief[a0:a1])}' vs ruling '{' '.join(ruling[b0:b1])}'")
    return "; ".join(out)[:400]


def keyword_change(brief_quote: str, ruling_text: str) -> str | None:
    """Find a difference that flips the meaning; return a short description or None.

    Checks, in order:
    1. a negation word (config.NEGATION_WORDS: not, no, never, unless ...) appears a
       different number of times in the brief's quote and the ruling passage;
    2. the number of "n't" words (don't, isn't ...) differs;
    3. a word was replaced by its opposite pair from config.KEY_WORD_SWAPS
       (void/voidable, shall/may, affirmed/reversed ...).
    Why: these are the classic planted misquotes. They change the meaning even when the
    rest of the quote is almost the same, so they give a strong MISQUOTE signal.
    """
    # Words only (letters and apostrophes), after the same clean-up as the ruling.
    bw = re.findall(r"[a-z']+", norm_loose(brief_quote))
    rw = re.findall(r"[a-z']+", norm_loose(ruling_text))
    from collections import Counter
    bc, rc = Counter(bw), Counter(rw)
    for w in sorted(config.NEGATION_WORDS):
        if bc[w] != rc[w]:
            return f"negation '{w}' {'added' if bc[w] > rc[w] else 'dropped'}"
    if sum(v for k, v in bc.items() if k.endswith("n't")) != sum(v for k, v in rc.items() if k.endswith("n't")):
        return "negation changed"
    # Pairs as frozensets, so the order (brief word / ruling word) does not matter.
    swaps = {frozenset(p) for p in config.KEY_WORD_SWAPS}
    sm = difflib.SequenceMatcher(None, bw, rw, autojunk=False)
    for op, a0, a1, b0, b1 in sm.get_opcodes():
        if op != "replace":
            continue
        for x in bw[a0:a1]:
            for y in rw[b0:b1]:
                if frozenset((x, y)) in swaps:
                    return f"key word '{x}' in the brief, '{y}' in the ruling"
    return None


# ------------------------------------------------------------------ run all
def run_checks(item: CitationItem, db: CaseDB, as_of: str) -> list[Finding]:
    """Run every code check on one item and return its findings.

    Takes the item (all its uses and the record found), the database and the as_of date.
    - no record -> [NOT_FOUND] only; no text -> [UNAVAILABLE], plus NAME_MISMATCH when the
      name is clearly different (the name needs no text);
    - name: the WORST name over all uses counts (contract: any wrong name is an error);
    - quotes: every use that has a quote is checked, so one altered quote in any use
      is seen and blocks VERIFIED;
    - pages: checked where the quote is found; uses without a quote still have their
      pin checked against the ruling's page range;
    - dissent: a quote after the dissent start is flagged;
    - overruled: only overrulings decided on or before as_of count.
    The pipeline catches any error here and gives the item no findings, so one bad item
    cannot sink the whole brief.
    """
    rec = item.record
    if rec is None:
        return [Finding("NOT_FOUND", "citation matches no record in the case database")]
    if rec.get("text_status") != "available" or not rec.get("text"):
        out = [Finding("UNAVAILABLE", "the ruling's text is not available")]
        # The name needs no ruling text: a clearly different name is noted (decide() turns
        # it into WRONG_NAME, see config.UNAVAILABLE_WRONG_NAME_MAX).
        names = [u.brief_case_name for u in item.uses if u.brief_case_name]
        db_name = (rec.get("case_name") or "").strip()
        if names and db_name:
            worst, (sc, _) = min(((n, name_compare(n, db_name)) for n in names), key=lambda p: p[1][0])
            if sc <= config.NAME_MISMATCH_MAX:
                out.append(Finding("NAME_MISMATCH", f"brief: '{worst}' / database: '{db_name}'", score=sc))
        return out
    text = rec["text"]
    out: list[Finding] = []
    use = primary_use(item, db)

    # name (worst use counts)
    names = [u.brief_case_name for u in item.uses if u.brief_case_name]
    db_name = (rec.get("case_name") or "").strip()
    if names and not db_name:
        # The record has no case name (2 real records): check the brief's parties against
        # the caption at the top of the ruling text instead. Both parties found -> match;
        # neither party has a single word there -> mismatch; else the judge decides.
        # Why: compared with an empty name every brief name looked wrong (false WRONG_NAME).
        cap = _name_tokens(text[:config.CAPTION_CHARS])
        worst, found = None, None
        for n in names:
            parts = [_name_tokens(p) for p in _split_parties(n) if _name_tokens(p)]
            hits = [len(p & cap) / len(p) for p in parts]
            if hits and (found is None or min(hits) < min(found)):
                worst, found = n, hits
        if found:
            code = ("NAME_MATCH" if min(found) >= config.NAME_MATCH_MIN
                    else "NAME_MISMATCH" if max(found) == 0 else "NAME_UNSURE")
            out.append(Finding(code, f"brief: '{worst}' / caption of the ruling (no name in the database)",
                               score=round(min(found), 2)))
    elif names:
        # (score, reversed) per use; the worst use counts.
        worst, (sc, was_reversed) = min(((n, name_compare(n, db_name)) for n in names),
                                        key=lambda p: p[1][0])
        # >= NAME_MATCH_MIN (0.80): match. <= NAME_MISMATCH_MAX (0.40): mismatch.
        # In between: unsure, so the AI judge looks (a false WRONG_NAME costs -0.5).
        code = ("NAME_MATCH" if sc >= config.NAME_MATCH_MIN
                else "NAME_MISMATCH" if sc <= config.NAME_MISMATCH_MAX else "NAME_UNSURE")
        # Say so when the name only matched with the two parties swapped (rule M3).
        note = " (parties reversed)" if was_reversed else ""
        out.append(Finding(code, f"brief: '{worst}' / database: '{db_name}'{note}", score=sc))

    # quote(s)
    quoted = [u for u in item.uses if u.quote]
    # Span of the quote used for the page check (the first found, replaced by an exact one).
    qspan = None
    for u in quoted:
        # Pins only help pick the occurrence when they use the page-marker reporter.
        pins = u.pins if db.is_primary_reporter(rec, u.reporter) and db.pages_known(rec) else None
        res = locate_quote(db, rec, u.quote, pins)
        if not res:
            continue  # quote too short to check
        code, span, score, detail = res
        out.append(Finding(code, detail, span=span, score=score))
        if span:
            seg = text[span[0]:span[1]]
            kc = keyword_change(u.quote, seg)
            # An exact quote cannot have a changed key word, so only non-exact ones count.
            if kc and code != "QUOTE_EXACT":
                out.append(Finding("QUOTE_KEYWORD_CHANGE", kc, span=span))
            if code == "QUOTE_EXACT" and detail:
                out.append(Finding("QUOTE_ELLIPSIS", f"left out: {detail}", span=span))
                dropped = drops_qualifier(detail)
                if dropped:
                    out.append(Finding("ELLIPSIS_DROPS_LIMIT", f"the ellipsis drops '{dropped}'", span=span))
            if qspan is None or code == "QUOTE_EXACT":
                qspan = span
                _page_findings(out, db, rec, u, span)
            kind = db.opinion_kind(rec, span[0])
            if kind == "dissent":
                out.append(Finding("IN_DISSENT", "the quoted words are in a dissent, not the court's opinion", span=span))
            # In a concurrence: one judge's view. Fine when the brief says so
            # ("(Smith, J., concurring)"); otherwise it is quoted as the holding.
            elif kind == "concurrence" and not re.search(r"concurr", u.context, re.I):
                out.append(Finding("IN_CONCURRENCE", "the quoted words are in a concurring opinion (one "
                                   "judge's view), not the court's opinion, and the brief does not say so", span=span))
    # every use counts: a repeat citation without a quote still has its pin checked
    seen_pins = set()
    for u in item.uses:
        # Skip uses already checked with a quote, uses with no pin, and repeated pins.
        if u.quote or not u.pins or tuple(u.pins) in seen_pins:
            continue
        seen_pins.add(tuple(u.pins))
        _pin_range(out, db, rec, u)

    # overruled as of the date
    # (one lookup in the sorted overruled index built at load time)
    for c in db.overruled_as_of(rec["case_id"], as_of):
        sentence = db.by_id[c["by_case_id"]]["text"][c["sentence_start"]:c["sentence_end"]]
        # A partial overruling counts as a full one when the brief relies on the overruled
        # holding (word overlap); otherwise the judge decides which part the brief uses.
        partial = c.get("partial") and holding_overlap(sentence, rec, item) < config.PARTIAL_OVERLAP_MIN
        # other grounds first, then partial ("to the extent"); then strong -> candidate;
        # weak -> a hint for the judge only. Only OVERRULE_CANDIDATE is flagged by code.
        code = ("OVERRULED_OTHER_GROUNDS" if c["other_grounds"]
                else "OVERRULED_IN_PART" if partial
                else "OVERRULE_HINT" if c["weak"] else "OVERRULE_CANDIDATE")
        # Detail = date + the overruling sentence (max 400 chars) for the judge.
        # The span and record_id point at the OVERRULING ruling, for the evidence.
        out.append(Finding(code, f"decided {c['by_date']}: "
                           + db.by_id[c["by_case_id"]]["text"][c["sentence_start"]:c["sentence_end"]][:400],
                           span=(c["sentence_start"], c["sentence_end"]), record_id=c["by_case_id"]))
    return out


# Words that say nothing about WHICH holding was overruled.
_HOLDING_STOP = set("that with this from have been were which their there would could should about into "
                    "upon only when where while what such than then them they also hold held holds "
                    "overrule overruled overrules extent insofar court case cases rule".split())


def _content_words(s: str) -> set[str]:
    """Words of 4+ letters, cut to 5 letters (so injury/injuries and initial/initialed match)."""
    return {w[:5] for w in re.findall(r"[a-z]+", s.lower()) if len(w) >= 4 and w not in _HOLDING_STOP}


def holding_overlap(sentence: str, rec: dict, item: CitationItem) -> float:
    """Share (0..1) of the overruling sentence's content words that the brief uses near the citation.

    The case's own name is left out (every brief prints it). The best use counts.
    Why: "To the extent X held that A, it is overruled" leaves X good law for other points.
    A brief that talks about A relies on the overruled holding (OVERRULED); one that
    relies on another point does not, and the judge decides.
    """
    name = _content_words(rec.get("case_name") or "")
    held = _content_words(sentence) - name
    said = [_content_words((u.quote or "") + " " + u.context) - name for u in item.uses]
    # Nothing to tell the parts apart (no holding words, or a bare citation that states no
    # point): treat it as a full overruling, as before.
    if not held or not any(said):
        return 1.0
    return max(len(held & s) / len(held) for s in said)


def _page_findings(out: list[Finding], db: CaseDB, rec: dict, use: CitationUse, span) -> None:
    """Add one page finding for a quote found at `span` (original-text offsets).

    Adds nothing if the use has no pin. Otherwise adds:
    - PAGE_UNCHECKED if the pin is in a parallel reporter (other page numbers);
    - PAGE_OK if a pin is inside the ruling and on a page the quote covers
      (p0 to p1: a quote can cross a page break, so both pages count);
    - PIN_OUT_OF_RANGE if no pin is inside the ruling's pages;
    - PAGE_MISMATCH otherwise (the quote is on another page -> WRONG_PAGE).
    """
    if not use.pins:
        return
    if not db.is_primary_reporter(rec, use.reporter):
        out.append(Finding("PAGE_UNCHECKED", "pin cite is in a parallel reporter"))
        return
    if not db.pages_known(rec):
        # Long ruling with no page marks: which page the quote is on is unknown. Only a pin
        # far outside the ruling (page_range is a generous guess) is still out of range.
        lo, hi = db.page_range(rec)
        if not any(lo <= p <= hi for p in use.pins):
            out.append(Finding("PIN_OUT_OF_RANGE", f"pin {use.pins} outside pages {lo}-{hi} (estimated)"))
        else:
            out.append(Finding("PAGE_UNCHECKED", "the ruling text has no page marks"))
        return
    # Page of the quote's first and last character.
    p0, p1 = db.page_of(rec, span[0]), db.page_of(rec, max(span[0], span[1] - 1))
    lo, hi = db.page_range(rec)
    if any(lo <= p <= hi for p in use.pins) and any(p0 <= p <= p1 for p in use.pins):
        out.append(Finding("PAGE_OK", f"quote on page {p0}{'-' + str(p1) if p1 != p0 else ''}, pin {use.pins}"))
    elif not any(lo <= p <= hi for p in use.pins):
        out.append(Finding("PIN_OUT_OF_RANGE", f"pin {use.pins} outside pages {lo}-{hi}; quote on page {p0}"))
    else:
        out.append(Finding("PAGE_MISMATCH", f"quote found on page {p0}{'-' + str(p1) if p1 != p0 else ''}, brief cites {use.pins}"))


def _pin_range(out: list[Finding], db: CaseDB, rec: dict, use: CitationUse) -> None:
    """For a use without a quote: add PIN_OUT_OF_RANGE if no pin is inside the ruling.

    Only for pins in the page-marker reporter. A pin inside the range adds nothing:
    with no quote, code cannot tell if the page is right (the judge may look).
    """
    if use.pins and db.is_primary_reporter(rec, use.reporter):
        lo, hi = db.page_range(rec)
        if not any(lo <= p <= hi for p in use.pins):
            out.append(Finding("PIN_OUT_OF_RANGE", f"pin {use.pins} outside pages {lo}-{hi}"))


def codes(findings: list[Finding]) -> set[str]:
    """Return the set of finding codes, for quick "is this code present" tests."""
    return {f.code for f in findings}


def unavailable_wrong_name(findings: list[Finding]) -> bool:
    """True for a record with no text whose name shares (almost) no word with the brief's.

    The contract defines WRONG_NAME as "the reporter citation exists, but the brief gives a
    different case name": that needs only the record, not its text. Exam briefs 33 and 34
    print "Charles v. Orange County" for 720 F.2d 679 (Sands v. Davis) and "Waterhouse v.
    District of Columbia" for 986 F.2d 1418 (Fidelcor Business v. Davlin), both with no
    text; both briefs failed with CANNOT_VERIFY. Only a clear mismatch (score <=
    config.UNAVAILABLE_WRONG_NAME_MAX) counts; every name that matches stays CANNOT_VERIFY.
    """
    return any(f.code == "NAME_MISMATCH" and (f.score or 0) <= config.UNAVAILABLE_WRONG_NAME_MAX
               for f in findings) and "UNAVAILABLE" in codes(findings)


def proven_misquote(findings: list[Finding]) -> bool:
    """True when code proves the quote's own words were changed: a key word flipped
    (a dropped "not", "unless" made "even if") in a passage that surely is the one quoted
    (QUOTE_ALTERED score >= 0.8).

    Why: that is a MISQUOTE by definition, whatever the brief's own sentence says. The
    model often reads the brief's sentence, finds it right and answers VERIFIED or
    CANNOT_VERIFY; then the proven flag was lost (practice 401/540, 416/140: the brief's
    sentence says "not a legitimate interest", the parenthetical quote drops the "not").
    On the practice, golden and synthetic sets this fires on 12 items, all MISQUOTE.
    """
    return ("QUOTE_KEYWORD_CHANGE" in codes(findings)
            and any(f.code == "QUOTE_ALTERED" and (f.score or 0) >= 0.8 for f in findings))


def code_verdict(findings: list[Finding]) -> tuple[str, str | None, float]:
    """Decide (verdict, error_type, confidence) from code findings alone.

    Used when there is no model judgement: the judge was not needed, failed, or ran
    out of time. Rules follow the scoring maths (wrong VERIFIED -1, wrong FLAGGED -0.5,
    CANNOT_VERIFY 0):
    - NOT_FOUND -> FLAGGED FABRICATED_CASE; UNAVAILABLE -> CANNOT_VERIFY;
    - any error found -> FLAGGED with the highest error in config.ERROR_PRIORITY;
    - VERIFIED only with positive proof: exact quote, right page, matching name, and
      no ellipsis (whose meaning code cannot judge). Never just "no error found";
    - anything else -> CANNOT_VERIFY (safe: never penalised).
    OVERRULED_OTHER_GROUNDS, OVERRULED_IN_PART and NAME_UNSURE are not errors here; they
    need the judge.
    """
    c = codes(findings)
    if "NOT_FOUND" in c:
        return "FLAGGED", "FABRICATED_CASE", 0.9
    if "UNAVAILABLE" in c:
        return ("FLAGGED", "WRONG_NAME", 0.8) if unavailable_wrong_name(findings) else ("CANNOT_VERIFY", None, 0.9)
    errors = []
    if "NAME_MISMATCH" in c:
        errors.append("WRONG_NAME")
    if "OVERRULE_CANDIDATE" in c:
        errors.append("OVERRULED")
    misquote_conf = 0.0
    if "QUOTE_KEYWORD_CHANGE" in c:
        errors.append("MISQUOTE")
        misquote_conf = 0.85  # a flipped key word is a strong sign
    elif any(f.code == "QUOTE_ALTERED" and (f.score or 0) >= 0.8 for f in findings):
        # an altered quote in ANY use of the case counts, even if another use quotes it right
        # quoted words differ from the ruling (outside brackets/ellipses) = MISQUOTE by definition
        # Score >= 0.8: the passage is surely the one quoted, so the change is real.
        # Lower scores may be a different passage, so they are left to the judge.
        errors.append("MISQUOTE")
        misquote_conf = 0.7  # above FLAG_MIN_CONF (0.60), below the keyword case
    if "PAGE_MISMATCH" in c or "PIN_OUT_OF_RANGE" in c:
        errors.append("WRONG_PAGE")
    if "IN_DISSENT" in c:
        errors.append("MISREPRESENTED_HOLDING")
    if errors:
        # Several errors: report the first one in config.ERROR_PRIORITY.
        best = min(errors, key=config.ERROR_PRIORITY.index)
        return "FLAGGED", best, misquote_conf if best == "MISQUOTE" else 0.8
    # VERIFIED needs positive proof of name, quote and page (never just "no error found")
    # 0.75 is just above VERIFY_MIN_CONF (0.70): code proof is good, but code cannot
    # check the stated holding, so it is not given higher confidence.
    if ("QUOTE_EXACT" in c and "PAGE_OK" in c and "NAME_MATCH" in c and "QUOTE_ELLIPSIS" not in c
            and not c & {"QUOTE_ALTERED", "QUOTE_NOT_FOUND", "NAME_UNSURE"}):
        return "VERIFIED", None, 0.75
    return "CANNOT_VERIFY", None, 0.5
