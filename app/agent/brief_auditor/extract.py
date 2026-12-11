"""Brief text extraction (pipeline step 2: extract).

What it does: turns the brief file into one clean text (a BriefDoc) that holds only what
a human reader would see, with page numbers kept for every char.

PDF text layer (PyMuPDF), char by char:
  - struck-through text is deleted from the brief -> removed
  - underlined text was inserted -> kept (marked)
  - invisible text (white, tiny, render mode 3, transparent, off-page, covered) -> removed
  - scanned pages / big images -> OCR (Textract, fallback vision model)
DOCX: deleted and struck runs skipped, inserted runs kept.
Page furniture (rule E17): page numbers and running headers/footers in the top or bottom
margin band are dropped (kept in `removed`), so a citation split by a page break joins up.
Block quotes (rule E18): a long quote printed as an indented block with no quote marks is
marked in BriefDoc.block_quotes, so citations.py can use it as the citation's quote.

Why it exists: the contract says struck text is deleted (ignore its citations), underlined
text counts, and text that is not visible on the page is not part of the brief. A citation
we report from hidden text costs half a point, and hidden text is where planted
instructions hide. Some briefs are scans, so OCR is needed or we would miss citations.
Line breaks are joined ("cita-" + "tion") so a citation split across lines is still found
(hidden trap 9).
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
import unicodedata
from bisect import bisect_left, bisect_right
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from . import config
from .datatypes import BriefDoc, Segment
from .textnorm import strip_invisible

log = logging.getLogger(__name__)


# ------------------------------------------------------------------ public
def extract_brief(data: bytes, fmt: str) -> BriefDoc:
    """Read a brief file and return its visible text.

    Takes: the file bytes and its format from fetch.detect_format ("pdf" or "docx").
    Returns: a BriefDoc.
    Anything that is not "docx" is read as a PDF, because every brief at this event is a
    PDF. Errors are not caught here: pipeline.py turns them into an abstain answer.
    """
    if fmt == "docx":
        return _extract_docx(data)
    return _extract_pdf(data)


# ------------------------------------------------------------------ builder
class _Builder:
    """Collects kept chars with page/flags, then normalises whitespace.

    Both readers (PDF and DOCX) push chars in here one by one, with the page they came
    from and two flags (underlined, read by OCR). build() then makes the final BriefDoc.
    Keeping the page per char is what lets later steps know which page a citation is on.
    """

    def __init__(self):
        """Start empty: no kept chars and no removed text yet."""
        self.chars: list[tuple[str, int, bool, bool]] = []  # (char, page, underlined, ocr)
        # Removed text. In the PDF reader each page's builder holds (reason, char) pairs
        # here, and they are grouped into "reason: text" strings when the pages are merged.
        self.removed: list[str] = []
        # Block quote marks (rule E18): ("s" or "e", index into self.chars). "s" = the block
        # starts at that char, "e" = it ends before it. build() turns them into offsets.
        self.bq_events: list[tuple[str, int]] = []

    def add(self, s: str, page: int, underlined: bool = False, ocr: bool = False):
        """Keep every char of `s`, all with the same page and flags.

        Invisible chars (zero-width space, soft hyphen, BOM ...) are dropped here, BEFORE
        a char is stored. Every reader (PDF text layer, OCR, DOCX) comes through this
        method, and page_starts / segments are built later from the stored chars, so all
        offsets already match the clean text. One regex pass per call.
        """
        for c in strip_invisible(s):
            self.chars.append((c, page, underlined, ocr))

    def last_char(self) -> str:
        """The last kept char that is not whitespace, or "" if there is none."""
        for c, *_ in reversed(self.chars):
            if not c.isspace():
                return c
        return ""

    def join_line(self, page: int, next_first: str):
        """End of a text line: de-hyphenate 'cita-\\ntion', else a space.

        Takes: the page number and the first non-space char of the next line ("" if none).
        If the line ends with a letter and "-", and the next line starts with a small
        letter, the "-" is dropped and the two parts are joined ("cita-" + "tion" ->
        "citation"). Otherwise one space is added, so "412 Dun." and "Rep. 3d 218" on two
        lines become "412 Dun. Rep. 3d 218" and the citation finder still sees it.
        A capital or digit after "-" keeps the hyphen and adds no space ("Coca-" + "Cola"
        -> "Coca-Cola", and a pin range "219-" + "220" -> "219-220").
        """
        # Drop trailing spaces/tabs first, so the "-" check sees the real last char.
        while self.chars and self.chars[-1][0] in " \t":
            self.chars.pop()
        if (len(self.chars) >= 2 and self.chars[-1][0] == "-" and self.chars[-2][0].isalpha()
                and next_first[:1].islower()):
            self.chars.pop()
            return
        # A hyphenated name or range broken at the line end: keep the "-", join with no space.
        if (len(self.chars) >= 2 and self.chars[-1][0] == "-" and self.chars[-2][0].isalnum()
                and next_first[:1] and (next_first[:1].isupper() or next_first[:1].isdigit())):
            return
        self.add(" ", page)

    def build(self, n_pages: int, ocr_pages: list[int], warnings: list[str]) -> BriefDoc:
        """Make the final BriefDoc from the kept chars.

        Takes: the number of pages, the pages that were OCR'd, and warnings to pass on.
        Returns: a BriefDoc with whitespace made clean, page starts and segments.

        Whitespace rule: every run of whitespace becomes ONE char: "\\n" if the run had a
        line break, else " ". Whitespace at the very start and end is dropped. This makes
        the text stable for regexes, while line breaks still mark paragraph ends.
        """
        text_parts: list[str] = []
        pages: list[int] = []                # page of each output char
        flags: list[tuple[bool, bool]] = []  # (underlined, ocr) of each output char
        i, n = 0, len(self.chars)
        # out_at[k] = offset in the final text of kept (non-space) char k, -1 for whitespace.
        # Used to turn block quote marks (indexes into self.chars) into text offsets.
        out_at = [-1] * n
        while i < n:
            c, page, und, ocr = self.chars[i]
            if c.isspace():
                # Find the end of this whitespace run, and note if it holds a line break.
                j, nl = i, False
                while j < n and self.chars[j][0].isspace():
                    nl = nl or self.chars[j][0] == "\n"
                    j += 1
                # Skip leading (nothing kept yet) and trailing (j == n) whitespace.
                if text_parts and j < n:
                    text_parts.append("\n" if nl else " ")
                    # The space takes the page and OCR flag of the next real char, and is
                    # never marked underlined.
                    pages.append(self.chars[j][1])
                    flags.append((False, self.chars[j][3]))
                i = j
                continue
            out_at[i] = len(text_parts)
            text_parts.append(c)
            pages.append(page)
            flags.append((und, ocr))
            i += 1
        text = "".join(text_parts)
        block_quotes = self._block_offsets(out_at)
        page_starts, segments = [], []
        # For each page, the first char offset that is on that page or later. A page with
        # no text gets the same start as the next page.
        seen = 0
        for p in range(1, n_pages + 1):
            while seen < len(pages) and pages[seen] < p:
                seen += 1
            page_starts.append(seen)
        # Cut the text into segments: a new segment starts where the page or flags change.
        start = 0
        for k in range(1, len(text) + 1):
            if k == len(text) or pages[k] != pages[start] or flags[k] != flags[start]:
                if k > start:
                    segments.append(Segment(page=pages[start], start=start, end=k,
                                            underlined=flags[start][0], ocr=flags[start][1]))
                start = k
        return BriefDoc(text=text, page_starts=page_starts, segments=segments,
                        removed=self.removed, ocr_pages=ocr_pages, warnings=warnings,
                        block_quotes=block_quotes)

    def _block_offsets(self, out_at: list[int]) -> list[tuple[int, int]]:
        """Turn the block quote marks into (start, end) offsets in the final text.

        Takes: out_at from build() (text offset of each kept char, -1 for whitespace).
        Returns: one (start, end) per block quote, in order; start is its first kept char,
        end is just after its last kept char. An empty block (no kept chars) is skipped.
        """
        out, start = [], None
        for kind, idx in self.bq_events:
            if kind == "s":
                start = idx
            elif start is not None:
                kept = [out_at[k] for k in range(start, min(idx, len(out_at))) if out_at[k] >= 0]
                if kept:
                    out.append((kept[0], kept[-1] + 1))
                start = None
        return out


# ------------------------------------------------------------------ PDF
def _rgb(color: int) -> tuple[int, int, int]:
    """Split a PyMuPDF text colour (one int, 0xRRGGBB) into (red, green, blue), 0..255."""
    return (color >> 16) & 255, (color >> 8) & 255, color & 255


def _is_white(color: int) -> bool:
    """True when every colour channel is at least config.WHITE_LEVEL (white or near white).

    White text on a white page is a common way to hide planted instructions.
    """
    return all(ch >= config.WHITE_LEVEL for ch in _rgb(color))


def _is_dark_fill(fill) -> bool:
    """True when a drawn fill colour is dark (average of its RGB, each 0..1, below 0.5).

    Why: white text on a dark box (e.g. a black header bar) IS visible, so it must not
    be removed as "white" hidden text.
    """
    return fill is not None and sum(fill) / 3 < 0.5


def _overlap(a, b) -> float:
    """Area shared by two boxes (x0, y0, x1, y1). 0.0 when they do not touch."""
    x0, y0 = max(a[0], b[0]), max(a[1], b[1])
    x1, y1 = min(a[2], b[2]), min(a[3], b[3])
    return max(0.0, x1 - x0) * max(0.0, y1 - y0)


def _page_lines_and_fills(page):
    """Horizontal line segments (x0, x1, y) and filled rects (rect, seqno, fill).

    Takes: one PyMuPDF page. Returns: (hlines, fills).
    - hlines: every flat line on the page that could be a strike-through or underline.
      They come from drawn lines, from very thin rectangles (some PDF writers draw lines
      as thin filled boxes), and from StrikeOut / Underline annotations.
    - fills: filled boxes that could sit behind text (dark background) or on top of
      text (a box covering it). `seqno` is the drawing order on the page: a higher seqno
      was drawn later, so it is on top.
    Why: PDF text has no "struck" or "underlined" flag. The only way to know is to find
    lines drawn across the chars, and boxes drawn over them.
    """
    hlines, fills = [], []
    for d in page.get_drawings():
        seq = d.get("seqno", 0)
        fill = d.get("fill")
        # How solid the fill is: 0 = fully see-through, 1 = solid. No value means solid.
        # (Checked with "is None", not "or 1": opacity 0 must stay 0, because 0 is falsy.)
        opacity = d.get("fill_opacity")
        opacity = 1 if opacity is None else opacity
        for it in d.get("items", []):
            if it[0] == "l":
                p1, p2 = it[1], it[2]
                # Flat (less than 1 pt up/down) and longer than 2 pt: a strike/underline.
                if abs(p1.y - p2.y) < 1.0 and abs(p1.x - p2.x) > 2:
                    hlines.append((min(p1.x, p2.x), max(p1.x, p2.x), (p1.y + p2.y) / 2))
            elif it[0] == "re":
                r = it[1]
                # At most 2.5 pt tall and wider than 2 pt: a line drawn as a thin box.
                if r.height <= 2.5 and r.width > 2:
                    hlines.append((r.x0, r.x1, (r.y0 + r.y1) / 2))
                # A bigger filled box that is mostly solid (opacity over 0.5) can hide text.
                # A see-through box (opacity 0.5 or less) is ignored: the text stays visible.
                elif fill is not None and opacity > 0.5:
                    fills.append(((r.x0, r.y0, r.x1, r.y1), seq, fill))
    for annot in page.annots() or []:
        t = annot.type[1]
        r = annot.rect
        if t == "StrikeOut":
            # Strike annotation: a line through the middle of its box.
            hlines.append((r.x0, r.x1, (r.y0 + r.y1) / 2))
        elif t == "Underline":
            # Underline annotation: a line just above the bottom of its box.
            hlines.append((r.x0, r.x1, r.y1 - 0.5))
    return hlines, fills


def _line_mark(bbox, hlines) -> str | None:
    """'strike' / 'underline' / None for one char box.

    Takes: the char box (x0, y0, x1, y1) and the page's flat lines.
    Looks for a line that crosses the char's middle (left to right, 0.5 pt slack), then
    checks how far down the char box the line is (0 = top, 1 = bottom):
    - 0.30 to 0.72: through the body of the char -> "strike"
    - 0.72 to 1.25: at the bottom or a little below it -> "underline"
    These bands are guesses from common fonts: strike lines sit near the middle of small
    letters, underlines sit at or just under the baseline. The first matching line wins.
    """
    x0, y0, x1, y1 = bbox
    h = max(y1 - y0, 0.1)  # avoid dividing by zero for a flat box
    cx = (x0 + x1) / 2
    for lx0, lx1, ly in hlines:
        if lx0 - 0.5 <= cx <= lx1 + 0.5:
            rel = (ly - y0) / h
            if 0.30 <= rel < 0.72:
                return "strike"
            if 0.72 <= rel <= 1.25:
                return "underline"
    return None


def _trace_info(page):
    """Low-level drawing facts for each text piece: (bbox, seqno, render type, opacity).

    Takes: one PyMuPDF page. Returns: a list of tuples, empty if not available.
    Why: get_text() does not say if text uses render mode 3 (invisible ink) or opacity 0,
    or in which order it was drawn. The text trace does. Render type 3 = invisible text.
    """
    out = []
    try:
        for t in page.get_texttrace():
            out.append((t["bbox"], t.get("seqno", 0), t.get("type", 0), t.get("opacity", 1.0)))
    except Exception as e:  # older PyMuPDF
        # No trace: we lose the "invisible" and "covered" checks for this page, but the
        # other hidden-text checks still run. Better than failing the whole brief.
        log.debug("texttrace unavailable: %s", e)
    return out


def _span_trace(span_bbox, traces):
    """The trace entry that overlaps a text span the most, or None if none overlaps.

    Why: get_text() spans and text-trace entries are two views of the same text, with no
    shared id. The biggest shared area is the best way to pair them.
    """
    best, area = None, 0.0
    for t in traces:
        a = _overlap(span_bbox, t[0])
        if a > area:
            best, area = t, a
    return best


# A line that is only a page number: "3", "- 3 -", "Page 3", "Page 3 of 12", "3/12", "iv".
_PAGE_NUMBER_RE = re.compile(
    r"^\s*(?:page\s+)?[-–—]?\s*(?:\d{1,4}|[ivxlcdm]{1,7})\s*[-–—]?\s*(?:(?:of|/)\s*\d{1,4})?\s*$",
    re.IGNORECASE)
# The first line of a list item ("1. ", "(a) ", "a. ", a bullet or a dash) is not a block quote.
_LIST_MARKER_RE = re.compile(r"^\s*(?:\d{1,3}\.|\(\w{1,4}\)|[a-zA-Z]\.|[•▪◦·*\-–—])\s")


def _line_info(raws, page_heights):
    """One entry per text line of the PDF, in reading order, for E17 and E18.

    Takes: the rawdict of every page and every page's height.
    Returns: a list of dicts: key (page, block index, line index), page, text, x (left edge
    of the first non-space char) and band (True when the line's middle is in the top or
    bottom config.PAGE_MARGIN_BAND of the page).
    """
    out = []
    for pno, (raw, h) in enumerate(zip(raws, page_heights), start=1):
        for bi, block in enumerate(raw.get("blocks", [])):
            if block.get("type") != 0:
                continue
            for li, line in enumerate(block.get("lines", [])):
                chars = [ch for sp in line.get("spans", []) for ch in sp.get("chars", [])]
                text = "".join(ch["c"] for ch in chars)
                first = next((ch for ch in chars if not ch["c"].isspace()), None)
                if first is None:
                    continue
                y0, y1 = line["bbox"][1], line["bbox"][3]
                mid = (y0 + y1) / 2
                band = mid < config.PAGE_MARGIN_BAND * h or mid > (1 - config.PAGE_MARGIN_BAND) * h
                out.append({"key": (pno, bi, li), "page": pno, "text": text.strip(),
                            "x": first["bbox"][0], "band": band})
    return out


def _furniture(lines, n_pages: int) -> set:
    """Keys of the lines that are page numbers or running headers/footers (rule E17).

    A line in the margin band is furniture when its whole text is a page number, or when
    the same text (digits replaced by "#") is in the band on at least half of the pages,
    and on 2 pages or more. Footnotes are kept: they are not bare numbers and not repeated.
    Why: a footer number between two halves of a citation becomes its first page.
    """
    shape = lambda t: re.sub(r"\d+", "#", re.sub(r"\s+", " ", t)).lower()
    pages_of: dict[str, set] = {}
    for ln in lines:
        if ln["band"]:
            pages_of.setdefault(shape(ln["text"]), set()).add(ln["page"])
    need = max(2, (n_pages + 1) // 2)
    return {ln["key"] for ln in lines if ln["band"] and (
        _PAGE_NUMBER_RE.match(ln["text"]) or len(pages_of[shape(ln["text"])]) >= need)}


def _block_quote_lines(lines, drop: set) -> tuple[set, set]:
    """Find indented block quotes (rule E18). Returns (start keys, end keys) of each block.

    Body margin = the most common left edge (rounded to 1 pt) of the lines with
    config.BODY_LINE_MIN_WORDS+ words, over the whole document (one page may be mostly a
    block quote, so it is not counted per page). A block quote = BLOCKQUOTE_MIN_LINES+
    consecutive lines (across blocks and page breaks; furniture lines skipped), each at
    least BLOCKQUOTE_INDENT_MIN right of the margin, with left edges within
    BLOCKQUOTE_X_TOLERANCE of the first line, BLOCKQUOTE_MIN_WORDS+ words in all, and no
    list marker on its first line.
    Why: briefs print quotes of about 50+ words as an indented block with no quote marks;
    without this the quote is not checked at all.
    """
    kept = [ln for ln in lines if ln["key"] not in drop]
    long_x = [round(ln["x"]) for ln in kept if len(ln["text"].split()) >= config.BODY_LINE_MIN_WORDS]
    if not long_x:
        return set(), set()
    margin = Counter(long_x).most_common(1)[0][0]
    starts, ends, run = set(), set(), []

    def close():
        words = sum(len(ln["text"].split()) for ln in run)
        if (len(run) >= config.BLOCKQUOTE_MIN_LINES and words >= config.BLOCKQUOTE_MIN_WORDS
                and not _LIST_MARKER_RE.match(run[0]["text"])):
            starts.add(run[0]["key"])
            ends.add(run[-1]["key"])

    for ln in kept:
        indented = ln["x"] - margin >= config.BLOCKQUOTE_INDENT_MIN
        if indented and run and abs(ln["x"] - run[0]["x"]) <= config.BLOCKQUOTE_X_TOLERANCE:
            run.append(ln)
            continue
        close()
        run = [ln] if indented else []
    close()
    return starts, ends


def _extract_pdf(data: bytes) -> BriefDoc:
    """Read a PDF brief: visible text-layer text, plus OCR for scans and big images.

    Takes: the PDF bytes. Returns: a BriefDoc.

    Steps for each page:
    1. Find flat lines (strike / underline) and filled boxes.
    2. For every text span, decide if it is hidden: tiny font, transparent, off the page,
       invisible ink (render mode 3 / opacity 0), or white with no dark box behind it.
    3. For every char: hidden if a box drawn later covers its centre; removed if struck;
       kept (marked underlined) otherwise. Removed chars are saved with their reason.
    4. OCR the whole scan or individual raster insets and merge the recovered text
       at each region's position among the page's text blocks.
    """
    import pymupdf  # imported here so DOCX briefs and tests do not need PyMuPDF loaded

    doc = pymupdf.open(stream=data, filetype="pdf")
    b = _Builder()
    warnings: list[str] = []
    # Each OCR job has a page, insertion offset, raster, and minimum word count.
    ocr_jobs: list[tuple[int, int, bytes, int]] = []
    page_words: list[int] = []
    page_texts: dict[int, _Builder] = {}
    # "rawdict" gives every char with its own box (needed for strike/underline/cover
    # checks). The flags keep spaces as printed and keep ligatures like "fi" as one
    # char, so the text matches what was printed. Read for all pages first: page
    # furniture (E17) and block quotes (E18) need the whole document.
    raws = [page.get_text("rawdict", flags=pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_PRESERVE_LIGATURES)
            for page in doc]
    all_lines = _line_info(raws, [page.rect.height for page in doc])
    furniture = _furniture(all_lines, len(doc))
    bq_starts, bq_ends = _block_quote_lines(all_lines, furniture)

    for pno, page in enumerate(doc, start=1):
        pb = _Builder()
        rect = page.rect
        hlines, fills = _page_lines_and_fills(page)
        traces = _trace_info(page)
        raw = raws[pno - 1]
        visible_chars = 0
        block_positions = []
        for bi, block in enumerate(raw.get("blocks", [])):
            # type 0 = a text block (type 1 is an image block).
            if block.get("type") != 0:
                continue
            lines = block.get("lines", [])
            block_offset = len(pb.chars)
            block_visible = visible_chars
            for li, line in enumerate(lines):
                lkey = (pno, bi, li)
                if lkey in furniture:
                    # E17: a page number or running header/footer is not brief text. Keep
                    # it in removed (planted-token scan); (None, "") ends the run, so each
                    # line is its own "page furniture: ..." entry.
                    for sp in line.get("spans", []):
                        for ch in sp.get("chars", []):
                            pb.removed.append(("page furniture", ch["c"]))
                    pb.removed.append((None, ""))
                    continue
                if lkey in bq_starts:
                    # E18: a block quote starts on its own line.
                    pb.add("\n", pno)
                    pb.bq_events.append(("s", len(pb.chars)))
                for span in line.get("spans", []):
                    sb = span["bbox"]
                    # Why this span is hidden, or None if it looks visible.
                    reason = None
                    if span.get("size", 10) < config.HIDDEN_MIN_FONT:
                        reason = "tiny"
                    elif span.get("alpha", 255) == 0:
                        reason = "transparent"
                    elif _overlap(sb, (rect.x0, rect.y0, rect.x1, rect.y1)) <= 0:
                        reason = "off-page"
                    tr = _span_trace(sb, traces)
                    # Drawing order of this span; -1 = unknown (no trace), which turns off
                    # the "covered" check below.
                    seq = tr[1] if tr else -1
                    # Render mode 3 (no ink) or opacity 0: printed but never seen.
                    if not reason and tr and (tr[2] == 3 or tr[3] == 0):
                        reason = "invisible"
                    if not reason and _is_white(span.get("color", 0)):
                        # White text is only visible on a dark box drawn BEFORE it
                        # (lower seqno = underneath).
                        behind = any(_overlap(sb, f[0]) > 0 and f[1] < seq and _is_dark_fill(f[2]) for f in fills)
                        if not behind:
                            reason = "white"
                    for ch in span.get("chars", []):
                        c, cb = ch["c"], ch["bbox"]
                        if not strip_invisible(c):
                            continue  # zero-width / soft hyphen etc.: not on the page, not removed text
                        r = reason
                        if not r and seq >= 0:
                            # Covered: a filled box drawn AFTER the text (higher seqno = on
                            # top) holds the char's centre point, so a reader cannot see it.
                            cx, cy = (cb[0] + cb[2]) / 2, (cb[1] + cb[3]) / 2
                            for fr, fseq, ffill in fills:
                                if fseq > seq and fr[0] <= cx <= fr[2] and fr[1] <= cy <= fr[3]:
                                    r = "covered"
                                    break
                        # Look for strike/underline on every visible char, spaces included.
                        mark = None if r else _line_mark(cb, hlines)
                        # Hidden or struck: leave it out of the text, but remember it (the
                        # security check also looks for planted tokens in removed text).
                        if r or (mark == "strike" and not c.isspace()):
                            pb.removed.append((r or "struck", c))
                            continue
                        if mark == "strike":
                            # A space under a strike line: keep it in the text (so the words
                            # around the struck part never glue together) AND add it to the
                            # removed text, so struck words stay apart there too. Without
                            # this, "said ZEBRA-7731 now" became "saidZEBRA-7731now" and the
                            # planted-token check (word boundaries) could not see the token.
                            pb.removed.append(("struck", c))
                        # Spaces are never marked underlined (build() ignores it anyway).
                        pb.add(c, pno, underlined=(mark == "underline" and not c.isspace()))
                        if not c.isspace():
                            visible_chars += 1
                # First non-space char of the next line, so join_line can tell if a "-" at
                # the end of this line splits a word.
                nxt = ""
                if li + 1 < len(lines):
                    for sp in lines[li + 1].get("spans", []):
                        for ch in sp.get("chars", []):
                            if not ch["c"].isspace() and strip_invisible(ch["c"]):
                                nxt = ch["c"]
                                break
                        if nxt:
                            break
                pb.join_line(pno, nxt)
                if lkey in bq_ends:
                    # E18: the block quote ends; the text after it starts on a new line.
                    pb.bq_events.append(("e", len(pb.chars)))
                    pb.add("\n", pno)
            # A block (paragraph) ends with a line break.
            pb.add("\n", pno)
            if visible_chars > block_visible:
                block_positions.append((block["bbox"][1], block_offset))

        words = len(re.findall(r"[A-Za-z]{2,}", "".join(c for c, *_ in pb.chars)))
        page_words.append(words)
        if visible_chars < config.OCR_MIN_CHARS:
            ocr_jobs.append((pno, len(pb.chars), _render(page, None), 0))
        else:
            insets = {}
            area = rect.get_area()
            for img in page.get_image_info():
                if not img.get("bbox"):
                    continue
                clip = pymupdf.Rect(img["bbox"]) & rect
                share = clip.get_area() / area
                if (share > config.OCR_IMAGE_AREA
                        or (share > config.OCR_STRIP_AREA and clip.width >= rect.width * config.OCR_STRIP_WIDTH)
                        or (clip.width >= config.OCR_INSET_MIN_WIDTH and clip.height >= config.OCR_INSET_MIN_HEIGHT)):
                    insets[tuple(clip)] = clip
            selected = sorted(insets.values(), key=lambda clip: -clip.get_area())[:config.OCR_MAX_IMAGES_PER_PAGE]
            if words < config.OCR_MIN_WORDS and (not selected or selected[0].get_area() > area / 2):
                # A scan can carry a thin text layer. Keep whole-page OCR only if it adds words.
                # A page with no image and almost no vector drawing has nothing OCR could add
                # (it would read back the same text layer): skip it. Exam brief 11's last page
                # (28 words) was sent to OCR in every run, 1-8 s, and its text always dropped.
                if page.get_image_info() or len(page.get_drawings()) >= config.OCR_SHORT_PAGE_MAX_DRAWINGS:
                    ocr_jobs.append((pno, len(pb.chars), _render(page, None), words + config.OCR_EXTRA_WORDS))
            else:
                for clip in sorted(selected, key=lambda clip: (clip.y0, clip.x0)):
                    offset = min((pos for y, pos in block_positions if y >= clip.y0), default=len(pb.chars))
                    ocr_jobs.append((pno, offset, _render(page, clip), 0))
        page_texts[pno] = pb

    # A fingerprint of the PDF; only the mock OCR uses it, to find the test answers.
    sha = hashlib.sha256(data).hexdigest()
    ocr_text: dict[int, list[tuple[int, str]]] = {}
    _textract_errors.clear()
    if ocr_jobs and config.OCR_MODE != "off":
        with ThreadPoolExecutor(max_workers=config.OCR_MAX_WORKERS) as ex:
            futures = [(page, offset, need, ex.submit(_ocr, image, page, sha))
                       for page, offset, image, need in ocr_jobs]
            for page, offset, need, future in futures:
                try:
                    text = _join_ocr_lines(future.result() or "").strip()
                    if text and (not need or len(re.findall(r"[A-Za-z]{2,}", text)) >= need):
                        ocr_text.setdefault(page, []).append((offset, text))
                except Exception as e:
                    warnings.append(f"OCR failed on page {page}: {type(e).__name__}: {str(e)[:120]}")
    elif ocr_jobs:
        pages = sorted({page for page, *_ in ocr_jobs})
        warnings.append(f"OCR off; pages {pages} may contain image text")
    if _textract_errors:
        warnings.append(f"Textract failed ({', '.join(sorted(_textract_errors))}); vision model used")

    ocr_pages = []
    for pno, pb in page_texts.items():
        before, positions, added = 0, [], [0]
        page_start = len(b.chars)
        visible = " ".join("".join(c for c, *_ in pb.chars).split())
        seen = set()
        for offset, text in sorted(ocr_text.get(pno, []), key=lambda entry: entry[0]):
            normalized = " ".join(text.split())
            if normalized in seen or normalized in visible:
                continue
            seen.add(normalized)
            b.chars.extend(pb.chars[before:offset])
            b.add(f"\n{text}\n", pno, ocr=True)
            positions.append(offset)
            added.append(len(b.chars) - page_start - offset)
            before = offset
        b.chars.extend(pb.chars[before:])
        for kind, offset in pb.bq_events:
            # An inset at the start boundary precedes the block quote.
            bisect = bisect_right if kind == "s" else bisect_left
            b.bq_events.append((kind, page_start + offset + added[bisect(positions, offset)]))
        b.removed.extend(_group_removed(pb.removed))
        if positions:
            ocr_pages.append(pno)
    out = b.build(len(doc), ocr_pages, warnings)
    out.page_words = page_words
    return out


def _join_ocr_lines(t: str) -> str:
    """OCR returns one line per printed line: de-hyphenate and join, keep blank-line breaks.

    Takes: OCR text with one printed line per text line. Returns: the text with lines
    joined into paragraphs.
    Why: a citation split over two printed lines must become one line again so the
    citation finder can see it (hidden trap 9).
    """
    # OCR adds accents a scan does not have ("Dún. Rep. 3d"): drop them so citations match.
    t = unicodedata.normalize("NFC", "".join(
        c for c in unicodedata.normalize("NFD", t) if unicodedata.category(c) != "Mn"))
    # "cita-\ntion" -> "citation": a "-" at a line end between two small letters.
    t = re.sub(r"(?<=[a-z])-\n(?=[a-z])", "", t)
    # Two or more line breaks = a real paragraph break. Swap it for a placeholder char
    # (U+2029, "paragraph separator") so the next step does not join it away.
    t = re.sub(r"\n{2,}", " ", t)
    # Single line breaks -> spaces; then the placeholders back to one line break.
    return t.replace("\n", " ").replace(" ", "\n")


def _group_removed(items: list[tuple[str, str]]) -> list[str]:
    """Join removed chars into readable "reason: text" strings.

    Takes: (reason, char) pairs in page order, e.g. ("white", "I"), ("white", "g"), ...
    Returns: one string per run of chars with the same reason, e.g. "white: Ignore all".
    Runs that are only whitespace are dropped.
    """
    out, cur, buf = [], None, []
    # The extra (None, "") at the end forces the last run to be written out.
    for reason, c in items + [(None, "")]:
        if reason != cur:
            s = "".join(buf).strip()
            if cur and s:
                out.append(f"{cur}: {s}")
            cur, buf = reason, []
        buf.append(c)
    return out


def _render(page, clip) -> bytes:
    """Draw a page (or only the `clip` box of it) as an image for OCR.

    Takes: a PyMuPDF page and a box (x0, y0, x1, y1) or None for the whole page.
    Returns: PNG bytes at config.OCR_DPI, or JPEG bytes when the PNG is over
    OCR_MAX_IMAGE_BYTES (at a lower DPI if needed).
    Why: a noisy full-page scan at 200 DPI can be a PNG of several MB. The vision model
    refuses an image over 3.75 MB (ValidationException): exam briefs 14 and 22 came back
    with no items because of this. JPEG is a fraction of the size and both Textract and
    the vision model read it.
    """
    import pymupdf
    kw = {"clip": pymupdf.Rect(clip)} if clip else {}
    if config.OCR_GRAYSCALE:
        kw["colorspace"] = pymupdf.csGRAY
    png = page.get_pixmap(dpi=config.OCR_DPI, **kw).tobytes("png")
    if len(png) <= config.OCR_MAX_IMAGE_BYTES:
        return png
    img = png
    for dpi in (config.OCR_DPI, 150, 120, 100):
        img = page.get_pixmap(dpi=dpi, **kw).tobytes("jpg", jpg_quality=80)
        if len(img) <= config.OCR_MAX_IMAGE_BYTES:
            break
    return img


def image_format(data: bytes) -> str:
    """"png" or "jpeg", from the image's first bytes (the vision call must name it)."""
    return "jpeg" if data[:2] == b"\xff\xd8" else "png"


