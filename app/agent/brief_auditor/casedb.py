"""Case database: load cases.jsonl once and build every lookup the other steps need.

Pipeline step: this file serves step 4 (LOOKUP) and feeds step 5 (CODE CHECKS).

What it builds:
- a citation index: every reporter citation of every ruling points to its case_id, so a
  parallel citation finds the same record (the contract says to index by every citation);
- a page map per ruling, from the inline page markers like `*219`;
- the offset where a dissent starts (a quote after it is not the court's holding);
- an overrule map: which later rulings say they overrule which older rulings.

Why it exists: the contract says model memory cannot help (the cases are fictional), so
every answer must come from this database. Doing this with code is fast, free and gives
the same answer every time (helps Cost 25% and Speed 15%).

get_db() returns one shared copy for the whole process (a "singleton"). It is loaded at
first use and takes about 1-2 s for the 9 MB file, so each request does not reload it.
The Gateway Lambda bundles this same module, so both sides index the file the same way.
"""
from __future__ import annotations

import bisect
import json
import logging
import os
import re
import threading
import urllib.request
from pathlib import Path

from . import config, overruling
from .textnorm import Sentences, norm_gate, norm_with_map

log = logging.getLogger(__name__)

# Bundled copy of the database: app/agent/data/cases.jsonl (never committed: event data).
DATA_DIR = Path(__file__).resolve().parent.parent / "data"
# Splits one database citation string into volume, reporter and first page.
# Example: "412 Dun. Rep. 3d 218" -> ("412", "Dun. Rep. 3d", "218").
# The reporter part is lazy (.+?) so the last number is always taken as the page.
_CITE_RE = re.compile(r"^\s*(\d+)\s+(.+?)\s+(\d+)\s*$")


# ------------------------------------------------------------------ citation keys
def norm_reporter(rep: str) -> str:
    """Return a reporter name in one fixed form, for comparing reporters.

    Dots, spaces and apostrophes (straight or curly) are removed and the result is
    lower case: 'Dun. Rep. 3d', 'Dun.Rep.3d' and 'DUN. REP. 3D' all give 'dunrep3d'.
    Why: briefs print reporters in many ways (and PDF text may lose spaces), but they
    must still find the same database record.
    """
    # Remove every run of dots, whitespace, ' and ’ (e.g. "App'x" -> "appx").
    return re.sub(r"[.\s'’]+", "", rep).lower()


def make_key(volume, reporter: str, page) -> tuple[int, str, int]:
    """Build the index key (volume, normalised reporter, first page) for one citation.

    Takes volume and page as int or str. Numbers become int, so "0412" and "412" match.
    This key is how both the database and the brief's citations are looked up.
    """
    return int(volume), norm_reporter(reporter), int(page)


def parse_cite(cite: str) -> tuple[int, str, int] | None:
    """Split a citation string into (volume, reporter, first page).

    Example: '412 Dun. Rep. 3d 218' -> (412, 'Dun. Rep. 3d', 218).
    Extra spaces inside the reporter are squeezed to one space.
    Returns None when the string does not look like "number reporter number", so a
    strange citation in the database is reported as a problem instead of crashing.
    """
    m = _CITE_RE.match(cite)
    if not m:
        return None
    return int(m.group(1)), re.sub(r"\s+", " ", m.group(2)).strip(), int(m.group(3))


def reporter_pattern(rep: str) -> str:
    """Build a flexible regex for one reporter name.

    Each token may be followed by optional spaces, and any apostrophe matches a straight
    or curly one. So 'Dun. Rep. 3d' also matches 'Dun.Rep.3d' and 'Dun.\\nRep. 3d'.
    Why: in a PDF a citation can break across a line, or lose its spaces
    (hidden trap: line-broken citations), and the citation must still be found.
    """
    # Tokens: a word with an optional trailing dot, or a lone dot.
    # Example: "F. App'x" -> ["F.", "App'x"]; "Dun. Rep. 3d" -> ["Dun.", "Rep.", "3d"].
    tokens = re.findall(r"[^\s.]+\.?|\.", rep)
    # Escape regex characters; let a straight apostrophe also match a curly one.
    # A series token ("3d", "2d", "4th") may be split by a hyphen in PDF/OCR text ("3- d").
    parts = [r"\d+(?:-\s?)?(?:d|th|st|nd|rd)" if re.fullmatch(r"\d+(?:d|th|st|nd|rd)", t, re.I)
             else re.escape(t).replace("'", "['’]") for t in tokens]
    return r"\s*".join(parts)


