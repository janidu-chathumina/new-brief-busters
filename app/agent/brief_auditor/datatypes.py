"""Shared data types: the module contract every team member builds to.

What it does: defines the small data classes that one pipeline step hands to the next
(BriefDoc from extract, CitationUse / CitationItem from the citation finder and lookup,
Finding from the code checks, Judgement from the AI judge).

Why it exists: four people build different steps at the same time. If everyone builds to
these shapes, the pieces fit together without surprises. It is called `datatypes`, not
`types`, so it never hides Python's own `types` module.

Do not change a field without telling the integrator.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Segment:
    """A run of brief text kept from one page (offsets into BriefDoc.text).

    One segment = a stretch of text with the same page and the same flags. It lets later
    steps ask "which page is this citation on?" and "was this text inserted (underlined)
    or read by OCR?".
    """
    page: int                      # 1-based page number the text came from
    start: int                     # first char offset in BriefDoc.text
    end: int                       # offset just after the last char (Python slice style)
    struck: bool = False           # struck text is dropped, so extract.py leaves this False
    underlined: bool = False       # underlined = inserted text; the contract says it counts
    hidden: str | None = None  # reason when hidden (only used for removed text)
    ocr: bool = False              # True when the text came from OCR of a scan or image


@dataclass
class BriefDoc:
    """The brief as clean text, made by extract.py (pipeline step 2).

    Holds only the text a human reader would see. Struck, hidden and covered text is
    left out of `text` (the contract says it is not part of the brief) but kept in
    `removed`, so the security check can still spot planted tokens inside it.
    """
    text: str                      # visible brief text, whitespace-normalised
    page_starts: list[int]         # char offset of each page in text (page 1 = index 0)
    segments: list[Segment]
    removed: list[str]             # "reason: text" for struck / hidden text (debug only)
    # Note: assemble.planted() also scans `removed` for planted phrases and tokens.
    ocr_pages: list[int]           # 1-based page numbers that were OCR'd
    warnings: list[str] = field(default_factory=list)  # e.g. "OCR failed on page 3" (logs)
    # (start, end) offsets in text of each indented block quote (no quote marks), rule E18.
    block_quotes: list[tuple[int, int]] = field(default_factory=list)
    # Words in each page's text layer (PDF only), logged so a scan that was not OCR'd
    # shows up as a page with almost no words.
    page_words: list[int] = field(default_factory=list)


@dataclass
class CitationUse:
    """One place in the brief where a case is cited (one printed citation).

    The same case can be cited several times. Each use is kept and checked on its own,
    because any bad use (wrong quote, page or name) must stop a VERIFIED verdict.
    """
    key: str                       # "412 Dun. Rep. 3d 218" as printed (whitespace normalised)
    volume: int                    # 412 in the example above
    reporter: str                  # reporter as printed
    first_page: int                # 218 in the example above
    pins: list[int]                # pin pages, e.g. [220] for "412 Dun. Rep. 3d 218, 220"
    start: int                     # offsets in BriefDoc.text
    end: int
    brief_case_name: str | None    # case name the brief prints before it, None if not found
    quote: str | None              # quoted words the brief ties to this citation, if any
    context: str                   # nearby brief text: what the brief says the case held
    # The pin names a footnote ("142 n.3"). Footnote text is often printed apart from its
    # page (at the end of the opinion), so the quote's place says nothing about the pin.
    pin_note: bool = False
    proposition: str | None = None  # explicit proposition linked to this use


@dataclass
class CitationItem:
    """One output item: one cited case, with all its uses grouped together.

    The contract wants one item per case: repeats and parallel citations of the same
    ruling add no items, so their uses are grouped here.
    """
    key: str                       # key of the first appearance
    uses: list[CitationUse]
    record: dict | None            # case-database record, None when not found


@dataclass
class Finding:
    """One fact found by a code check (pipeline step 5), e.g. "quote found word for word".

    Spans point into the ORIGINAL ruling text, so evidence can later be cut out of it
    by code and is word for word by construction.
    """
    code: str                      # e.g. QUOTE_EXACT, PAGE_MISMATCH (see checks.py)
    detail: str                    # short human text: what was found and where
    span: tuple[int, int] | None = None   # offsets in the ruling text (original)
    score: float | None = None     # similarity 0..1 for fuzzy checks (name, quote)
    record_id: str | None = None   # ruling the span belongs to (default: the cited one)
    use_index: int | None = None   # one-based citation use, when the finding applies to one use
    omitted_spans: list[tuple[int, int]] = field(default_factory=list)


@dataclass
class Judgement:
    """The AI judge's answer for one citation (pipeline step 6).

    The model only decides the verdict and error type. It never writes the evidence:
    `support_quote` is only a pointer that code looks up in the ruling text.
    """
    verdict: str                   # VERIFIED | FLAGGED | CANNOT_VERIFY
    error_type: str | None         # one of config.ERROR_TYPES when FLAGGED, else None
    support_quote: str | None      # short phrase the model copied from the ruling
    confidence: float              # 0..1; compared with VERIFY_MIN_CONF / FLAG_MIN_CONF
    reason: str                    # model's short explanation; never put in the output
    overruling_candidate: int | None = None  # numbered later-ruling excerpt selected by the judge