# Textract errors seen in this process since the last extract (shown in the warnings, so
# the exam logs tell a missing permission from a bad image).
_textract_errors: set[str] = set()


# ------------------------------------------------------------------ OCR
def _ocr(png: bytes, page_no: int, doc_sha: str) -> str:
    """Read the text in one page image, using the mode in config.OCR_MODE.

    Takes: the PNG, the page number and the PDF fingerprint (both only for mock mode).
    Returns: the text found.
    Order: "mock" -> test answers from a file; "textract" -> Amazon Textract, and if it
    fails (e.g. the runtime role has no Textract permission, hidden trap 7) the vision
    model; any other mode -> the vision model.
    """
    mode = config.OCR_MODE
    if mode == "mock":
        return _ocr_mock(page_no, doc_sha)
    if mode == "textract":
        try:
            return _ocr_textract(png)
        except Exception as e:
            # Do not give up on the page: fall through to the vision model below.
            log.warning("Textract failed (%s); falling back to vision model", type(e).__name__)
            code = getattr(e, "response", {}).get("Error", {}).get("Code") if hasattr(e, "response") else None
            _textract_errors.add(code or type(e).__name__)
    return _ocr_vision(png)


_textract_lock = threading.Lock()
_textract = None


def _textract_client():
    """One Textract client per process, made once (boto3 clients are thread-safe to use).

    Why: a client made in each OCR thread cost about 1.1 s per page on a cold start, and
    boto3's default session is not safe to create clients from in several threads at once.
    """
    global _textract
    with _textract_lock:
        if _textract is None:
            import boto3
            _textract = boto3.client("textract", region_name=config.AWS_REGION)
        return _textract


