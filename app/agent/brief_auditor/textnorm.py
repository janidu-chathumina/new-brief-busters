"""Text helpers shared by checks, assemble and the eval scorer.

What it does: two kinds of help, used by several pipeline steps (lookup, code checks,
assemble) and by tools/eval/scorer.py:
- Normalising text ("clean up" so two texts can be compared): same whitespace, lower
  case, one form of quotes and dashes, and optionally page markers like "*219" removed.
- Cutting a ruling's text into sentences, so evidence is always a full sentence.

Why it exists: the scorer forgives only whitespace, letter case and quote/dash forms when
it checks evidence. If we compare texts the same way, what we think matches is what the
scorer thinks matches. norm_with_map also remembers where each clean char came from, so
a match found in clean text can be cut out of the ORIGINAL ruling text (evidence must be
word for word from the ruling, hidden trap 11).
"""
from __future__ import annotations

import bisect
import re

from . import config

# Curly quotes, guillemets, primes, the many dash forms and odd spaces (non-breaking,
# thin, narrow) -> plain ASCII. These are exactly the differences the scorer forgives.
_CHAR_MAP = str.maketrans({
    "“": '"', "”": '"', "„": '"', "«": '"', "»": '"',
    "‘": "'", "’": "'", "‚": "'", "′": "'", "´": "'",
    "‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-", "―": "-",
    "−": "-", " ": " ", " ": " ", " ": " ",
})
_WS = re.compile(r"\s+")  # any run of whitespace (spaces, tabs, line breaks)

# Characters that print nothing but sit inside the text layer of a PDF whose font has a
# glyph for them: zero-width space / non-joiner / joiner, left-to-right and right-to-left
# marks (U+200B-U+200F), word joiner (U+2060), soft hyphen (U+00AD), bidirectional
# embeddings and isolates (U+202A-U+202E, U+2066-U+2069), the byte-order mark (U+FEFF) and
# the replacement character (U+FFFD, what some fonts give for a character they lack).
# Crafted or copy-pasted text can hide a citation from a reader with them: "Du<U+200D>n."
# is not "Dun." to a regex.
_INVISIBLE = re.compile("[​-‏⁠­‪-‮⁦-⁩﻿�]")


def strip_invisible(text: str) -> str:
    """Remove characters that are invisible on the page (see _INVISIBLE) from text.

    Takes any text, returns it without those characters. Everything else is untouched:
    normal spaces, non-breaking spaces and line breaks stay (other code handles them).
    Why: a human sees "290 Dun. Rep. 3d 15"; the text layer may hold a zero-width space
    in the middle, so the regex would miss the citation. Text extraction runs this on every
    page before offsets are built, so what the code reads is what a person sees.
    """
    return _INVISIBLE.sub("", text)


def norm_gate(s: str) -> str:
    """What the scorer forgives: whitespace, letter case, quote and dash forms.

    Takes: any text. Returns: the text with curly quotes/dashes made plain, every
    whitespace run made one space, trimmed, and lower case.

    Why: this copies the scorer's evidence gate. Used to check our evidence before we
    send it, and to test if a key or planted phrase appears in a text.
    """
    return _WS.sub(" ", s.translate(_CHAR_MAP)).strip().lower()


# "[]" marks a character the writer dropped ("the knowing[] concealment" for the statute's
# "knowing,"). A brief that quotes the passage leaves it out, so quote matching drops it too.
_EMPTY_BRACKET = re.compile(r"\[\]")


def norm_loose(s: str) -> str:
    """norm_gate plus page markers and empty "[]" removed (for matching brief quotes to ruling text).

    Takes: any text. Returns: like norm_gate, but every "*219" style marker is replaced
    by a space first.

    Why: a quote in the brief can run across a page break in the ruling ("the duty *220
    of care"). The brief never prints the marker, so we drop it before comparing.
    """
    return norm_gate(_EMPTY_BRACKET.sub("", config.PAGE_MARKER_RE.sub(" ", s)))