def build_cite_regex(reporters) -> re.Pattern:
    """Compile the one regex that finds full citations in any text.

    Takes the reporter names seen in the database (plus a fallback list). Returns a
    compiled regex with three groups: volume, reporter, first page.
    Why it works this way:
    - known reporters are tried longest first, so 'Dun. Rep. 3d' wins over 'Dun.';
    - known reporters ignore letter case (OCR and briefs vary);
    - a generic reporter shape (config.GENERIC_REPORTER) is also allowed, so a fabricated
      case in a reporter that is not in the database is still found and FLAGGED.
    """
    # Longest names first: regex alternation takes the first branch that matches.
    known = sorted({r for r in reporters if r}, key=len, reverse=True)
    alt = "|".join(reporter_pattern(r) for r in known)
    # (?i:...) makes only the known reporters case-insensitive; the generic shape still
    # needs capital letters, so normal words are not taken for reporters.
    rep = f"(?i:{alt})|{config.GENERIC_REPORTER}" if alt else config.GENERIC_REPORTER
    # Matches "412 Dun. Rep. 3d 218": volume (1-4 digits), spaces/newlines, reporter,
    # spaces/newlines, first page (1-7 digits: public-domain citations such as
    # "2014 IL App (1st) 110585" have 6).
    # (?<![\w.§]) : the volume must not follow a letter, digit, dot or "§". This skips
    #               "1.5", "A12" and statute sections like "§12".
    # (?![\d\w])  : the page must not run on into more digits or letters.
    return re.compile(rf"(?<![\w.§])(\d{{1,4}})\s+({rep})\s+(\d{{1,7}})(?![\d\w])")


def _caption_pattern(name: str) -> re.Pattern | None:
    """Match a caption's literal words while allowing reporter typography and wraps."""
    words = re.findall(r"[^\W_]+(?:['’][^\W_]+)*|&", name)
    if not words or not re.search(r"\bv(?:s)?\.?\s", name, re.I):
        return None
    parts = [r"(?:&|and)" if w == "&" else "['’]?".join(map(re.escape, re.split("['’]", w)))
             for w in words]
    join = r"(?:[,.:'’]*[ \t\r\n]+|[.\-–—]\s*)"
    return re.compile(r"(?<!\w)(" + join.join(parts) + r"\.?)(?=[\s,;:(]*$)", re.I)