def _ocr_textract(png: bytes) -> str:
    """OCR one image with Amazon Textract (detect_document_text, a quick one-shot call).

    Returns: the LINE blocks, one per line, in Textract's reading order, without the
    words that are struck through (see _textract_text).
    Why Textract first: it is made for printed documents, is fast and cheap, and
    `textract:*` is allowed in the event's policy.
    """
    resp = _textract_client().detect_document_text(Document={"Bytes": png})
    try:
        strikes = strike_lines(png)
    except Exception as e:  # a strike check problem must not lose the page text
        log.warning("strike-line check failed: %s", type(e).__name__)
        strikes = []
    return _textract_text(resp.get("Blocks", []), strikes)


_textract_lock = threading.Lock()
_textract_clients: dict[str, object] = {}


def _textract_client():
    """One Textract client per region for the process (boto3 clients are thread-safe).

    Why: a new client per page loads the service model again and opens a new connection;
    OCR_MAX_WORKERS pages run at once. The lock keeps two threads from creating it together
    (boto3's default session is not thread-safe).
    """
    with _textract_lock:
        client = _textract_clients.get(config.AWS_REGION)
        if client is None:
            import boto3
            client = _textract_clients[config.AWS_REGION] = boto3.Session().client(
                "textract", region_name=config.AWS_REGION)
        return client