def norm_with_map(text: str, drop_markers: bool = True) -> tuple[str, list[int]]:
    """Normalised text plus, for every output char, its offset in the original text.

    Takes: the original ruling text, and whether to drop page markers (default yes).
    Returns: (clean text, idx) where idx[k] is the position in `text` of clean char k.

    Why: we search for brief quotes in the clean text, but evidence must be cut from the
    original text. The map turns a clean match back into original offsets, so the cut
    piece is word for word, page markers and curly quotes included.
    """
    # One flag per original char: 1 = part of a page marker, leave it out.
    skip = bytearray(len(text))
    if drop_markers:
        for m in config.PAGE_MARKER_RE.finditer(text):
            for i in range(m.start(), m.end()):
                skip[i] = 1
        for m in _EMPTY_BRACKET.finditer(text):
            skip[m.start()] = skip[m.start() + 1] = 1
    out: list[str] = []
    idx: list[int] = []
    # Starts True so leading whitespace is dropped (same as .strip() in norm_gate).
    last_space = True
    for i, ch in enumerate(text):
        if skip[i]:
            continue
        ch = ch.translate(_CHAR_MAP)
        if ch.isspace():
            # Keep only the first space of a whitespace run (same as _WS in norm_gate).
            if not last_space:
                out.append(" ")
                idx.append(i)
                last_space = True
            continue
        # .lower() can give more than one char for a few letters (e.g. "İ" -> 2 chars),
        # so every char it gives points back to the same original position.
        for c in ch.lower():
            out.append(c)
            idx.append(i)
        last_space = False
    return "".join(out), idx


# ------------------------------------------------------------------ sentences
# Words that end with "." but do not end a sentence: "v." in "Smith v. Jones", "Inc.",
# reporter parts ("Dun.", "Rep.", "App."), "e.g.", "No.", month names and so on.
# Compared in lower case, without the final dot. Without this list, evidence would be cut
# in the middle of a case name or citation.
_ABBREV = {"v", "vs", "inc", "co", "corp", "no", "nos", "dun", "rep", "app", "j", "jj", "mr", "mrs",
           "ms", "dr", "st", "u.s", "e.g", "i.e", "id", "cf", "ct", "sup", "supp", "ed", "cir", "ltd",
           "llc", "bros", "dep't", "ass'n", "nat'l", "art", "sec", "ch", "cl", "para", "p", "pp",
           "f", "s", "n.e", "so", "cal", "ill", "al", "etc", "jan", "feb", "mar", "apr", "jun",
           "jul", "aug", "sep", "sept", "oct", "nov", "dec", "gen", "stat", "gov't"}


def _is_boundary(text: str, i: int) -> bool:
    """Does a sentence end at position i?

    Takes: the text and one position in it. Returns: True when text[i] ends a sentence.

    Rules: a line break always ends one. ".", "!" or "?" ends one only when it is followed
    (after any closing quotes or brackets) by whitespace or the end of the text, the word
    before a "." is not a known short form or a single letter ("J." in "Smith, J."), and
    the next word does not start with a small letter.
    Why: a cheap, predictable rule set. Legal text is full of dots that are not sentence
    ends ("Smith v. Jones, 412 Dun. Rep. 3d 218"), and a bad cut would break evidence.
    """
    ch = text[i]
    if ch == "\n":
        return True
    if ch not in ".!?":
        return False
    # Step over closing quotes and brackets after the dot: '... of care."' ends there too.
    j = i + 1
    while j < len(text) and text[j] in "\"'”’)":
        j += 1
    # "3.5" or "U.S.C." has no space after the dot: not a sentence end.
    if j < len(text) and not text[j].isspace():
        return False
    if ch == ".":
        # Walk back over the word before the dot (letters, dots, apostrophes), so we get
        # "dep't" or "u.s" or "e.g", then check it against the short-form list.
        k = i - 1
        while k >= 0 and (text[k].isalpha() or text[k] in ".'"):
            k -= 1
        word = text[k + 1:i].lower()
        # Single letters are initials ("J.", "A. Smith"), not sentence ends.
        if word in _ABBREV or (len(word) == 1 and word.isalpha()):
            return False
    while j < len(text) and text[j] in " \t":
        j += 1
    # A small letter next means the sentence goes on (e.g. "etc. and the rest").
    # The end of the text always ends the sentence.
    return j >= len(text) or not text[j].islower()