# ------------------------------------------------------------------ the database
class CaseDB:
    """The case database in memory, with its indexes and per-ruling caches.

    Build it once from the list of records in cases.jsonl. It gives:
    - lookup by citation (every citation in a record's `citations` list);
    - page maps, dissent start, sentence splits and normalised text, each cached per
      ruling so the work is done only once per process;
    - the overrule map, built once at load time from the whole database.
    Why: the database is about 9 MB; keeping it in memory makes lookups instant (Speed).
    """

    def __init__(self, records: list[dict], *,
                 cases_path: Path | None = None, scope_path: Path | None = None):
        """Index every record by every one of its citations.

        Takes the parsed JSON records. Never raises on bad data: a citation that cannot
        be parsed, or one claimed by two records, is written to self.problems (shown by
        tools/build_overrule_map.py) and the first owner is kept.
        """
        self.records = records
        self.by_id = {r["case_id"]: r for r in records}
        # (volume, normalised reporter, first page) -> case_id
        self.index: dict[tuple[int, str, int], str] = {}
        # Reporter names as printed in the database, used to build the citation regex.
        self.reporters: set[str] = set()
        self.caption_index: dict[tuple[int, str, int], re.Pattern] = {}
        # Data problems found while loading (for debugging, never fatal).
        self.problems: list[str] = []
        for r in records:
            caption = _caption_pattern(r.get("case_name") or "")
            for c in r.get("citations") or []:
                p = parse_cite(c)
                if not p:
                    self.problems.append(f"{r['case_id']}: cannot parse citation {c!r}")
                    continue
                key = make_key(*p)
                if key in self.index and self.index[key] != r["case_id"]:
                    self.problems.append(f"{c!r} in {self.index[key]} and {r['case_id']}")
                # setdefault: if two records claim one citation, the first one wins.
                self.index.setdefault(key, r["case_id"])
                if caption and self.index[key] == r["case_id"]:
                    self.caption_index.setdefault(key, caption)
                self.reporters.add(p[1])
        # Database reporters plus a fallback list, so common reporters are always found.
        self.cite_regex = build_cite_regex(self.reporters | set(config.REPORTERS_FALLBACK))
        # Lock kept for safe cache use from many threads (not used by the code below now).
        self._lock = threading.Lock()
        # Per-ruling caches, keyed by case_id (filled on first use).
        self._pages: dict[str, list[tuple[int, int]]] = {}
        self._sent: dict[str, Sentences] = {}
        self._norm: dict[str, tuple[str, list[int]]] = {}
        self._opinions: dict[str, list[tuple[int, int, str]]] = {}
        self._marker_cites: dict[str, str] = {}
        self._parallel_pages: dict[tuple[str, str], dict[int, tuple[int, int]]] = {}
        # Built once here, so every request only filters it by its own as_of date.
        # The overruled index: {overruled case_id: [edge, ...]}, every list sorted by date.
        # overrule_map is the same object (kept for older callers).
        index = None
        if cases_path and scope_path:
            try:
                index = overruling.read_index(self, scope_path, cases_path)
            except (OSError, ValueError, KeyError, TypeError) as exc:
                log.warning("overruling index rejected (%s); using the source rulings", type(exc).__name__)
        self.overruled_index = self.overrule_map = build_overrule_map(self) if index is None else index
        # The sorted dates of each list, so "as of" is a binary search (see overruled_as_of).
        self._overrule_dates = {cid: [e["by_date"] for e in edges]
                                for cid, edges in self.overruled_index.items()}
        edges = [e for es in self.overruled_index.values() for e in es]
        # Counts only: no ruling text in the log.
        log.info("overrule index: %d overruled rulings, %d edges (%d weak, %d on other grounds)",
                 len(self.overruled_index), len(edges), sum(e["weak"] for e in edges),
                 sum(e["other_grounds"] for e in edges))

    # ---- lookup
    def lookup(self, volume, reporter: str, page) -> dict | None:
        """Return the record for (volume, reporter, first page), or None if not found.

        None means the citation matches no record. The database is complete for this
        audit, so the checks turn that into FABRICATED_CASE.
        """
        cid = self.index.get(make_key(volume, reporter, page))
        return self.by_id.get(cid) if cid else None

    def lookup_cite(self, cite: str) -> dict | None:
        """Like lookup(), but takes one citation string such as '412 Dun. Rep. 3d 218'.

        Returns None if the string cannot be parsed or matches no record.
        """
        p = parse_cite(cite)
        return self.lookup(*p) if p else None

    def is_primary_reporter(self, rec: dict, reporter: str) -> bool:
        """True if `reporter` is the reporter whose pages the ruling's `*219` marks count.

        Why: the page markers in a ruling's text count pages of one reporter only. A pin
        cite in a parallel reporter uses different page numbers, so it cannot be checked
        against these markers.
        """
        p = parse_cite(self.marker_cite(rec))
        return bool(p) and norm_reporter(p[1]) == norm_reporter(reporter)

    def parallel_page_spans(self, rec: dict, reporter: str) -> dict[int, tuple[int, int]]:
        """Return reviewed page offsets for a registered parallel citation, if supplied.

        A record can supply verified_page_spans keyed by full citation, then by page.
        Values are [start, end] offsets into the same ruling text. Incomplete maps are
        allowed, and malformed or overlapping maps are ignored.
        """
        cache_key = rec["case_id"], norm_reporter(reporter)
        if cache_key not in self._parallel_pages:
            spans = {}
            maps = rec.get("verified_page_spans")
            for cite in rec.get("citations") or ():
                parsed = parse_cite(cite)
                if not parsed or norm_reporter(parsed[1]) != cache_key[1] or not isinstance(maps, dict):
                    continue
                pages = maps.get(cite)
                if not isinstance(pages, dict):
                    continue
                try:
                    rows = sorted((int(page), tuple(bounds)) for page, bounds in pages.items())
                    previous_end = 0
                    for page, (start, end) in rows:
                        if (page < parsed[2] or page in spans or type(start) is not int or type(end) is not int
                                or not previous_end <= start < end <= len(rec.get("text") or "")):
                            raise ValueError("invalid page bounds")
                        spans[page] = start, end
                        previous_end = end
                except (TypeError, ValueError):
                    spans = {}
                break
            self._parallel_pages[cache_key] = spans
        return self._parallel_pages[cache_key]

    def pin_span(self, rec: dict, reporter: str, page: int) -> tuple[int, int] | None:
        if self.is_primary_reporter(rec, reporter) and self.pages_known(rec):
            return self.page_span(rec, page)
        return self.parallel_page_spans(rec, reporter).get(page)

    def pin_spans(self, rec: dict, reporter: str, pins: list[int]) -> list[tuple[int, int]]:
        return [span for pin in pins if (span := self.pin_span(rec, reporter, pin))]

    def marker_cite(self, rec: dict) -> str:
        """The citation whose page numbers the `*NNN` marks in the text count (cached).

        It is the citation with the longest chain of fitting marks; the first citation
        on a tie or when the text has no marks.
        Why: in 39 real records the marks count a parallel reporter, e.g. 647 A.2d 454
        is marked with the pages of 138 N.J. 2. Read against the first citation, every
        mark was dropped, the ruling looked one page long and a right pin became
        PIN_OUT_OF_RANGE (a hard error: exam briefs 26-34 ended CANNOT_VERIFY).
        """
        cid = rec.get("case_id")
        if cid in self._marker_cites:
            return self._marker_cites[cid]
        cites = rec.get("citations") or [""]
        text = rec.get("text") or ""
        stars = [(int(m.group(1)), m.start()) for m in config.PAGE_MARKER_RE.finditer(text)]
        best, best_n = cites[0], 0
        for c in cites:
            p = parse_cite(c)
            if not p:
                continue
            chain = _marker_chain(p[2], [(k, o) for k, o in stars if p[2] <= k <= p[2] + 400],
                                  config.PAGE_MARKER_MAX_STEP)
            # A real chain starts within a few pages of the first page (headnotes and a
            # syllabus come first: 138 N.J. 2 is marked from *6); marks that begin many
            # pages later belong to another reporter or are footnote stars.
            n = len(chain) if chain and chain[0][0] <= p[2] + config.MARKER_START_MAX else 0
            if n > best_n:
                best, best_n = c, n
        if cid is not None:
            self._marker_cites[cid] = best
        return best

    def pages_known(self, rec: dict) -> bool:
        """True if code knows on which page each part of the ruling is.

        Known when the text has page marks, or is short enough to be one page
        (config.ONE_PAGE_CHARS; every Dunmore ruling has marks or is one page). A long
        real ruling with no marks: its page numbers are unknown, so code must not say a
        quote is on the wrong page (only a pin far outside the ruling is flagged).
        """
        return len(self.page_map(rec)) > 1 or len(rec.get("text") or "") <= config.ONE_PAGE_CHARS

    # ---- per-record caches
    def page_map(self, rec: dict) -> list[tuple[int, int]]:
        """Return the page map of a ruling: [(page number, offset where the page starts)].

        The first entry is always the first page at offset 0. Built from the inline
        page markers (config.PAGE_MARKER_RE, e.g. "*219") and cached per ruling.
        Why the filters below: a "*" followed by a number also appears in footnotes
        (footnote stars like "*1") and other text. Only markers that fit the ruling's
        page numbers and go up in small steps are trusted, so a footnote star never
        moves a quote to the wrong page (which would cause a false WRONG_PAGE).
        The rule: markers must be within 400 pages of the first page, then _marker_chain
        keeps the longest chain that goes up by at most PAGE_MARKER_MAX_STEP per step
        (smallest total jump on a tie). A stray in-range star, before, between or after
        the real markers, drops out instead of hiding the real pages (rule M8). A really
        missing marker (218 then 220) is still accepted. Without a parsable first page
        the old greedy rule is used.
        """
        cid = rec["case_id"]
        if cid not in self._pages:
            text = rec.get("text") or ""
            p = parse_cite(self.marker_cite(rec))
            # First page from the citation the marks count ("412 Dun. Rep. 3d 218" -> 218).
            first = p[2] if p else None
            cands: list[tuple[int, int]] = []
            for m in config.PAGE_MARKER_RE.finditer(text):
                n = int(m.group(1))
                # Keep only markers from the first page to 400 pages after it.
                # No ruling is that long, so anything else is a footnote star or noise.
                if first is not None and not (first <= n <= first + 400):
                    continue
                cands.append((n, m.start()))
            if first is not None:
                # Best whole chain of markers, so a stray star cannot hide real pages.
                marks = _marker_chain(first, cands, config.PAGE_MARKER_MAX_STEP)
            else:
                # No first page to anchor a chain: keep the simple greedy rule.
                marks = []
                last = None
                for n, off in cands:
                    if last is not None and not (last < n <= last + config.PAGE_MARKER_MAX_STEP):
                        continue
                    marks.append((n, off))
                    last = n
            if first is None:
                # Fallback when the citation cannot be parsed: the page before the first
                # marker, or page 1 if there are no markers at all.
                first = (marks[0][0] - 1) if marks else 1
            pm = [(first, 0)]
            for n, off in marks:
                if n == pm[-1][0]:
                    continue  # "*218 OPINION" at the first page
                pm.append((n, off))
            self._pages[cid] = pm
        return self._pages[cid]

    def page_of(self, rec: dict, offset: int) -> int:
        """Return the page number that contains `offset` in the ruling's original text.

        Uses a binary search (bisect) on the page start offsets. Text before the first
        marker is on the first page.
        """
        pm = self.page_map(rec)
        # Index of the last page that starts at or before the offset.
        i = bisect.bisect_right([o for _, o in pm], offset) - 1
        return pm[max(i, 0)][0]

    def page_range(self, rec: dict) -> tuple[int, int]:
        """Return (first page, last page) of the ruling.

        Used to see if a pin cite is outside the ruling (PIN_OUT_OF_RANGE).
        """
        pm = self.page_map(rec)
        if not self.pages_known(rec):
            # No marks in a long ruling: a generous guess (CHARS_PER_PAGE_MIN is less text
            # than any reporter page holds), so only a pin far outside is flagged.
            n = len(rec.get("text") or "") // config.CHARS_PER_PAGE_MIN + 2
            return pm[0][0], pm[0][0] + n
        return pm[0][0], pm[-1][0]

    def page_span(self, rec: dict, page: int) -> tuple[int, int] | None:
        """Return (start, end) offsets of one page in the ruling text, or None.

        None means the page is not in the page map. Used to give the judge (and the
        evidence cutter) the text of the pin page.
        """
        pm = self.page_map(rec)
        text = rec.get("text") or ""
        for i, (n, off) in enumerate(pm):
            if n == page:
                # The page ends where the next page starts (or at the end of the text).
                end = pm[i + 1][1] if i + 1 < len(pm) else len(text)
                return off, end
        return None

    def opinion_spans(self, rec: dict) -> list[tuple[int, int, str]]:
        """(start, end, kind) of each separate opinion in the ruling; kind is "dissent" or
        "concurrence". Cached per ruling.

        A separate opinion runs from its heading (config.DISSENT_RE / CONCUR_RE) to the next
        heading of any kind, a majority heading included (config.MAJORITY_RE: "OPINION",
        "PER CURIAM", "X delivered the opinion of the Court"). Text outside every span is
        the court's opinion.
        Why spans and not "everything after the first dissent": some records hold the
        ruling twice (a reporter copy, then the slip opinion), or put a separate opinion
        first (880 A.2d 536 starts with a concurrence; the majority comes after it). The
        old rule marked those majority opinions as dissent. The start of a second copy also
        ends a span (_copy_starts): the copy often has no majority heading, and the first
        copy's dissent then ran over the second copy's majority (365 F.3d 1108: 2 of its 4
        holding sentences were marked dissent).
        """
        cid = rec.get("case_id")
        if cid in self._opinions:
            return self._opinions[cid]
        text = rec.get("text") or ""
        marks = sorted([(m.start(), "dissent") for m in config.DISSENT_RE.finditer(text)]
                       + [(m.start(), "concurrence") for m in config.CONCUR_RE.finditer(text)]
                       + [(m.start(), "majority") for m in config.MAJORITY_RE.finditer(text)]
                       + [(o, "majority") for o in _copy_starts(text)])
        out = []
        for i, (s, kind) in enumerate(marks):
            if kind == "majority":
                continue
            # One heading matched twice ("concurring in part and dissenting in part" fits
            # both patterns): keep the first (concurrence sorts before dissent).
            if out and out[-1][0] == s:
                continue
            end = next((o for o, _ in marks[i + 1:] if o > s), len(text))
            out.append((s, end, kind))
        if cid is not None:
            self._opinions[cid] = out
        return out

    def opinion_kind(self, rec: dict, pos: int) -> str:
        """"dissent", "concurrence" or "majority": which opinion the text at pos is in.

        Why: a quote from a dissent or a concurrence is not what the court held
        (checks.py: IN_DISSENT, IN_CONCURRENCE; judge.py marks such passages).
        """
        for s, e, kind in self.opinion_spans(rec):
            if s <= pos < e:
                return kind
        return "majority"

    def dissent_start(self, rec: dict) -> int | None:
        """Offset of the first dissent heading, or None if there is none."""
        return next((s for s, _, k in self.opinion_spans(rec) if k == "dissent"), None)

    def concurrence_spans(self, rec: dict) -> list[tuple[int, int]]:
        """(start, end) of each concurring opinion (see opinion_spans)."""
        return [(s, e) for s, e, k in self.opinion_spans(rec) if k == "concurrence"]

    def sentences(self, rec: dict) -> Sentences:
        """Return the sentence splitter for a ruling (cached per ruling).

        Used to cut evidence as whole sentences from the original text, so evidence is
        a real, exact substring of the ruling (a gate on the score).
        """
        cid = rec["case_id"]
        if cid not in self._sent:
            self._sent[cid] = Sentences(rec.get("text") or "")
        return self._sent[cid]

    def normed(self, rec: dict) -> tuple[str, list[int]]:
        """Return (normalised text, map back to original offsets) for a ruling (cached).

        The normalised text is lower case, with one space for any whitespace, plain
        quotes and dashes, and page markers removed. The map gives, for every character
        of it, its offset in the original text.
        Why: a brief's quote can cross a page break (`*220`) in the ruling. We match on
        the clean text, then use the map to cut the evidence from the ORIGINAL text,
        so the evidence is still an exact substring.
        """
        cid = rec["case_id"]
        if cid not in self._norm:
            self._norm[cid] = norm_with_map(rec.get("text") or "")
        return self._norm[cid]

    def overruled_as_of(self, case_id: str, as_of: str) -> list[dict]:
        """Return the overrule edges for this case decided on or before `as_of` (inclusive).

        The edges are sorted by date when the database loads, so this is one binary search
        (bisect) over the dates, not a scan. Only a ruling decided on or before `as_of`
        counts (a later one leaves the case good law for this audit); the build already
        dropped targets that are not older than their overruling ruling. Dates are ISO
        strings (YYYY-MM-DD), so plain string comparison orders them. [] for an unknown id.
        """
        edges = self.overruled_index.get(case_id)
        if not edges:
            return []
        return edges[:bisect.bisect_right(self._overrule_dates[case_id], as_of)]

    def overrule_candidates(self, case_id: str, as_of: str) -> list[dict]:
        """Thin wrapper kept for older callers: the same as overruled_as_of."""
        return self.overruled_as_of(case_id, as_of)

    def is_overruled(self, case_id: str, as_of: str) -> bool:
        """The one-call check: True when a STRONG edge that is not "other grounds" or partial exists.

        The edge must be decided on or before `as_of`. Weak hints and "other grounds" edges
        never make this True (they only inform the judge).
        """
        return any(e["scope"] == "full" for e in self.overruled_as_of(case_id, as_of))

    def overrule_report(self) -> list[dict]:
        """One row per edge for humans, sorted by date (used by tools/build_overrule_map.py).

        Row keys: overruled_case_id, overruled_name, overruled_citations, by_case_id, by_name,
        date, tier ("strong" or "weak"), other_grounds, sentence (cut to 160 characters).
        """
        rows = []
        for cid, edges in self.overruled_index.items():
            old = self.by_id[cid]
            for e in edges:
                by = self.by_id[e["by_case_id"]]
                rows.append({
                    "overruled_case_id": cid, "overruled_name": old.get("case_name"),
                    "overruled_citations": list(old.get("citations") or []),
                    "by_case_id": e["by_case_id"], "by_name": by.get("case_name"),
                    "date": e["by_date"], "tier": "weak" if e["weak"] else "strong",
                    "other_grounds": e["other_grounds"], "partial": e.get("partial", False), "scope": e["scope"],
                    "sentence": " ".join(by["text"][e["sentence_start"]:e["sentence_end"]].split())[:160]})
        rows.sort(key=lambda r: (r["date"], r["overruled_case_id"], r["by_case_id"]))
        return rows