def _textract_text(blocks: list[dict], strikes: list[tuple[float, float, float]]) -> str:
    """Join Textract LINE blocks into text, leaving out struck-through words.

    Takes: the Textract blocks and the strike lines of the image (strike_lines).
    A word is struck when a strike line runs through its middle band (30-75% of the word's
    height, so an underline below the letters does not count) over at least half its width.
    Why: struck text has been deleted from the brief and its citations must be ignored (the
    contract; each extra item costs 0.5). In a text PDF the reader drops it; in a scan
    OCR reads struck words like any others (exam brief 22: a whole struck citation).
    """
    words = {b["Id"]: b for b in blocks if b.get("BlockType") == "WORD"}

    def struck(w: dict) -> bool:
        bb = w.get("Geometry", {}).get("BoundingBox") or {}
        left, top, wd, ht = (bb.get(k, 0.0) for k in ("Left", "Top", "Width", "Height"))
        if wd <= 0 or ht <= 0:
            return False
        for y, x0, x1 in strikes:
            if top + 0.30 * ht <= y <= top + 0.75 * ht and min(x1, left + wd) - max(x0, left) >= 0.5 * wd:
                return True
        return False

    out = []
    for b in blocks:
        if b.get("BlockType") != "LINE":
            continue
        ids = [i for r in b.get("Relationships", []) if r.get("Type") == "CHILD" for i in r.get("Ids", [])]
        if not strikes or not ids or not all(i in words for i in ids):
            out.append(b.get("Text", ""))
            continue
        kept = [words[i].get("Text", "") for i in ids if not struck(words[i])]
        if kept:
            out.append(" ".join(kept))
    return "\n".join(out)