def sentence_spans(text: str) -> list[tuple[int, int]]:
    """Cut a text into sentences.

    Takes: any text (usually a ruling). Returns: a list of (start, end) offsets, one per
    sentence, trimmed of spaces and of a page marker at the start, empty ones dropped.

    Why: evidence is sent as whole sentences cut from the ruling. A whole sentence is
    easy for graders to read and is always a real substring of the ruling text.
    """
    spans, start = [], 0
    for i in range(len(text)):
        if _is_boundary(text, i):
            # A line break is not part of the sentence; a "." / "!" / "?" is.
            end = i if text[i] == "\n" else i + 1
            # Keep closing quotes/brackets with the sentence they close.
            j = end
            while j < len(text) and text[j] in "\"'”’)":
                j += 1
            spans.append((start, j))
            start = j
    # Text after the last boundary (no final dot) is still a sentence.
    if start < len(text):
        spans.append((start, len(text)))
    return [_trim(text, s, e) for s, e in spans if text[s:e].strip()]


def _trim(text: str, s: int, e: int) -> tuple[int, int]:
    """Shrink one sentence span so it has no spaces at either end and no leading marker.

    Takes: the text and a (start, end) span. Returns: the new (start, end).

    Why: a sentence that starts right after a page break looks like "*219 The court
    held ...". Evidence that starts with "*219" reads badly, so we start after the marker.
    The marker is only dropped if text is left after it (m.end() < e), so a span is
    never made empty.
    """
    while s < e and text[s].isspace():
        s += 1
    while e > s and text[e - 1].isspace():
        e -= 1
    m = config.PAGE_MARKER_RE.match(text, s)
    if m and m.end() < e:
        s = m.end()
        while s < e and text[s].isspace():
            s += 1
    return s, e


class Sentences:
    """Sentence index over one text (cache it per record).

    Cuts the text into sentences once, then answers "which sentence holds this offset?"
    fast. casedb.py keeps one per ruling, because the same ruling is asked many times.
    """

    def __init__(self, text: str):
        """Takes: the ruling text. Builds the sentence spans and a sorted list of starts."""
        self.text = text
        self.spans = sentence_spans(text)
        self.starts = [s for s, _ in self.spans]

    def index_at(self, offset: int) -> int:
        """Index of the sentence that holds `offset` (the last one starting at or before it).

        Uses a binary search (bisect) on the sorted starts, so it is fast on long rulings.
        Returns 0 for an offset before the first sentence.
        """
        return max(0, bisect.bisect_right(self.starts, offset) - 1)

    def at(self, offset: int, min_chars: int = config.EVIDENCE_MIN_CHARS) -> tuple[int, int]:
        """The full sentence containing offset, widened until it has min_chars.

        Takes: an offset in the text, and the minimum length (default 12, the contract's
        evidence minimum). Returns: (start, end) of the sentence, or of that sentence plus
        the next ones when it is too short (e.g. "So ordered.").

        Why: evidence under 12 chars makes the whole item score 0, so a short sentence is
        joined with the sentences after it until it is long enough.
        """
        # No sentences found (empty or odd text): fall back to the whole text.
        if not self.spans:
            return 0, len(self.text)
        i = self.index_at(offset)
        s, e = self.spans[i]
        j = i
        while e - s < min_chars and j + 1 < len(self.spans):
            j += 1
            e = self.spans[j][1]
        return s, e

    def covering(self, start: int, end: int) -> tuple[int, int]:
        """The smallest run of whole sentences that covers the span (start, end).

        Takes: a span in the text, e.g. where a brief quote was found. Returns: (start of
        the first sentence, end of the last sentence).

        Why: a quote can start in the middle of one sentence and end in another. Evidence
        made of whole sentences still contains the quote and reads well. end - 1 is used
        because `end` points just past the last char; max() guards an empty span.
        """
        s, _ = self.at(start)
        _, e = self.at(max(start, end - 1))
        return s, max(e, s)


def words(s: str) -> list[str]:
    """Split text into clean words for word-level comparison.

    Takes: any text. Returns: the words of norm_loose(s) in lower case, made of letters,
    digits and apostrophes (so "don't" and "ass'n" stay one word).
    """
    return re.findall(r"[a-z0-9']+", norm_loose(s))
