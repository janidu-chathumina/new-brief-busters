"""Precompute and validate proposition-specific overruling records."""
from __future__ import annotations

import hashlib
import json
import re
from copy import deepcopy

from . import config
from .textnorm import norm_gate

SCOPES = {"full", "partial", "other_grounds", "uncertain"}
_VERSION = 1
_SCOPE_LANGUAGE = re.compile(
    r"\b(?:on the point addressed here|to the extent|in\s*so\s*far as|in part|which (?:treated|required)|"
    r"that holding|on (?:the|this|that) (?:point|issue))\b", re.I
)
_DISPLACED = re.compile(
    r"\b(?:(?:holds?|held) that\s+|(?:required|treated)\s+)(.+?)"
    r"(?:,\s*(?:it\s+)?is (?:hereby |now )?overruled\b|[.!?]?$)", re.I | re.S
)
_PRESERVES = re.compile(
    r"\b(?:we (?:leave|preserve)|remains good law|remains undisturbed|is left undisturbed|"
    r"does not disturb|do not disturb|still applies)\b", re.I
)
_SCOPE_HEADING = re.compile(r"\b(?:rule|holding) concerning (?:the )?(.+?)\s+undisturbed", re.I)
_UNCERTAIN = re.compile(r"\b(?:should be overruled|whether.{0,250}overrul\w*|must be overruled)\b", re.I | re.S)


def excerpt(record: dict, start: int, end: int) -> dict:
    return {"case_id": record["case_id"], "start": start, "end": end, "text": record["text"][start:end]}


def _following(db, record: dict, end: int) -> list[tuple[int, int]]:
    splitter = db.sentences(record)
    next_index = splitter.index_at(end - 1) + 1
    return [(a, b) for a, b in splitter.spans[next_index:next_index + 3]
            if b <= end + config.OVERRULE_CONTEXT_CHARS]


def _rule_under_heading(text: str, heading: str) -> tuple[int, int] | None:
    matches = list(re.finditer(rf"(?im)^\s*{re.escape(heading)}[ \t]*\n[ \t\n]*([^\n]+)", text))
    if len(matches) == 1:
        paragraph = matches[0][1]
        if len(paragraph.split()) >= 7 and re.fullmatch(r"[^.!?]+\.", paragraph):
            return matches[0].span(1)
    return None


_TOPIC_ALIASES = {
    "injuries": "injury", "observed": "observation", "testify": "testimony", "supervisory": "supervisor", "salaries": "salary",
}
_SCOPE_WORDS = set("""that this those which with without during while when whether that holds held
    shows case court rule requirement required applies before after sufficient dispense dispenses
    overruled extent treated need must could should plaintiff patient employee""".split())


def _keywords(text: str) -> set[str]:
    return {_TOPIC_ALIASES.get(word, word.removesuffix("s"))
            for word in re.findall(r"[^\W\d_]{4,}", norm_gate(text))
            if word not in _SCOPE_WORDS}


def _rule_restated_in_older_ruling(db, old: dict, clue: str, previous_rule: str) -> dict | None:
    core = _keywords(clue)
    # Resolve "that requirement" using the requirement stated just before the
    # overruling. Match only when one controlling rule in the older text fits.
    related = _keywords(previous_rule) if "that requirement" in clue.lower() else set()
    if len(core) < 2:
        return None
    matches = []
    text = old.get("text") or ""
    for a, b in db.sentences(old).spans:
        if db.opinion_kind(old, a) != "majority":
            continue
        sentence = text[a:b]
        words = _keywords(sentence)
        if core <= words and (not related or len(related & words) >= 2) and re.search(
                r"\b(?:hold|held|conclude|may|need not|must|shall|is (?:an? |not )|are (?:not )?)\b",
                sentence, re.I):
            matches.append(excerpt(old, a, b))
    return matches[0] if len(matches) == 1 else None