def strike_lines(img: bytes) -> list[tuple[float, float, float]]:
    """Find long thin horizontal dark lines in a page image: (y, x0, x1), 0..1 of the image.

    How: the grey image becomes one byte per pixel, "#" for dark and "." for light, and a
    regular expression finds runs of dark pixels at least OCR_STRIKE_MIN_LEN of the width
    long in each row (C speed: about 0.2 s for a 1700 x 2200 page, no numpy needed).
    Rows next to each other with overlapping runs are one line (a line is 2-6 px thick).
    Letters alone never make such a long dark run; a strike line through words, an
    underline or a table rule does. _textract_text tells them apart by the word boxes.
    """
    import pymupdf
    pix = pymupdf.Pixmap(img)
    if pix.alpha:
        pix = pymupdf.Pixmap(pix, 0)  # drop the alpha channel
    if pix.n != 1:
        pix = pymupdf.Pixmap(pymupdf.csGRAY, pix)
    w, h, stride = pix.width, pix.height, pix.stride
    if not w or not h:
        return []
    marks = pix.samples.translate(_DARK_TABLE)
    pat = re.compile(rb"#{%d,}" % max(8, int(w * config.OCR_STRIKE_MIN_LEN)))
    groups: list[list[int]] = []  # [first row, last row, x0, x1]
    for y in range(h):
        row = marks[y * stride: y * stride + w]
        for m in pat.finditer(row):
            for g in groups:
                if y - g[1] <= 2 and m.start() < g[3] and m.end() > g[2]:
                    g[1], g[2], g[3] = y, min(g[2], m.start()), max(g[3], m.end())
                    break
            else:
                groups.append([y, y, m.start(), m.end()])
    # A group taller than 1.5% of the page is a dark box or picture, not a line.
    return [((g[0] + g[1]) / 2 / h, g[2] / w, g[3] / w) for g in groups if g[1] - g[0] <= 0.015 * h]