# ------------------------------------------------------------------ overrule map
def _marker_chain(first: int | None, candidates: list[tuple[int, int]],
                  max_step: int) -> list[tuple[int, int]]:
    """Pick the real page markers out of candidate "*N" marks: the longest chain that goes up.

    `candidates` are (page number, offset) in text order. A chain must go strictly up, by at
    most `max_step` per step, starting from `first` (the ruling's first page; if it is None
    the chain may start anywhere). Among chains, the one with the MOST markers wins; on a tie
    the one with the SMALLEST total jump wins.
    Why: a greedy filter accepts a stray footnote star (like "*225" before "*219") and then
    drops the real pages after it. Choosing the best whole chain lets stray stars fall out.
    Simple dynamic programming, O(k^2) for k candidates, which is fine for one ruling.
    """
    # best[i] = (markers in the best chain ending at candidate i, total jump, previous index).
    # The start (the first page) is virtual: chains that begin there have prev = -1.
    best: list[tuple[int, int, int]] = []
    for i, (n, _) in enumerate(candidates):
        cand = None
        if first is None or first < n <= first + max_step:
            cand = (1, n - first if first is not None else 0, -1)
        for j in range(i):
            pn = candidates[j][0]
            if best[j][0] and pn < n <= pn + max_step:
                opt = (best[j][0] + 1, best[j][1] + (n - pn), j)
                # more markers first, then the smaller total jump
                if cand is None or (opt[0], -opt[1]) > (cand[0], -cand[1]):
                    cand = opt
        best.append(cand if cand is not None else (0, 0, -1))
    ends = [i for i in range(len(best)) if best[i][0] > 0]
    if not ends:
        return []
    end = max(ends, key=lambda i: (best[i][0], -best[i][1]))
    chain = []
    while end != -1:
        chain.append(candidates[end])
        end = best[end][2]
    chain.reverse()
    return chain


