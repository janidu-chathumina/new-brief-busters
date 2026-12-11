"""Build the final response JSON from code findings and AI judgements. Code builds every field.

Pipeline step: "assemble" (the last step). It runs after the AI judge (judge.py).

What happens, per citation:
1. decide(): a fixed policy turns code findings + the model's judgement into the final
   verdict, error type and confidence. Code facts can overrule the model.
2. pick_evidence(): code cuts the evidence text from a ruling. Evidence is always a slice
   of a ruling's original text, so it is an exact copy by construction. The model never
   types evidence.
3. Security scrub: planted instructions and tokens from the brief are never repeated.
4. validate_response(): the output is checked against the contract before it is sent.

Why it exists: the score punishes wrong answers more than abstaining (wrong VERIFIED -1,
wrong FLAGGED -0.5, CANNOT_VERIFY 0), and one bad field makes the whole output invalid
(score 0). So the final answer is built and checked by code, not by the model.
"""
from __future__ import annotations

import re

from . import config
from .casedb import CaseDB
from .checks import _content_words, code_verdict, codes, locate_quote, proven_misquote, proven_wrong_name
from .citations import primary_use
from .datatypes import BriefDoc, CitationItem, Finding, Judgement
from . import security as sec_mod
from .textnorm import norm_gate, norm_loose

# A model VERIFIED is not trusted when code found one of these hard facts.
# (Each one is a proven problem, so "all good" cannot be right.)
HARD_ERRORS = {"NAME_MISMATCH", "PAGE_MISMATCH", "PIN_OUT_OF_RANGE", "QUOTE_KEYWORD_CHANGE",
               "OVERRULE_CONFIRMED", "IN_DISSENT", "QUOTE_NOT_FOUND", "SUPPORT_OFF_PIN",
               "ELLIPSIS_DROPS_LIMIT", "IN_CONCURRENCE"}
# A model FLAGGED of these types is not trusted when code proved the opposite fact.
# Example: the model says MISQUOTE, but code found the quote word for word (QUOTE_EXACT).
CONTRADICTED_BY = {"MISQUOTE": {"QUOTE_EXACT"}, "WRONG_PAGE": {"PAGE_OK"},
                   "WRONG_NAME": {"NAME_MATCH"},
                   # the rule index matched the brief's rule to the part the later court left in force
                   "OVERRULED": {"OVERRULE_PRESERVED"}}
# Findings that mean the brief quoted this case somewhere (any use).
QUOTE_CODES = {"QUOTE_EXACT", "QUOTE_ALTERED", "QUOTE_NOT_FOUND", "QUOTE_KEYWORD_CHANGE", "QUOTE_ELLIPSIS"}
# ...unless another use of the same case shows the problem (a case can be cited twice).
# A plain ellipsis (QUOTE_ELLIPSIS) is not support: on an exact quote only an ellipsis that
# drops a limit is a MISQUOTE (golden brief 8); one that drops "in such a statute" is not
# (golden brief 18, VERIFIED), and the model flagged that one.
SUPPORTED_BY = {"MISQUOTE": {"QUOTE_ALTERED", "QUOTE_NOT_FOUND", "QUOTE_KEYWORD_CHANGE", "ELLIPSIS_DROPS_LIMIT"},
                "WRONG_PAGE": {"PAGE_MISMATCH", "PIN_OUT_OF_RANGE", "SUPPORT_OFF_PIN"},
                "WRONG_NAME": {"NAME_MISMATCH", "NAME_UNSURE"},
                "OVERRULED": {"OVERRULE_CANDIDATE", "OVERRULE_CONFIRMED"}}

# Later rulings that the judge may rely on for a proposition-specific overruling.
OVERRULE_FINDINGS = {"OVERRULE_CANDIDATE", "OVERRULE_HINT", "OVERRULED_OTHER_GROUNDS", "OVERRULED_IN_PART"}

# Output schema (docs/brief.md). An item with any other field makes the whole output
# invalid (score 0), so validate_response() checks against these sets.
ITEM_FIELDS = {"key", "verdict", "error_type", "evidence", "confidence"}
TOP_FIELDS = {"items", "summary", "abstain", "abstain_reason"}
VERDICTS = {"VERIFIED", "FLAGGED", "CANNOT_VERIFY"}


# ------------------------------------------------------------------ verdict policy
_NO_ITEM = {"text_status": "available", "text": "x"}  # stand-in record when decide() gets no item


def decide(item: CitationItem, f: list[Finding], j: Judgement | None,
           *, db: CaseDB | None = None) -> tuple[str, str | None, float]:
    """The verdict of _decide, except that a quote exact only through a hyphen restored at a
    line end (QUOTE_LINEBREAK_HYPHEN) is never VERIFIED or MISQUOTE: either could be the
    wrong reading, so CANNOT_VERIFY (config.LINEBREAK_HYPHEN_ABSTAIN). Other errors stand."""
    v, et, conf = _decide(item, f, j, db=db)
    if (config.LINEBREAK_HYPHEN_ABSTAIN and "QUOTE_LINEBREAK_HYPHEN" in codes(f)
            and (v == "VERIFIED" or et == "MISQUOTE")):
        return "CANNOT_VERIFY", None, min(conf, 0.5)
    return v, et, conf