# Grey value -> b"#" (dark, under 128) or b"." (light), for bytes.translate in strike_lines.
_DARK_TABLE = bytes(35 if v < 128 else 46 for v in range(256))


def _ocr_vision(png: bytes) -> str:
    """OCR one image with the vision model (judge.vision_transcribe).

    Imported here, not at the top, so the model code is only loaded when it is needed.

    Retries ONCE with a smaller image if the first call fails. Why: Bedrock/Claude vision
    inputs have practical limits (see config.OCR_VISION_MAX_SIDE), and an unusually large
    page render can exceed one of them and fail, e.g. with a ValidationException (hidden
    trap: 2 of 24 exam docs did this; the exact limit hit is not confirmed). Since we do not
    know for certain which limit a given failing render hits, the retry just shrinks the
    already-rendered image and tries again: a robust answer whether the cause is pixel size,
    byte size, or something else about that one render, not only one guessed cause.
    """
    from .judge import vision_transcribe
    try:
        return vision_transcribe(png)
    except Exception:
        smaller = _shrink_for_vision_retry(png)
        if smaller is None:
            raise  # already small: a retry would just repeat the same failed request
        return vision_transcribe(smaller)


def _shrink_for_vision_retry(png: bytes) -> bytes | None:
    """Resample a PNG for one vision-OCR retry, or return None if shrinking would not help.

    Takes: the PNG that failed a vision-model OCR call. Returns: smaller JPEG bytes (its
    longest side is the smaller of half the original's, or config.OCR_VISION_MAX_SIDE), or
    None when the image is already at or below config.OCR_VISION_MIN_SIDE on its longest
    side, where another attempt at a lower size would not leave readable text.

    Works on the already-rendered bytes alone (pymupdf decodes and re-encodes the PNG): no
    new page render is needed, so this never touches the open PDF document/page objects,
    which keeps it safe to call from an OCR worker thread. Halving always shrinks the
    payload even when the pixel dimensions were already under OCR_VISION_MAX_SIDE, so this
    also helps a byte-size limit, not only a pixel-dimension one.
    """
    try:
        import pymupdf
        pix = pymupdf.Pixmap(png)
        if pix.alpha:
            pix = pymupdf.Pixmap(pix, 0)  # JPEG has no alpha channel
        longest = max(pix.width, pix.height)
        target = min(longest // 2, config.OCR_VISION_MAX_SIDE)
        if target < config.OCR_VISION_MIN_SIDE or target >= longest:
            return None
        scale = target / longest
        w, h = max(1, round(pix.width * scale)), max(1, round(pix.height * scale))
        # JPEG, not PNG: a noisy scan is several times smaller as JPEG (see _render), and a
        # PNG re-encode of the shrunk image could still be over the vision model's size limit.
        return pymupdf.Pixmap(pix, w, h).tobytes("jpg", jpg_quality=80)
    except Exception as e:
        # Shrinking must never be the reason a page fails differently than before: give up
        # the retry quietly and let the original vision-call error stand.
        log.debug("could not shrink page image for a vision OCR retry: %s", type(e).__name__)
        return None


def _ocr_mock(page_no: int, doc_sha: str) -> str:
    """Offline tests: OCR_MOCK_FILE = {sha256 of pdf: {page: text}} written by tools/eval/synth.py.

    Takes: the page number and the PDF's sha256. Returns: the stored text for that page,
    or "" when there is no file or no entry (the page then just has no OCR text).
    Why: lets tests and the local eval cover scanned pages with no AWS calls.
    """
    path = os.environ.get("OCR_MOCK_FILE", "")
    if not path or not os.path.isfile(path):
        return ""
    with open(path, encoding="utf-8") as f:
        table = json.load(f)
    return table.get(doc_sha, {}).get(str(page_no), "")


# ------------------------------------------------------------------ DOCX
# XML namespace of Word's main document part. ElementTree writes tag names as
# "{namespace}tag", so _W + "p" is a paragraph, _W + "r" a run of text, and so on.
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _extract_docx(data: bytes) -> BriefDoc:
    """Read a DOCX brief (a fallback: every brief at this event is a PDF).

    Takes: the DOCX bytes. Returns: a BriefDoc (all text on page 1, no OCR).

    For each run (a piece of text with the same formatting):
    - inside a tracked deletion (<w:del>) -> removed ("deleted")
    - struck (<w:strike> / <w:dstrike> turned on) -> removed ("struck")
    - hidden (<w:vanish>) -> removed ("hidden")
    - inside a tracked insertion (<w:ins>) -> kept, marked underlined (it was inserted)
    - anything else -> kept
    Why: the same rules as the PDF reader, from the contract: deleted or struck text is
    not part of the brief, inserted text counts, invisible text does not count.
    DOCX has no fixed pages, so everything is put on page 1.
    """
    import io
    import zipfile
    from xml.etree import ElementTree as ET

    b = _Builder()
    # A DOCX file is a ZIP; the body text lives in word/document.xml.
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        root = ET.fromstring(z.read("word/document.xml"))
    # ElementTree has no "parent" link, so build a child -> parent map once.
    parent = {c: p for p in root.iter() for c in p}

    def inside(el, tag):
        """True when `el` or any element around it has the Word tag `tag` (e.g. "del")."""
        while el is not None:
            if el.tag == _W + tag:
                return True
            el = parent.get(el)
        return False

    def is_block_quote(p) -> bool:
        """E18 for DOCX: a left indent of DOCX_BLOCKQUOTE_INDENT+ twips, or a quote style."""
        ppr = p.find(_W + "pPr")
        if ppr is None:
            return False
        style = ppr.find(_W + "pStyle")
        if style is not None and style.get(_W + "val", "").replace(" ", "") in config.DOCX_BLOCKQUOTE_STYLES:
            return True
        ind = ppr.find(_W + "ind")
        if ind is None:
            return False
        left = ind.get(_W + "left") or ind.get(_W + "start") or "0"
        try:
            return int(left) >= config.DOCX_BLOCKQUOTE_INDENT
        except ValueError:
            return False

    for p in root.iter(_W + "p"):
        p_start = len(b.chars)
        for r in p.iter(_W + "r"):
            if inside(r, "del"):
                # Deleted runs keep their words in <w:delText>, not <w:t>.
                b.removed.append("deleted: " + "".join(t.text or "" for t in r.iter(_W + "delText")))
                continue
            rpr = r.find(_W + "rPr")  # run properties (formatting)
            # Struck if <w:strike> or <w:dstrike> (double strike) is present and not turned
            # off with w:val="0" / "false". No w:val at all means on.
            struck = rpr is not None and any(
                (e := rpr.find(_W + tag)) is not None and e.get(_W + "val", "true") not in ("0", "false")
                for tag in ("strike", "dstrike"))
            vanish = rpr is not None and rpr.find(_W + "vanish") is not None  # hidden text
            # Run text: <w:t> pieces as they are, each <w:tab> as one space.
            txt = "".join((t.text or "") if t.tag == _W + "t" else " " for t in r if t.tag in (_W + "t", _W + "tab"))
            if struck or vanish:
                b.removed.append(("struck: " if struck else "hidden: ") + txt)
                continue
            b.add(txt, 1, underlined=inside(r, "ins"))
        if is_block_quote(p):
            words = "".join(c for c, *_ in b.chars[p_start:]).split()
            if len(words) >= config.BLOCKQUOTE_MIN_WORDS:
                b.bq_events += [("s", p_start), ("e", len(b.chars))]
        # Each paragraph ends with a line break.
        b.add("\n", 1)
    return b.build(1, [], [])