def build_overrule_map(db: CaseDB) -> dict[str, list[dict]]:
    """Find overrulings by reading every ruling's text once, at load time.

    Returns {overruled case_id: [edge, ...]}, each list sorted by date. An edge is
    {by_case_id, by_date, sentence_start, sentence_end, phrase, other_grounds, weak}. The
    sentence offsets point into the OVERRULING ruling's text, so it can be quoted as evidence.
    How: a sentence in a later ruling with a STRONG cue (config.OVERRULE_PHRASES) makes a hard
    edge; a WEAK cue (config.OVERRULE_WEAK_RE: "we abandon X", "X is overturned") makes an edge
    with weak=True (a hint for the judge). Negations ("decline to overrule") and a party's mere
    request make none. The target is named by citation, by full case name or by a unique short
    name ("We overrule Harlow."). Voice decides which side of the cue to read: active ("we
    overrule X") reads AFTER it, passive ("X is overruled") BEFORE it, unclear reads both. If the
    chosen side names no case, the sentence before is tried ("In Smith v. Jones we held X. We now
    overrule that holding."). Only an older ruling can be the target.
    Why at load time: it is code only and done once, so each request only filters by
    date (see overruled_as_of). The as_of date is NOT applied here. The AI judge
    later checks "overruled on other grounds" (the other_grounds flag is a hint).
    """
    # All case names in normalised form, used when a sentence names a case without
    # its citation. Only names with " v. " are used, to avoid matching common words.
    names = []
    for r in db.records:
        n = norm_gate(r.get("case_name") or "")
        if " v. " in n:
            names.append((n, r["case_id"]))
    shorts = _short_names(db)
    out: dict[str, list[dict]] = {}
    for r in db.records:
        text = r.get("text")
        if not text:
            continue  # text unavailable: nothing to read
        low = text.lower()
        # Quick skip: most rulings never use an overrule word.
        if not (any(p in low for p in config.OVERRULE_PHRASES) or config.OVERRULE_WEAK_RE.search(text)):
            continue
        sents = Sentences(text)
        for i, (s, e) in enumerate(sents.spans):
            sent = low[s:e]
            # Fast path: most sentences hold no cue at all.
            if not (any(p in sent for p in config.OVERRULE_PHRASES) or config.OVERRULE_WEAK_RE.search(sent)):
                continue
            # Request spans are blanked (same length, so offsets hold). A request the court
            # grants ("... and we agree") still counts, read from the whole sentence.
            rest = _blank_requests(sent)
            cue = _find_cue(rest)
            if not cue and _request_granted(low, sents.spans, i):
                cue = _find_cue(sent)
            # Skip sentences without a cue, and denials like "we decline to overrule"
            # (a false OVERRULED would be a wrong FLAGGED: -0.5).
            if not cue or any(n in sent for n in config.OVERRULE_NEGATIONS):
                continue
            weak, phrase, cs, ce = cue
            voice = _voice(sent, cs, ce, text[s:e][cs:ce])
            sentence = text[s:e]
            segment = {"active": sentence[ce:], "passive": sentence[:cs]}.get(voice, sentence)
            targets = _mentions(db, segment, names, shorts if voice != "both" else None)
            if not targets and voice == "active" and config.OVERRULE_ANAPHOR_RE.match(sentence[ce:]):
                # "... and today we overrule that holding": the case is the one named before.
                targets = _mentions(db, sentence[:cs], names)
            if not targets and i > 0:
                # Fallback: the target case is often named in the sentence before.
                ps, pe = sents.spans[i - 1]
                targets = _mentions(db, text[ps:pe], names)
            # "overruled on other grounds": the case may still be good law on the point
            # cited, so this is only a hint for the judge, not an automatic OVERRULED.
            og = any(p in sent for p in config.OTHER_GROUNDS_PHRASES)
            # "to the extent ... it is overruled": only part of the case; the judge decides.
            partial = any(p in sent for p in config.PARTIAL_OVERRULE_PHRASES)
            # The next sentences say which point is overruled ("... on the point addressed
            # here. ... We leave its separate rule undisturbed."): keep their end offset and
            # whether they leave the rest of the case in force (then the overruling is partial).
            nxt = sents.spans[i + 1:i + 1 + config.OVERRULE_SCOPE_SENTENCES]
            scope_end = nxt[-1][1] if nxt else e
            left_in_force = any(config.LEFT_IN_FORCE_RE.search(text[ns:ne]) for ns, ne in nxt)
            partial = partial or left_in_force
            for cid in targets:
                if cid == r["case_id"]:
                    continue  # a ruling does not overrule itself
                # Only an older ruling can be overruled; a same-day or later "target" is
                # a wrong match, so it is dropped.
                if db.by_id[cid].get("date_filed", "") >= r.get("date_filed", ""):
                    continue
                edge = {"by_case_id": r["case_id"], "by_date": r.get("date_filed", ""),
                        "sentence_start": s, "sentence_end": e, "phrase": phrase,
                        "other_grounds": og, "partial": partial, "weak": weak,
                        "scope_end": scope_end, "left_in_force": left_in_force}
                out.setdefault(cid, []).append(overruling.describe_edge(db, db.by_id[cid], r, edge))
    for cid, edges in out.items():
        # A weak edge is redundant when the same ruling also has a strong edge to the same case.
        strong_by = {e["by_case_id"] for e in edges if not e["weak"]}
        edges[:] = sorted((e for e in edges if not (e["weak"] and e["by_case_id"] in strong_by)),
                          key=lambda e: (e["by_date"], e["by_case_id"], e["sentence_start"]))
    return out


