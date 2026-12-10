"""Data types shared across the Brief Auditor pipeline (PLAN.md section 4).

Field names, types, order and defaults are fixed by the team design. Do not
change them without telling the team.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Segment:
    page: int  # 1-based page this segment is on
    start: int  # offset in BriefDoc.text
    end: int  # offset in BriefDoc.text
    struck: bool = False
    underlined: bool = False
    hidden: str | None = None
    ocr: bool = False


@dataclass
class BriefDoc:
    text: str  # visible text only
    page_starts: list[int]  # offset of each page in text
    segments: list[Segment]
    removed: list[str]  # "reason: text" for struck/hidden text, "page furniture: text" for dropped running headers/footers
    ocr_pages: list[int]
    warnings: list[str] = field(default_factory=list)
    block_quotes: list[tuple[int, int]] = field(default_factory=list)  # (start, end) of each indented block quote


@dataclass
class CitationUse:
    key: str  # as printed, e.g. "412 Dun. Rep. 3d 218"
    volume: int
    reporter: str
    first_page: int
    pins: list[int]
    start: int
    end: int
    brief_case_name: str | None
    quote: str | None  # quoted words the brief ties to it
    context: str  # nearby brief text: what the brief says the case held


@dataclass
class CitationItem:
    key: str  # first appearance
    uses: list[CitationUse]
    record: dict | None  # database record, None = not found


@dataclass
class Finding:
    code: str
    detail: str
    span: tuple[int, int] | None = None  # offsets in the ORIGINAL ruling text
    score: float | None = None
    record_id: str | None = None  # ruling the span belongs to; default the cited one


@dataclass
class Judgement:
    verdict: str
    error_type: str | None
    support_quote: str | None  # short phrase copied from the ruling; code looks it up
    confidence: float
    reason: str  # never put in the output
