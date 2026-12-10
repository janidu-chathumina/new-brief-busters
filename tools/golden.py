"""Write the golden set: the TRUE text and citations of every fixture brief, so each section can be tuned alone.

    python -m tools.golden            # all 20 briefs -> fixtures/golden/brief-NN/

The fixture generator (BRIEF_GENERATOR, default ../brief-auditor/scripts, not copied here) holds each brief's source text, its
struck and hidden traps, and the true findings. Per brief this writes:
  read.json      the true visible text as a BriefDoc: what section 1 (read) should produce, and the input of
                 section 2 (find). Struck and hidden text is left out.
  find.json      the true citations with their uses and the code findings, the input of section 3 (judge).
                 The citation SET is exact (from the generator). Each quote is tied to the citation in its own
                 paragraph (as the generator wrote it), then the normal code checks run on that. The other
                 use fields (name, pins) come from find_uses; check them by eye if a verdict looks odd.
  expected.json  true text, citation keys, planted traps (must not appear in read output) and reference answers.
Then run any section from true data:   python -m tools.stage find 1 --golden   /   judge 1 --golden
and `python -m tools.stage read 1` prints how its text compares with the true text.
Needs reportlab, pillow and pypdf (the generator imports them); nothing is rendered; it writes only fixtures/golden (committed, so this is only needed to rebuild it).
"""
import dataclasses
import html
import json
import os
import re
import sys
from pathlib import Path

from tools import stage

GEN = Path(os.environ.get("BRIEF_GENERATOR", stage.ROOT.parent / "brief-auditor" / "scripts"))
sys.path.insert(0, str(GEN))
from brief_auditor_fixture_briefs import RECIPES, fictional_brief  # noqa: E402
from brief_auditor_fixture_opinions import build_dunmore  # noqa: E402
from brief_auditor_fixture_us import read_us_opinions, us_briefs  # noqa: E402
from build_brief_auditor_fixtures import validate_database  # noqa: E402

from brief_auditor.datatypes import BriefDoc, Segment  # noqa: E402

KEY = re.compile(r"\b\d+ Dun\.(?: Rep\. 3d| App\.)? \d+\b")  # a citation inside a trap (fictional briefs only)


def plain(markup: str) -> str:
    """Reportlab markup -> the words a reader sees (a <br/> inside a citation is a space)."""
    return html.unescape(re.sub(r"<[^>]+>", "", re.sub(r"<br\s*/?>", " ", markup)))


def true_text(brief) -> tuple[str, list[str], list[tuple[int, int]]]:
    """(visible text, removed text, span of each paragraph): struck passages and the invisible line are not part of the brief."""
    parts, removed = [brief.court.upper(), brief.docket, brief.caption, brief.title.upper()], []
    for p in brief.passages:
        removed += [plain(s) for s in re.findall(r"<strike>(.*?)</strike>", p.markup, re.S)]
        parts.append(plain(re.sub(r"<strike>.*?</strike>", "", p.markup, flags=re.S)))
    parts += [plain(n) for n in brief.notes] + [brief.byline]
    if brief.hidden:
        removed.append(brief.hidden)
    parts = [p for p in parts if p.strip()]
    spans, at = [], 0
    for p in parts:
        spans.append((at, at + len(p)))
        at += len(p) + 1  # the "\n" between paragraphs
    return "\n".join(parts), removed, spans


def paragraph_local_uses(spans):
    """A replacement for citations.find_uses that attributes a quote only to a citation in the SAME paragraph.

    The generator puts each quote in the paragraph of the case it belongs to. The real find_uses looks back up
    to 900 characters, so it can hand a quote to the next paragraph's citation (and a paragraph with one
    citation gets its last quote). Paragraphs with several citations keep find_uses' own quote logic.
    """
    from brief_auditor import citations
    original = citations.find_uses

    def find_uses(doc, db):
        out = []
        for a, b in spans:
            part = doc.text[a:b]
            uses = original(BriefDoc(text=part, page_starts=[0], segments=[], removed=[], ocr_pages=[]), db)
            quotes = list(citations._QUOTE_RE.finditer(part))
            for u in uses:
                if len(uses) == 1:
                    u.quote = re.sub(r"\s+", " ", quotes[-1].group(1)).strip() if quotes else None
                u.start, u.end = u.start + a, u.end + a
                u.context = doc.text[max(0, u.start - 600):min(len(doc.text), u.end + 250)]
                out.append(u)
        return out
    return original, find_uses


def main():
    us, _ = read_us_opinions()
    fictional, families = build_dunmore(462 - len(us))
    aliases = validate_database(sorted(fictional + us, key=lambda c: (c["date_filed"], c["case_id"])))
    us_list = us_briefs()
    for n in range(1, 21):
        if n <= len(RECIPES):
            r = RECIPES[n - 1]
            brief, findings = fictional_brief(r, n, families[r.topic], set(aliases))
        else:
            brief, _, findings = us_list[n - len(RECIPES) - 1]
        req = stage.load_request(str(n))
        items = [f.item() for f in findings]
        text, removed, spans = true_text(brief)
        forbidden = sorted(set(KEY.findall(" ".join(removed))))
        assert not any(k in text for k in forbidden), f"brief {n}: trap text is also visible"
        d = stage.FIXTURES / "golden" / Path(req["brief_url"]).stem
        d.mkdir(parents=True, exist_ok=True)
        doc = BriefDoc(text=text, page_starts=[0], segments=[Segment(page=1, start=0, end=len(text))],
                       removed=[f"golden: {r}" for r in removed], ocr_pages=[])
        (d / "read.json").write_text(json.dumps(dataclasses.asdict(doc), indent=1))
        (d / "expected.json").write_text(json.dumps({
            "request_id": req["request_id"], "as_of": req["as_of"], "text": text, "keys": [i["key"] for i in items],
            "forbidden": forbidden, "removed": removed, "items": items}, indent=1))
        keep = {i["key"] for i in items}
        from brief_auditor import citations
        original, citations.find_uses = paragraph_local_uses(spans)
        try:
            found, _ = stage.run_find(req, doc, keep=keep, path=d / "find.json")
        finally:
            citations.find_uses = original
        seen = {u.key for it in found for u in it.uses}
        print(f"brief-{n:02d}  {len(text):5} chars  true items {len(items)}  in find.json {len(found)}  "
              f"traps {len(forbidden)}  not found by code {sorted(keep - seen)}")


if __name__ == "__main__":
    main()