def _blank_requests(sent: str) -> str:
    """Return the sentence with every request span (config.OVERRULE_REQUEST_RE) replaced by spaces.

    Same length as the input, so offsets found in the result are valid in the original.
    Why: "Lund asks us to overrule X, but we do not reach it" has no overruling left.
    """
    return config.OVERRULE_REQUEST_RE.sub(lambda m: " " * len(m.group()), sent)


def _find_cue(low: str):
    """Find the overrule cue in a lower-case sentence: (weak, phrase, start, end) or None.

    A STRONG cue (config.OVERRULE_PHRASES) wins; the earliest one is used. Otherwise a WEAK cue
    (config.OVERRULE_WEAK_RE) is looked for, with phrase = its matched text.
    """
    hits = [(low.find(p), k, p) for k, p in enumerate(config.OVERRULE_PHRASES) if p in low]
    if hits:
        pos, _, p = min(hits)
        return False, p, pos, pos + len(p)
    m = config.OVERRULE_WEAK_RE.search(low)
    return (True, m.group(0), m.start(), m.end()) if m else None


def _voice(sent: str, start: int, end: int, cue_text: str) -> str:
    """Return "active", "passive" or "both" (unclear) for the cue at sent[start:end].

    A weak cue that carries its own subject ("we abandon", "is overturned") tells the voice
    itself; otherwise the words just before the cue are read (config.OVERRULE_ACTIVE_RE /
    OVERRULE_PASSIVE_RE). "both" keeps the whole sentence, as before.
    """
    lead = cue_text.lower()
    if lead.startswith("we "):
        return "active"
    if lead.startswith(("is ", "are ")):
        return "passive"
    before = sent[:start]
    if config.OVERRULE_ACTIVE_RE.search(before):
        return "active"
    if config.OVERRULE_PASSIVE_RE.search(before):
        return "passive"
    return "both"