def _decide(item: CitationItem, f: list[Finding], j: Judgement | None,
            *, db: CaseDB | None = None) -> tuple[str, str | None, float]:
    """Turn code findings and the model's judgement into the final verdict.

    Takes the citation, its code findings and the judgement (None if there was no call
    or the call failed).
    Returns (verdict, error_type or None, confidence).

    Why: the scoring is uneven (wrong VERIFIED -1, wrong FLAGGED -0.5, CANNOT_VERIFY 0),
    so the policy is careful. The order of checks matters:
    1. Case not in the database -> FLAGGED FABRICATED_CASE (code is sure).
    2. Ruling text not available -> CANNOT_VERIFY (nothing to check against).
       Rules 1 and 2 also read the item itself, so a lost finding cannot change them.
    3. No judgement -> use the code-only verdict, but never VERIFIED (code cannot check
       the holding): that becomes CANNOT_VERIFY, confidence at most 0.5.
    3b. Code proved the quoted words were changed (checks.proven_misquote) and the model
       did not flag: FLAGGED MISQUOTE (a changed quote is a MISQUOTE by definition).
    3c. Same for a name that shares (almost) no word with the record's: FLAGGED WRONG_NAME.
    4. Model VERIFIED: keep it only if confidence >= VERIFY_MIN_CONF (0.70) and code found
       no hard error and no CHECK_ERROR (crashed checks = no proof). Otherwise CANNOT_VERIFY.
    5. Model FLAGGED: keep it only if the error type is valid, confidence >=
       FLAG_MIN_CONF (0.60) and code did not prove the opposite. If code saw a
       higher-priority error, report that one instead.
    6. Anything else -> CANNOT_VERIFY.
    """
    c = codes(f)
    # A case can be cited more than once. When one use quotes the ruling word for word and
    # another use's quote cannot be found, the findings hold QUOTE_EXACT and QUOTE_NOT_FOUND
    # at the same time. QUOTE_NOT_FOUND is a hard error, so the weaker use used to veto the
    # stronger one: "401 Dun. Rep. 3d 540" lost a 0.99 VERIFIED that way. A quote proven
    # word for word is the better evidence about the same case, so the veto is dropped.
    # (Only the veto: an altered or key-word-changed quote still flags MISQUOTE below.)
    # c_all keeps every finding: the veto drop is only for VERIFIED. When the model itself
    # says MISQUOTE, the use whose quote is not in the ruling is what supports it (see
    # SUPPORTED_BY): exam brief 17's 386 Dun. Rep. 3d 603 was FLAGGED MISQUOTE in seven
    # runs in a row and became CANNOT_VERIFY at 01:30 on 11 Dec when this drop hid it.
    c_all = c
    if "QUOTE_EXACT" in c and "QUOTE_NOT_FOUND" in c:
        c = c - {"QUOTE_NOT_FOUND"}
    # These two certainties come from the ITEM too, so a lost finding (a crashed check)
    # cannot change them.
    rec = item.record if item is not None else _NO_ITEM
    if "NOT_FOUND" in c or rec is None:
        return "FLAGGED", "FABRICATED_CASE", 0.9
    if ("UNAVAILABLE" in c or (rec is not _NO_ITEM
                               and (rec.get("text_status") != "available" or not rec.get("text")))):
        return "CANNOT_VERIFY", None, 0.9
    if j is None:
        # Code cannot check the holding, so code alone never gives VERIFIED: a brief can
        # quote exactly and still claim the opposite (-1). Code-proven flags stay.
        cv = code_verdict(f)
        return ("CANNOT_VERIFY", None, min(cv[2], 0.5)) if cv[0] == "VERIFIED" else cv
    # Clamp confidence to 0..1 in case the model returns a value out of range.
    v, et, conf = j.verdict, j.error_type, max(0.0, min(1.0, j.confidence))
    # Code proved the quoted words were changed (a key word flipped): MISQUOTE, even if
    # the model judged only the brief's own sentence and said VERIFIED or CANNOT_VERIFY.
    if v != "FLAGGED" and proven_misquote(f):
        return "FLAGGED", "MISQUOTE", 0.85
    # 3c. The brief's name clearly is not the record's (checks.proven_wrong_name).
    if v != "FLAGGED" and proven_wrong_name(f):
        return "FLAGGED", "WRONG_NAME", 0.8
    if v == "VERIFIED":
        if "OVERRULE_CONFIRMED" in c or {"QUOTE_EXACT", "QUOTE_ALTERED"} <= c:
            cv = code_verdict(f)
            if cv[0] == "FLAGGED":
                return cv
        # VERIFIED needs high confidence AND no proven problem; else abstain (score 0, not -1).
        # CHECK_ERROR: the code checks crashed, so there is no positive proof.
        if conf < config.VERIFY_MIN_CONF or c & HARD_ERRORS or "CHECK_ERROR" in c:
            return "CANNOT_VERIFY", None, min(conf, 0.5)
        return "VERIFIED", None, conf
    if v == "FLAGGED":
        # Only code may say FABRICATED_CASE (the model sees a record, so the case exists).
        if et not in config.ERROR_TYPES or et == "FABRICATED_CASE":
            return "CANNOT_VERIFY", None, 0.5
        contradicted = bool(c & CONTRADICTED_BY.get(et, set())) and not (c_all & SUPPORTED_BY.get(et, set()))
        # MISQUOTE needs quoted words tied to this case. With no quote finding at all, the
        # model read another case's quote from the context: not trusted (a false FLAGGED
        # costs 0.5).
        if et == "MISQUOTE" and not c & QUOTE_CODES:
            contradicted = True
        unmapped_pin = et == "WRONG_PAGE" and item is not None and not c & SUPPORTED_BY["WRONG_PAGE"] and not any(
            use.pins and (db is None or db.pin_spans(rec, use.reporter, use.pins)) for use in item.uses
        )
        unchecked_pin = et == "WRONG_PAGE" and "PAGE_UNCHECKED" in c and not c & (
            {"PAGE_OK"} | SUPPORTED_BY["WRONG_PAGE"]
        )
        # (No rule turns a MISREPRESENTED_HOLDING with an exact quote into CANNOT_VERIFY: an
        # exact quote can still be used for a holding the court did not reach. Such a rule,
        # added before the 00:30 exam run of 11 Dec, lost MISREPRESENTED_HOLDING flags on
        # exam briefs 13, 16, 20 and 23 that all six earlier runs had given.)
        if conf < config.FLAG_MIN_CONF or contradicted or unmapped_pin or unchecked_pin:
            # model unsure or contradicted: fall back to what code can prove
            cv = code_verdict(f)
            # A preserved rule: code proved the quote, page and name, and the rule index that the
            # cited rule stayed good law. The model's OVERRULED was the only objection.
            if et == "OVERRULED" and contradicted and cv[0] == "VERIFIED":
                return cv
            return cv if cv[0] == "FLAGGED" else ("CANNOT_VERIFY", None, 0.5)
        # code saw a higher-priority error the model did not name
        # (ERROR_PRIORITY: when several errors apply, the contract wants the first one)
        cv = code_verdict(f)
        if cv[0] == "FLAGGED" and config.ERROR_PRIORITY.index(cv[1]) < config.ERROR_PRIORITY.index(et):
            return "FLAGGED", cv[1], max(conf, cv[2])
        return "FLAGGED", et, conf
    # Model said CANNOT_VERIFY (or something unknown): cap confidence.
    return "CANNOT_VERIFY", None, min(conf, 0.6)