def describe_edge(db, old: dict, later: dict, edge: dict) -> dict:
    """Cut evidence and record the scope shown by the later court."""
    start, end = edge["sentence_start"], edge["sentence_end"]
    sentence = later["text"][start:end]
    scoped = edge["partial"] or bool(_SCOPE_LANGUAGE.search(sentence) or config.OVERRULE_SCOPE_RE.search(sentence))
    uncertain = (edge["weak"] or db.opinion_kind(later, start) != "majority"
                 or bool(_UNCERTAIN.search(sentence) and not re.search(r"\band we agree\b", sentence, re.I)))
    scope = ("other_grounds" if edge["other_grounds"] else "uncertain" if uncertain
             else "partial" if scoped else "full")
    displaced, preserved = [], []
    evidence_end = end
    if scope in {"partial", "other_grounds"}:
        if rule := _DISPLACED.search(sentence):
            a, b = rule.span(1)
            clue = excerpt(later, start + a, start + b)
            displaced.append(clue)
            splitter = db.sentences(later)
            index = splitter.index_at(start)
            previous_rule = ""
            if index > 0:
                pa, pb = splitter.spans[index - 1]
                if not "\n\n" in later["text"][pb:start] and start - pa < config.OVERRULE_CONTEXT_CHARS:
                    previous_rule = later["text"][pa:pb]
                    if "that requirement" in clue["text"].lower():
                        start = pa
            restated = _rule_restated_in_older_ruling(db, old, clue["text"], previous_rule)
            if restated:
                displaced.append(restated)
        following = _following(db, later, end)
        for a, b in following:
            if "\n\n" in later["text"][evidence_end:a]:
                break
            passage = later["text"][a:b]
            evidence_end = b
            if _PRESERVES.search(passage):
                preserved.append(excerpt(later, a, b))
        # Resolve a cross-reference to named sections only when both rulings
        # actually label those sections and state a rule under them.
        if scope == "partial" and "on the point addressed here" in sentence.lower() and following and preserved:
            named = _SCOPE_HEADING.search(preserved[0]["text"])
            previous_text = old.get("text") or ""
            if named and (saved := _rule_under_heading(previous_text, named[1])):
                preserved.append(excerpt(old, *saved))
                heading = re.search(r"(?im)^Opinion of the Court\s*$", later["text"][:start])
                if heading and (changed := _rule_under_heading(previous_text, heading[0].strip())):
                    displaced.append(excerpt(old, *changed))
    return {**edge, "overruled_case_id": old["case_id"], "scope": scope,
            "displaced_rules": displaced, "preserved_rules": preserved,
            "evidence": excerpt(later, start, evidence_end)}


def export_index(db, cases_path) -> dict:
    return {"version": _VERSION, "cases_sha256": hashlib.sha256(cases_path.read_bytes()).hexdigest(),
            "relationships": deepcopy([edge for edges in db.overruled_index.values() for edge in edges])}


def read_index(db, path, cases_path) -> dict:
    """Load reviewed relationships only when their source bytes and offsets agree."""
    document = json.loads(path.read_text(encoding="utf-8"))
    if (document["version"] != _VERSION
            or document["cases_sha256"] != hashlib.sha256(cases_path.read_bytes()).hexdigest()):
        raise ValueError("overruling index version or case database digest does not match")

    def validate_span(span: dict, sources: set[str]):
        record = db.by_id[span["case_id"]]
        a, b = span["start"], span["end"]
        text = record.get("text") or ""
        if (span["case_id"] not in sources or type(a) is not int or type(b) is not int
                or not 0 <= a < b <= len(text) or span["text"] != text[a:b]):
            raise ValueError("overruling evidence does not match its source")

    index = {}
    for edge in document["relationships"]:
        old, later = edge["overruled_case_id"], edge["by_case_id"]
        if (edge["scope"] not in SCOPES or edge["by_date"] != db.by_id[later]["date_filed"]
                or any(type(edge[name]) is not bool for name in ("weak", "partial", "other_grounds"))
                or any(type(edge[name]) is not int for name in ("sentence_start", "sentence_end"))
                or not db.by_id[old]["date_filed"] < edge["by_date"]
                or not edge["evidence"]["start"] <= edge["sentence_start"] < edge["sentence_end"] <= edge["evidence"]["end"]):
            raise ValueError("invalid overruling relationship")
        validate_span(edge["evidence"], {later})
        for span in edge["displaced_rules"] + edge["preserved_rules"]:
            validate_span(span, {old, later})
        index.setdefault(old, []).append(edge)
    for edges in index.values():
        edges.sort(key=lambda edge: (edge["by_date"], edge["by_case_id"], edge["sentence_start"]))
    return index


def matching_rule(edge: dict, propositions: list[str]) -> str | None:
    """A literal rule match is decisive. Topic overlap alone is advisory."""
    normalized = [norm_gate(p).strip(" .,:;\"'") for p in propositions if p]
    matched = set()
    for status in ("displaced", "preserved"):
        for entry in edge[f"{status}_rules"]:
            rule = norm_gate(entry["text"]).strip(" .,:;\"'")
            if len(rule.split()) >= 3 and any(re.search(rf"(?<!\w){re.escape(rule)}(?!\w)", p) for p in normalized):
                matched.add(status)
    return next(iter(matched)) if len(matched) == 1 else None