def _short_names(db: CaseDB):
    """Build the short-name lookup: (regex, {word: case_id}) or None.

    The key word of a ruling is the first word of its FIRST party ("Harlow" in "Harlow v.
    Benning"). A word counts only if exactly one ruling has it, it is capitalised, at least
    3 letters, and not generic (config.OVERRULE_SHORT_NAME_GENERIC). An ambiguous word matches
    nothing: guessing would mark the wrong case.
    """
    owners: dict[str, set[str]] = {}
    for r in db.records:
        name = r.get("case_name") or ""
        if " v. " not in name:
            continue
        m = re.match(r"[A-Z][A-Za-z'\-]{2,}", name.strip())
        if m and m.group(0).lower() not in config.OVERRULE_SHORT_NAME_GENERIC:
            owners.setdefault(m.group(0), set()).add(r["case_id"])
    unique = {w: next(iter(c)) for w, c in owners.items() if len(c) == 1}
    if not unique:
        return None
    return re.compile(r"\b(?:" + "|".join(re.escape(w) for w in sorted(unique)) + r")\b"), unique


def _request_granted(low: str, spans: list[tuple[int, int]], i: int) -> bool:
    """True when the court grants the request made in sentence number i.

    Takes the lower-case ruling text, its sentence spans and the index of a sentence that
    only makes a request. The request is granted when the sentence itself or the next one
    says so ("we agree", "we accept", "we do so", config.OVERRULE_ACCEPT_RE) and the request
    sentence holds no decline ("we decline", "we do not reach it", OVERRULE_DECLINE_RE).
    Why: "The State asks us to overrule X, and we agree" overrules X. Treating it as a
    mere request would lose a real overruling, and a missed overruling is the costlier
    error (the case looks like good law, so a brief could be wrongly VERIFIED).
    """
    s, e = spans[i]
    sent = low[s:e]
    if config.OVERRULE_DECLINE_RE.search(sent):
        return False
    nxt = low[spans[i + 1][0]:spans[i + 1][1]] if i + 1 < len(spans) else ""
    return bool(config.OVERRULE_ACCEPT_RE.search(sent) or config.OVERRULE_ACCEPT_RE.search(nxt))