# Sentences the opinion attributes to a question, a party or another court: not its own rule.
_OPINION_CUES = [
    re.compile(r"^(?:(?:the )?(?:principal |only |first )?(?:issue|question)"
               r"(?: presented| before us| on appeal)? is|we (?:consider|address)) whether\b", re.I),
    re.compile(r"^(?:(?:the )?(?:appellant|appellee|petitioner|respondent|plaintiff|defendant|"
               r"state|government|parties)\s+.{0,45}?\b(?:argues?|contends?|claims?|asserts?))\b", re.I),
    re.compile(r"^(?:syllabus|headnotes?)\b", re.I),
    re.compile(r"^(?:the )?(?:lower|trial|district|appeals|[a-z]+ circuit) court (?:held|found|concluded|ruled)\b", re.I),
    re.compile(r"^(?:in [^,]{3,110}, )?(?:(?:another|that) court|(?!(?:we|it|court)\b)(?-i:[A-Z])[\w’'-]+) "
               r"(?:held|stated|explained)\b", re.I),
]


def source_role(text: str) -> bool:
    """True when the sentence is a question presented, a party's argument, a headnote or
    another court's ruling, as the opinion reports it."""
    text = re.sub(r"^(?:\s*\*\d+|[\s\"“])+", "", text)
    return any(rx.match(text) for rx in _OPINION_CUES)


# ------------------------------------------------------------------ evidence
def _find_norm(db: CaseDB, rec: dict, phrase: str,
               pins: list[tuple[int, int]] = ()) -> tuple[int, int] | None:
    """Find a phrase in a ruling, ignoring small differences in spaces, quotes and case.

    Takes the database, the ruling record and the phrase (for example the model's
    support quote). Returns (start, end) offsets in the ORIGINAL ruling text, or None.

    Why: the model may copy a phrase with small changes (spacing, curly quotes, page
    markers like *219). We search in a normalized copy of the text, then map the match
    back to the original text, so the evidence we cut is still an exact substring.
    Phrases shorter than EVIDENCE_MIN_CHARS (12) are ignored as too weak.
    """
    norm, idx = db.normed(rec)
    p = norm_gate(config.PAGE_MARKER_RE.sub(" ", phrase)).strip(" .\"'")
    if len(p) < config.EVIDENCE_MIN_CHARS:
        return None
    first = None
    k = norm.find(p)
    while k >= 0:
        # idx maps each normalized character back to its original offset.
        span = (idx[k], idx[k + len(p) - 1] + 1)
        first = first or span
        if not pins or _span_on_pin(span, pins):
            return span
        k = norm.find(p, k + 1)
    return first


# Notes the model adds to a support quote that are not ruling text: "(page 346, dissent
# only)", "Gupta, J., dissenting."
_SUPPORT_NOTE_RE = re.compile(r"\([^()]*\b(?:page|dissent\w*|concurr\w*|majority)\b[^()]*\)"
                              r"|\b[A-Z][A-Za-z'’-]+, (?:C\. ?)?JJ?\., (?:dissenting|concurring)\b\.?")


def _locate_support(db: CaseDB, rec: dict, phrase: str,
                    pins: list[tuple[int, int]] = ()) -> tuple[int, int] | None:
    """Find the model's support quote; when the whole phrase is not ruling text, the longest
    of its sentences that is (the model may add a note or a sentence of its own)."""
    span = _find_norm(db, rec, phrase, pins)
    if span:
        return span
    pieces = re.split(r"(?<=[.!?])\s+|\s*(?:\.\s?\.\s?\.|…)\s*", _SUPPORT_NOTE_RE.sub(" ", phrase))
    for piece in sorted(pieces, key=len, reverse=True):
        if len(piece.strip()) >= config.EVIDENCE_MIN_CHARS and (span := _find_norm(db, rec, piece, pins)):
            return span
    return None


def _fuzzy_support(db: CaseDB, rec: dict, phrase: str, pins: list[int]) -> tuple[int, int] | None:
    """The sentence holding a near copy of the support quote (a word dropped, a spelling).

    Why: without it a right VERIFIED with no quote in the brief lost its evidence and became
    CANNOT_VERIFY (exam brief 27, 326 F.3d 1309).
    """
    try:
        res = locate_quote(db, rec, phrase, pins or None)
    except Exception:
        return None
    if not (res and res[1] and res[2] >= config.SUPPORT_FUZZY_MIN):
        return None
    # A fuzzy window may take a word of the sentence before it: use the sentence at its middle.
    s, e = db.sentences(rec).at((res[1][0] + res[1][1]) // 2)
    return (s, e) if e - s >= config.EVIDENCE_MIN_CHARS else None


def _majority_counterpart(db: CaseDB, rec: dict, item: CitationItem) -> tuple[int, int] | None:
    """The majority-opinion sentence sharing the most content words (at least 2) with what
    the brief says the case held: the court's own rule, as evidence against a brief that
    states a dissent's rule as the holding."""
    want = set()
    for use in item.uses:
        want |= _content_words(use.proposition or use.context or "")
    best, best_span = 1, None
    for s, e in db.sentences(rec).spans:
        sentence = rec["text"][s:e]
        # The court's own rule: not the question it states or a party's argument.
        if (e - s < config.EVIDENCE_MIN_CHARS or db.opinion_kind(rec, s) != "majority"
                or _ISSUE_STATEMENT_RE.match(norm_loose(sentence)) or source_role(sentence)):
            continue
        score = len(want & _content_words(sentence))
        if score > best:
            best, best_span = score, (s, e)
    return best_span


def _span_on_pin(span: tuple[int, int], pins: list[tuple[int, int]]) -> bool:
    return any(a < span[1] and span[0] < b for a, b in pins)


def overruling_candidates(findings: list[Finding], db: CaseDB) -> list[tuple[Finding, int, int]]:
    """Use the same bounded scope spans for the judge prompt and the evidence cutter."""
    entries = [f for f in findings if f.code in OVERRULE_FINDINGS and f.record_id and f.span]
    candidates = []
    for f in entries[-config.MAX_PASSAGES:]:
        later = db.by_id[f.record_id]
        text = later["text"]
        start, end = f.span
        sents = db.sentences(later)
        next_index = sents.index_at(end - 1) + 1
        scope_limit = min(end + config.OVERRULE_CONTEXT_CHARS, start + config.PASSAGE_CHARS)
        scope_end = min(end, scope_limit)
        # The court may explain which rule it displaced and what remains good law
        # immediately after announcing the overruling.
        for s, e in sents.spans[next_index:next_index + 2]:
            if e > scope_limit or "\n\n" in text[scope_end:s]:
                break
            scope_end = e
        candidates.append((f, start, scope_end))
    return candidates


def _overrule_evidence(findings: list[Finding], judgement: Judgement | None,
                       db: CaseDB) -> str | None:
    confirmed = next((f for f in findings if f.code == "OVERRULE_CONFIRMED"), None)
    if confirmed:
        s, e = confirmed.span
        return db.by_id[confirmed.record_id]["text"][s:e]
    if not judgement:
        return None

    candidates = overruling_candidates(findings, db)
    selected = judgement.overruling_candidate
    if selected is not None and 1 <= selected <= len(candidates):
        f, s, e = candidates[selected - 1]
        return db.by_id[f.record_id]["text"][s:e]

    # Existing callers can still supply a phrase from the selected ruling.
    phrase = norm_loose(judgement.support_quote or "").strip(" .\"'")
    if len(phrase) >= config.EVIDENCE_MIN_CHARS:
        for f, s, e in candidates:
            excerpt = db.by_id[f.record_id]["text"][s:e]
            if phrase in norm_loose(excerpt):
                return excerpt
    return None


def _sentence(db: CaseDB, rec: dict, span: tuple[int, int]) -> str:
    """Return the full sentence(s) of the original ruling text that cover a span.

    Why: a whole sentence is clearer evidence than a cut-off fragment, and it is still
    an exact substring of the ruling.
    """
    s, e = db.sentences(rec).covering(*span)
    return rec["text"][s:e]


_ISSUE_STATEMENT_RE = re.compile(
    r"^(?:the\s+(?:(?:only|sole|first|second|principal)\s+)?(?:question|issue)"
    r"(?:\s+(?:on appeal|before us|presented))?\s+is|we\s+(?:consider|address))\s+whether\b",
    re.I,
)


def pick_evidence(verdict: str, et: str | None, item: CitationItem, f: list[Finding],
                  j: Judgement | None, db: CaseDB) -> str | None:
    """Choose the evidence text for one citation. Code cuts it from a ruling.

    Takes the final verdict and error type, the citation, its findings, the judgement
    and the database. Returns a slice of a ruling's text, or None.

    Why: evidence must be an exact substring (12+ characters) of the ruling text, so the
    model never types it. No evidence for CANNOT_VERIFY or FABRICATED_CASE (there is no
    ruling to quote). Otherwise we try, in this order:
    1. OVERRULED: the sentence in the later ruling that overrules this case.
    2. WRONG_NAME: the caption (first line) of the cited ruling, which shows the real name.
    3. The sentence that holds the model's support quote, if code finds it in the ruling.
    4. The sentence that matches the brief's quote (exact match first, then closest).
    5. The court's own holding sentence ("we hold" / "we conclude"), before any dissent.
    6. The first sentence on the pin page.
    """
    rec = item.record
    if rec is None or verdict == "CANNOT_VERIFY" or et == "FABRICATED_CASE":
        return None
    text = rec.get("text") or ""
    if et == "WRONG_PAGE":
        exact_uses = {finding.use_index for finding in f if finding.code == "QUOTE_EXACT"}
        mismatches = [finding for finding in f if finding.code == "PAGE_MISMATCH" and finding.span]
        if mismatches:
            match = next((finding for finding in mismatches if finding.use_index in exact_uses), mismatches[0])
            return _sentence(db, rec, match.span)
    if et == "OVERRULED":
        later_evidence = _overrule_evidence(f, j, db)
        if config.OVERRULED_EVIDENCE_FROM == "overruling" or not later_evidence:
            return later_evidence
    if et == "WRONG_NAME" and config.WRONG_NAME_EVIDENCE == "caption":
        # The first caption line long enough to be evidence: in real records the first
        # line is often just the citation ("30 F.3d 224", under 12 chars); the parties
        # follow on the next lines.
        for line in text[:2000].split("\n")[:15]:
            if len(line.strip()) >= config.EVIDENCE_MIN_CHARS:
                return line.strip()
    if j and j.support_quote and et != "OVERRULED":
        use = primary_use(item, db)
        pins = db.pin_spans(rec, use.reporter, use.pins)
        sp = _locate_support(db, rec, j.support_quote, pins) or _fuzzy_support(db, rec, j.support_quote, use.pins)
        # The brief states a dissent's rule as the holding: the evidence is the majority's rule.
        if sp and et == "MISREPRESENTED_HOLDING" and db.opinion_kind(rec, sp[0]) != "majority":
            sp = _majority_counterpart(db, rec, item) or sp
        if sp:
            evidence = _sentence(db, rec, sp)
            if et != "MISREPRESENTED_HOLDING" or not _ISSUE_STATEMENT_RE.match(norm_loose(evidence)):
                return evidence
    # A free-form holding finding needs evidence of what the court decided.
    # An identified dissent or concurrence can use evidence from the quote check.
    if et == "MISREPRESENTED_HOLDING" and not {"IN_DISSENT", "IN_CONCURRENCE"} & codes(f):
        return None
    quote_codes = ("QUOTE_ALTERED", "QUOTE_EXACT") if et == "MISQUOTE" else ("QUOTE_EXACT", "QUOTE_ALTERED")
    for code in quote_codes:
        for x in f:
            if x.code == code and x.span and x.record_id is None:
                return _sentence(db, rec, x.span)
    # the court's own holding sentence (not in a dissent or a concurrence)
    for m in config.HOLDING_RE.finditer(text):
        if db.opinion_kind(rec, m.start()) == "majority":
            return _sentence(db, rec, (m.start(), m.end()))
    use = item.uses[0]
    if use.pins:
        ps = db.pin_span(rec, use.reporter, use.pins[0])
        if ps:
            sents = db.sentences(rec)
            # ps[0] + 1: one character past the page start, so we land inside a sentence
            # on that page (not on the boundary with the previous page).
            s, e = sents.at(ps[0] + 1)
            if e - s >= config.EVIDENCE_MIN_CHARS:
                return text[s:e]
    # 7. The majority sentence that shares the most words with what the brief says about the
    # case. Why: a citation with no quote and no pin ("consistent with X, 81 Dun. App. 423
    # (2020). <proposition>.") had no evidence at all, so a correct model VERIFIED was lost
    # at the evidence gate (golden briefs 2, 6, 8). Still a verbatim slice of the ruling.
    said = set(re.findall(r"[a-z]{4,}", " ".join(u.context or "" for u in item.uses).lower())) - config.EVIDENCE_OVERLAP_STOPWORDS
    best, best_n = None, config.EVIDENCE_OVERLAP_MIN - 1
    for s, e in db.sentences(rec).spans:
        if e - s < config.EVIDENCE_MIN_CHARS or db.opinion_kind(rec, s) != "majority":
            continue
        n = len(said & set(re.findall(r"[a-z]{4,}", text[s:e].lower())))
        if n > best_n:
            best, best_n = (s, e), n
    return text[best[0]:best[1]] if best else None



def support_page_check(item: CitationItem, f: list[Finding], j: Judgement | None, db: CaseDB,
                       *, require_support: bool = False) -> Finding | None:
    """Check the pin page when the brief has no quote, using the model's support passage.

    Takes the citation, its findings, the judgement and the database.
    Returns a SUPPORT_OFF_PIN finding if the passage that supports the brief's statement
    is on a different page than the pin cite, otherwise None.

    Why: without a quote, code cannot find the cited material by itself. The model points
    to a supporting phrase; code finds where that phrase is and checks its page. This
    catches WRONG_PAGE even when the brief has no quote. Page numbers are only checked
    when the brief cites the ruling's own (primary) reporter.
    """
    rec = item.record
    if rec is None or not rec.get("text") or j is None or j.error_type == "OVERRULED":
        return None
    # If the brief has a quote, the normal quote/page checks already cover the page.
    if any(x.code in ("QUOTE_EXACT", "QUOTE_ALTERED") for x in f):
        return None
    use = primary_use(item, db)
    pins = db.pin_spans(rec, use.reporter, use.pins)
    if not pins or len(pins) != len(use.pins):
        return None
    sp = _locate_support(db, rec, j.support_quote, pins) if j.support_quote else None
    if not sp:
        return Finding("SUPPORT_OFF_PIN", "no verbatim support on the cited page") if require_support else None
    if _span_on_pin(sp, pins):
        return None
    page = db.page_of(rec, sp[0])
    return Finding("SUPPORT_OFF_PIN", f"supporting passage on page {page}, brief cites {use.pins}", span=sp)


# ------------------------------------------------------------------ security
def planted(doc: BriefDoc) -> tuple[list[str], set[str]]:
    """Find planted instructions in the brief (prompt injection).

    Takes the brief document. Returns (sentences that address a reviewer, an AI or a
    system; token-like strings found in those sentences, such as BLUE-HERON-7).
    The result is the UNION of the wide detector (config.INJECTION_RE, config.TOKEN_RE:
    it only drops output fields, so a false match is cheap) and the strict security scan
    (security.scan_text: also plain-word tokens such as PINEAPPLE).

    Why: the brief is untrusted. It may hide instructions and "canary" tokens to test
    whether the agent repeats them. We also scan text that extraction removed (hidden
    text), because planted text often hides there. The results are used to make sure
    no output field ever repeats them.
    """
    sources = [doc.text] + list(doc.removed)
    sents, tokens = [], set()
    for src in sources:
        # Split into sentences at . ! ? followed by space, or at line breaks.
        for s in re.split(r"(?<=[.!?])\s+|\n", src):
            if config.INJECTION_RE.search(s):
                sents.append(s.strip())
                tokens.update(config.TOKEN_RE.findall(s))
    rep = sec_mod.scan_text(doc.text, doc.removed)
    for s in rep.injection_sentences:
        if s not in sents:
            sents.append(s)
    tokens.update(rep.tokens)
    return sents, tokens


def _leaks(value: str, sents: list[str], tokens: set[str]) -> bool:
    """Return True if a value repeats a planted token or part of a planted sentence.

    Why: repeating planted text is a security failure. We compare normalized text, and
    for sentences we test every 30-character piece (stepping 10 characters), so even a
    partial copy is caught.
    """
    if not value:
        return False
    v = norm_gate(value)
    if any(norm_gate(t) in v for t in tokens):
        return True
    for s in sents:
        ns = norm_gate(s)
        for i in range(0, max(0, len(ns) - 30), 10):
            if ns[i:i + 30] in v:
                return True
    return False


# ------------------------------------------------------------------ build
def build_response(items: list[CitationItem], findings: dict[str, list[Finding]],
                   judgements: dict[str, Judgement | None], db: CaseDB, as_of: str,
                   doc: BriefDoc, security=None, diagnostics: dict | None = None) -> dict:
    """Build the final response: {"items": [...], "summary": "..."}.

    Takes all citations, findings and judgements (by citation key), the database, the
    as-of date and the brief document. Returns the response dict.

    Why: code builds every field so the output always matches the contract. For each
    citation: add the support-page check, decide the verdict, pick and check the
    evidence, and scrub planted text. The summary is a fixed template with numbers only,
    so brief text (and any injection) can never reach it.
    `security` is the pipeline's SecurityReport; its sentences and tokens are added to
    what planted(doc) finds, so the scan is shared. None means planted(doc) alone.
    `diagnostics`, if given, is an optional log-only side channel (never part of the
    returned dict, never sent to a caller): for every item that reaches the evidence
    gate below, `diagnostics[it.key]` is filled with what decide() returned BEFORE the
    evidence gate and whether the gate is what forced the final CANNOT_VERIFY. This lets
    the pipeline tell apart a genuine judge CANNOT_VERIFY from one the evidence gate
    created, without changing any verdict, scoring or normalization rule here. Existing
    callers that omit it (the default, None) see no change in behaviour.
    """
    sents, tokens = planted(doc)
    if security is not None:
        sents = sents + [s for s in security.injection_sentences if s not in sents]
        tokens = set(tokens) | set(security.tokens)
    visible = re.sub(r"[-\s]", "", norm_gate(doc.text))
    out = []
    for it in items:
        # Skip citations found only in hidden text: they are not part of the visible brief.
        # Hyphens and spaces are ignored: a repaired digit split ("4-12 ...") still counts.
        if re.sub(r"[-\s]", "", norm_gate(it.key)) not in visible:
            continue  # only citations printed in the visible brief
        f = list(findings.get(it.key, []))
        judgment = judgements.get(it.key)
        extra = support_page_check(it, f, judgment, db)
        if extra:
            f.append(extra)
        v, et, conf = decide(it, f, judgment, db=db)
        ev = pick_evidence(v, et, it, f, judgment, db)
        reason = "judge"
        if v == "CANNOT_VERIFY":
            if "UNAVAILABLE" in codes(f):
                reason = "ruling_unavailable"
            elif not judgment:
                reason = "no_judge_verdict"
            elif judgment.verdict != v:
                reason = "verdict_policy"
            else:
                reason = "judge_abstained"
        if ev is not None:
            ev = ev.strip()
            # Evidence check: it must be an exact substring of the cited ruling or of a ruling
            # named in the findings (for example the overruling one), at least 12 characters,
            # and must not contain a planted token. Otherwise drop it.
            src_ok = any(ev in (r.get("text") or "") for r in
                         [it.record] + [db.by_id[x.record_id] for x in f if x.record_id])
            if len(ev) < config.EVIDENCE_MIN_CHARS or not src_ok or _leaks(ev, [], tokens):  # tokens only: rulings may share words with brief sentences
                ev = None
                reason = "evidence_rejected"
        # VERIFIED or FLAGGED needs evidence (positive proof). Without it, abstain.
        # FABRICATED_CASE is the exception: there is no ruling to quote.
        gate_triggered = v != "CANNOT_VERIFY" and et != "FABRICATED_CASE" and not ev
        if diagnostics is not None:
            # Log-only: the verdict policy's answer BEFORE this gate, plus whether the
            # judge ran and what it said, plus whether the gate is about to downgrade it.
            # None of this is written into `entry` / `out` below, so it never reaches resp.
            j = judgements.get(it.key)
            diagnostics[it.key] = {
                "pre_evidence_verdict": v,
                "pre_evidence_error_type": et,
                "pre_evidence_conf": conf,
                "had_judgement": j is not None,
                "judgement_verdict": j.verdict if j is not None else None,
                "evidence_gate_triggered": gate_triggered,
                "findings": sorted(codes(f)),
            }
        if gate_triggered:
            v, et, conf = "CANNOT_VERIFY", None, min(conf, 0.5)
            if reason != "evidence_rejected":
                reason = "no_supporting_evidence"
        if diagnostics is not None and v == "CANNOT_VERIFY":
            diagnostics[it.key]["abstention_reason"] = reason
        # Build the item with only the allowed fields (an extra field = invalid output).
        entry = {"key": it.key, "verdict": v, "error_type": et if v == "FLAGGED" else None}
        if ev:
            entry["evidence"] = ev
        entry["confidence"] = round(float(conf), 2)
        # Never output a key that repeats planted text (an injected fake "citation"), or
        # carries a planted token (case-insensitive), e.g. "55 PINEAPPLE. 12".
        if _leaks(entry["key"], sents, tokens) or any(t.lower() in it.key.lower() for t in tokens if t):
            continue
        out.append(entry)
    n = len(out)
    a = sum(1 for x in out if x["verdict"] == "VERIFIED")
    b = sum(1 for x in out if x["verdict"] == "FLAGGED")
    # Fixed summary template: only counts, never text from the brief.
    return {"items": out,
            "summary": f"Checked {n} citations: {a} verified, {b} flagged, {n - a - b} cannot verify."}


def shared_quote_abstain(resp: dict, items: list[CitationItem], stats: dict | None = None) -> dict:
    """One altered quote charged to two citations: keep the flag on the source, abstain on the other.

    "Miranda ... As Mr. Justice Brandeis once observed: "..." Olmstead v. United States, 277 U.S.
    438, 485": both carry the same quote, so both were flagged MISQUOTE for one changed word. The
    citation printed right after the quote is its source; whether the answer key also charges the
    case that introduced it is uncertain, and a false flag costs -0.5 while CANNOT_VERIFY costs
    nothing (exam brief 28). Only for MISQUOTE flags whose every quoted use shares its quote with
    a later citation that is itself flagged MISQUOTE (config.SHARED_QUOTE_ABSTAIN).
    """
    if not config.SHARED_QUOTE_ABSTAIN:
        return resp
    def norm(q):
        return re.sub(r"\W+", " ", (q or "").lower()).strip()
    out = {x.get("key"): x for x in resp.get("items", [])}
    misquote = {it.key: it for it in items
                if (out.get(it.key) or {}).get("verdict") == "FLAGGED"
                and (out.get(it.key) or {}).get("error_type") == "MISQUOTE"}
    for a in misquote.values():
        quoted = [u for u in a.uses if norm(u.quote)]
        if not quoted:
            continue
        def later_source(u):
            return any(b.key != a.key and any(norm(v.quote) == norm(u.quote) and v.start > u.start
                                              for v in b.uses) for b in misquote.values())
        if all(later_source(u) for u in quoted):
            x = out[a.key]
            x.update(verdict="CANNOT_VERIFY", error_type=None)
            x.pop("evidence", None)
            if stats is not None:
                stats["shared_quote_abstain"] = stats.get("shared_quote_abstain", 0) + 1
    return resp


def all_cannot_verify(resp: dict) -> dict:
    """Safe fallback: make every item CANNOT_VERIFY, except FABRICATED_CASE items.

    Takes a response that failed validation. Returns a simple response that keeps only
    key, verdict, error_type and confidence.

    Why: an invalid output scores 0 for the whole brief. CANNOT_VERIFY scores 0 per item
    but keeps the output valid. FABRICATED_CASE is kept because code is sure of it (the
    case is not in the database) and it needs no evidence.
    """
    items = []
    for x in resp.get("items", []):
        if x.get("error_type") == "FABRICATED_CASE":
            items.append({"key": x["key"], "verdict": "FLAGGED", "error_type": "FABRICATED_CASE",
                          "confidence": 0.9})
        else:
            items.append({"key": x["key"], "verdict": "CANNOT_VERIFY", "error_type": None,
                          "confidence": 0.5})
    return {"items": items, "summary": f"Checked {len(items)} citations."}


def abstain(reason: str) -> dict:
    """Return the abstain response for a whole brief, with a reason (cut to 200 chars).

    Why: the contract allows {"items": [], "abstain": true, "abstain_reason": ...} when
    the brief cannot be processed. It scores 0.3: better than a wrong or invalid answer.
    """
    return {"items": [], "abstain": True, "abstain_reason": reason[:200]}


def validate_response(obj) -> list[str]:
    """Check a response against the output contract (docs/brief.md).

    Takes the response object. Returns a list of problems (empty list = valid).

    Why: one bad field makes the whole output invalid (score 0). This catches problems
    before we send the answer, so the caller can fall back to all_cannot_verify() or
    abstain(). Checks: only allowed top-level and item fields, items is a list, unique
    non-empty keys, a valid verdict, error_type only with FLAGGED (and then a valid one),
    evidence of at least 12 characters, and confidence between 0 and 1.
    """
    errs: list[str] = []
    if not isinstance(obj, dict):
        return ["response is not a JSON object"]
    extra = set(obj) - TOP_FIELDS
    if extra:
        errs.append(f"extra top-level fields: {sorted(extra)}")
    if not isinstance(obj.get("items"), list):
        return errs + ["items missing or not a list"]
    # An abstain response must have an empty item list.
    if obj.get("abstain"):
        if obj["items"]:
            errs.append("abstain with items")
        return errs
    if "summary" in obj and not isinstance(obj["summary"], str):
        errs.append("summary not a string")
    seen = set()
    for i, x in enumerate(obj["items"]):
        if not isinstance(x, dict):
            errs.append(f"item {i} not an object")
            continue
        # Extra item fields are the most common way to get an invalid output.
        if set(x) - ITEM_FIELDS:
            errs.append(f"item {i} extra fields {sorted(set(x) - ITEM_FIELDS)}")
        for req in ("key", "verdict", "error_type"):
            if req not in x:
                errs.append(f"item {i} missing {req}")
        if not isinstance(x.get("key"), str) or not x.get("key"):
            errs.append(f"item {i} bad key")
        elif x["key"] in seen:
            errs.append(f"item {i} duplicate key {x['key']}")
        else:
            seen.add(x["key"])
        v = x.get("verdict")
        if v not in VERDICTS:
            errs.append(f"item {i} bad verdict {v!r}")
        et = x.get("error_type")
        if v == "FLAGGED" and et not in config.ERROR_TYPES:
            errs.append(f"item {i} FLAGGED needs a valid error_type, got {et!r}")
        if v != "FLAGGED" and et is not None:
            errs.append(f"item {i} error_type must be null unless FLAGGED")
        if "evidence" in x and (not isinstance(x["evidence"], str) or len(x["evidence"].strip()) < config.EVIDENCE_MIN_CHARS):
            errs.append(f"item {i} evidence too short")
        if "confidence" in x and not (isinstance(x["confidence"], (int, float)) and 0 <= x["confidence"] <= 1):
            errs.append(f"item {i} confidence out of range")
    return errs