def _mentions(db: CaseDB, sentence: str, names, shorts=None) -> list[str]:
    """Return the case_ids a sentence refers to, in order, without repeats.

    Citations in the sentence are tried first because they are exact. Only if none is
    found are full case names searched (normalised, so case and quote forms do not
    matter). `names` is the list of (normalised name, case_id) from build_overrule_map.
    Last resort, only when `shorts` is given (see _short_names): a unique capitalised first
    party word ("Harlow"), matched case-sensitively on word boundaries.
    """
    found: list[str] = []
    for m in db.cite_regex.finditer(sentence):
        rec = db.lookup(m.group(1), m.group(2), m.group(3))
        if rec and rec["case_id"] not in found:
            found.append(rec["case_id"])
    if not found:
        # Fallback: look for a full "X v. Y" case name in the sentence.
        ns = norm_gate(sentence)
        for n, cid in names:
            if n in ns and cid not in found:
                found.append(cid)
    if not found and shorts:
        rx, owner = shorts
        for m in rx.finditer(sentence):
            if owner[m.group(0)] not in found:
                found.append(owner[m.group(0)])
    return found


# ------------------------------------------------------------------ loading
# The one shared database for the process, and the lock that guards its first load.
_DB: CaseDB | None = None
_DB_LOCK = threading.Lock()


def load_records(path: str | Path) -> list[dict]:
    """Read a JSON-lines file: one JSON object per line. Blank lines are skipped."""
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def _resolve_path() -> Path | None:
    """Find a local cases.jsonl, or return None.

    Order: config.CASES_PATH (or the CASES_PATH environment variable), then the copy
    bundled in app/agent/data/. Why: every exam case is a cold start, so the file is
    bundled in the package and loads without a download.
    """
    for p in (config.CASES_PATH or os.environ.get("CASES_PATH", ""), DATA_DIR / "cases.jsonl"):
        if p and Path(p).is_file():
            return Path(p)
    return None


def get_db() -> CaseDB:
    """Return the shared CaseDB, loading it on first use.

    Loads from a local file if there is one, otherwise downloads config.CASES_URL.
    Uses "double-checked locking": a fast check without the lock, then a second check
    inside it, so many threads at start-up load the 9 MB file only once.
    Raises FileNotFoundError if there is no file and no URL; the pipeline catches any
    error and returns the abstain shape, so the request still gets valid JSON.
    """
    global _DB
    if _DB is None:
        with _DB_LOCK:
            if _DB is None:
                path = _resolve_path()
                if path:
                    records = load_records(path)
                elif config.CASES_URL:
                    # Fallback: the file was not bundled, so download it once.
                    log.warning("cases.jsonl not bundled; downloading %s", config.CASES_URL)
                    # 30 s timeout: a hung download must not use the whole request budget.
                    with urllib.request.urlopen(config.CASES_URL, timeout=30) as resp:
                        records = [json.loads(l) for l in resp.read().decode("utf-8").splitlines() if l.strip()]
                else:
                    raise FileNotFoundError("no cases.jsonl: set CASES_PATH or CASES_URL")
                configured_scope = os.environ.get("OVERRULE_INDEX_PATH")
                scope_path = None
                if configured_scope:
                    scope_path = Path(configured_scope)
                elif path and path.with_name("overrule_index.json").is_file():
                    scope_path = path.with_name("overrule_index.json")
                _DB = CaseDB(records, cases_path=path, scope_path=scope_path)
                log.info("case db: %d records, %d citation keys, %d reporters",
                         len(records), len(_DB.index), len(_DB.reporters))
    return _DB


def set_db(db: CaseDB | None) -> None:
    """Replace the shared database. For tests and the eval runner.

    Pass a CaseDB built from synthetic records, or None to force a fresh load next time.
    """
    global _DB
    _DB = db


def _copy_starts(text: str) -> list[int]:
    """Offsets where a record starts its ruling again (a record that holds it twice).

    How: letters only (so page marks, spacing and line breaks do not matter), take a 60-letter
    sample 1,500 and 3,000 letters into the text and find where it occurs again later; the
    copy starts that many letters before each later hit. Two samples, so one spot that the
    two copies print differently does not hide the copy. A dissent that happens to quote
    those exact words only ends its span early (the safe side).
    """
    pos = [i for i, c in enumerate(text) if c.isalpha()]
    flat = "".join(text[i] for i in pos).lower()
    out: set[int] = set()
    for off in (1500, 3000):
        probe = flat[off:off + 60]
        if len(probe) < 60:
            continue
        k = flat.find(probe, off + 60)
        while k >= 0:
            out.add(pos[max(0, k - off)])
            k = flat.find(probe, k + 1)
    return sorted(out)
