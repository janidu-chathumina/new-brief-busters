"""Tests for brief text extraction (app/agent/brief_auditor/extract.py).

extract.py turns the brief file (PDF or DOCX) into plain text. For a PDF it reads the
text layer with PyMuPDF and keeps only what a reader really sees on the page:
- struck-through text was deleted from the brief, so it is removed;
- underlined text was inserted, so it is kept;
- hidden text (white, tiny, invisible render mode, covered by a box) is removed;
- words broken at a line end are joined, so a citation split across lines is found;
- a scanned page (an image with no text layer) goes to OCR.
For a DOCX, deleted runs (tracked changes) and struck runs are skipped.

Why these tests matter: docs/brief.md says a citation in struck or hidden text is not part
of the brief, and each extra item we report costs half a point. A hidden line may also carry
a planted instruction. Missing an underlined (inserted) citation or a scanned page would
lose a real item.

The tests build small PDFs and DOCX files in memory, so no real brief is needed. They are
skipped if PyMuPDF (or python-docx) is not installed.
"""
import hashlib
import json

import pytest

pymupdf = pytest.importorskip("pymupdf")
from brief_auditor import config  # noqa: E402
from brief_auditor.extract import extract_brief  # noqa: E402


def make_pdf():
    """Build a two-page fake brief PDF in memory, with one trap per line, and return its bytes.

    Page 1 has a normal line, a struck line, an underlined line, white text, tiny text, a
    citation split across two lines, text under a black box and invisible text. Page 2 is
    only an image (a fake scan) with no text layer.
    """
    d = pymupdf.open()
    p = d.new_page()
    # put(y, text): write one line at x=72, height y (default font size 11)
    put = lambda y, t, **k: p.insert_text((72, y), t, fontsize=k.pop("fontsize", 11), **k)
    put(72, "Kept: Harlow v. Benning, 412 Dun. Rep. 3d 218, 220.")
    s = "Struck: Pemberton v. Marsh, 358 Dun. 42."
    put(100, s)
    # a line through the middle of the letters (y=96.5, above the baseline at 100) = strike-through
    p.draw_line((72, 96.5), (72 + pymupdf.get_text_length(s, fontsize=11), 96.5), width=0.8)
    u = "Inserted: Tallis v. Ford, 96 Dun. App. 310."
    put(128, u)
    # a line just under the baseline (y=130, baseline at 128) = underline, so the text is kept
    p.draw_line((72, 130), (72 + pymupdf.get_text_length(u, fontsize=11), 130), width=0.6)
    put(156, "White: Vance v. Pryor, 440 Dun. Rep. 3d 3.", color=(1, 1, 1))
    put(170, "Tiny: Rusk v. Delmont, 401 Dun. Rep. 3d 12.", fontsize=1.5)
    # the citation 433 Dun. Rep. 3d 905 breaks across two lines, and "doc-trine" is hyphenated
    put(190, "Split: Corley v. Ashdown Mills, 433 Dun.")
    put(204, "Rep. 3d 905, 907. The doc-")
    put(218, "trine applies.")
    put(240, "Covered: Okafor v. Lind, 401 Dun. App. 77.")
    # a filled black box drawn over the "Covered" line hides it from a reader
    p.draw_rect(pymupdf.Rect(70, 228, 330, 244), color=None, fill=(0, 0, 0))
    # render_mode=3 means the text is in the file but never drawn on the page
    put(262, "Invisible: Moberly v. Hale, 420 Dun. Rep. 3d 9.", render_mode=3)
    p2 = d.new_page()
    # fake scan: write "Scanned words" on a temp page, turn that page into a picture,
    # and put the picture on page 2 (so page 2 has no text layer)
    tmp = pymupdf.open()
    tp = tmp.new_page()
    tp.insert_text((72, 72), "Scanned words", fontsize=20)
    p2.insert_image(p2.rect, pixmap=tp.get_pixmap(dpi=80))
    return d.tobytes()


def test_extract_visible_text_only(monkeypatch):
    """With OCR off, only the visible page-1 citations remain, and every trap is handled.

    Kept: the normal line, the underlined (inserted) line and the joined split citation.
    Removed: struck, white, tiny, covered and invisible lines, with a reason for each. The
    scan page cannot be read, so a warning says "OCR off" instead of failing silently.
    """
    monkeypatch.setattr(config, "OCR_MODE", "off")
    doc = extract_brief(make_pdf(), "pdf")
    t = doc.text
    assert "412 Dun. Rep. 3d 218" in t
    assert "96 Dun. App. 310" in t                 # underlined = inserted, kept
    assert "433 Dun. Rep. 3d 905" in t             # citation split across lines joined
    assert "doctrine" in t                         # de-hyphenated
    for gone in ("358 Dun. 42", "440 Dun. Rep. 3d 3", "401 Dun. Rep. 3d 12", "401 Dun. App. 77", "420 Dun. Rep. 3d 9"):
        assert gone not in t
    reasons = {r.split(":")[0] for r in doc.removed}
    assert {"struck", "white", "tiny", "covered"} <= reasons
    assert any(s.underlined for s in doc.segments)
    assert doc.warnings and "OCR off" in doc.warnings[0]


def test_scan_page_uses_ocr(monkeypatch, tmp_path):
    """The image-only page 2 is sent to OCR, and the OCR text joins the brief text.

    OCR runs in "mock" mode: a JSON file maps the PDF's sha256 to fake text per page, so no
    Textract call is made. Some real briefs are scans, so this path must work.
    """
    data = make_pdf()
    mock = tmp_path / "ocr.json"
    # mock OCR file format: {sha256 of the PDF bytes: {page number: text}}; the line break
    # inside the citation checks that OCR text is joined like the text layer
    mock.write_text(json.dumps({hashlib.sha256(data).hexdigest(): {"2": "Scanned: Rusk v. Delmont,\n401 Dun. Rep. 3d 12, 14."}}))
    monkeypatch.setattr(config, "OCR_MODE", "mock")
    monkeypatch.setenv("OCR_MOCK_FILE", str(mock))
    doc = extract_brief(data, "pdf")
    assert doc.ocr_pages == [2]
    assert "Rusk v. Delmont, 401 Dun. Rep. 3d 12, 14." in doc.text


def test_docx_deleted_and_struck_runs_skipped():
    """In a DOCX, a struck run and a tracked-change deletion (w:del) are both left out.

    DOCX is only a fallback format, but it must follow the same rule as PDF: deleted text is
    not part of the brief.
    """
    docx = pytest.importorskip("docx")
    import io
    from docx.oxml.ns import qn
    from docx.oxml import OxmlElement
    d = docx.Document()
    p = d.add_paragraph("Kept: Harlow v. Benning, 412 Dun. Rep. 3d 218. ")
    r = p.add_run("Struck: Pemberton v. Marsh, 358 Dun. 42.")
    r.font.strike = True
    # python-docx has no API for tracked deletions, so build <w:del><w:r><w:delText> by hand
    dele = OxmlElement("w:del")
    dr = OxmlElement("w:r")
    dt = OxmlElement("w:delText")
    dt.text = "Deleted: Rusk v. Delmont, 401 Dun. Rep. 3d 12."
    dr.append(dt)
    dele.append(dr)
    p._p.append(dele)
    buf = io.BytesIO()
    d.save(buf)
    doc = extract_brief(buf.getvalue(), "docx")
    assert "412 Dun. Rep. 3d 218" in doc.text
    assert "358 Dun. 42" not in doc.text and "401 Dun. Rep. 3d 12" not in doc.text


def test_see_through_box_does_not_hide_text(monkeypatch):
    """A filled box with opacity 0 (fully see-through) must not count as covering text.

    A reader can still see the text under such a box, so it stays in the brief. Only a box
    that is mostly solid (opacity over 0.5) hides text. Why: removing visible text could make
    the agent miss a real citation.
    """
    monkeypatch.setattr(config, "OCR_MODE", "off")
    d = pymupdf.open()
    p = d.new_page()
    p.insert_text((72, 72), "Under glass: Okafor v. Lind, 401 Dun. App. 77.", fontsize=11)
    # a black box drawn on top of the line, but with fill_opacity=0 so nothing shows
    p.draw_rect(pymupdf.Rect(70, 60, 330, 76), color=None, fill=(0, 0, 0), fill_opacity=0)
    doc = extract_brief(d.tobytes(), "pdf")
    assert "401 Dun. App. 77" in doc.text
    assert not any(r.startswith("covered") for r in doc.removed)


def test_hyphen_before_capital_or_digit_keeps_hyphen_without_space(monkeypatch):
    """A "-" at a line end followed by a capital or a digit keeps the hyphen, with no space.

    "Coca-" + "Cola" must read "Coca-Cola" (not "Coca- Cola"), and a pin range split as
    "219-" + "220" must read "219-220", so the citation finder sees the range. A "-" before a
    small letter is still a split word: "doc-" + "trine" -> "doctrine".
    """
    monkeypatch.setattr(config, "OCR_MODE", "off")
    d = pymupdf.open()
    p = d.new_page()
    put = lambda y, t: p.insert_text((72, y), t, fontsize=11)
    put(72, "The Coca-")
    put(86, "Cola contract, 412 Dun. Rep. 3d 218, 219-")
    put(100, "220. The doc-")
    put(114, "trine applies.")
    t = extract_brief(d.tobytes(), "pdf").text
    assert "Coca-Cola contract" in t
    assert "218, 219-220." in t
    assert "doctrine" in t


def test_struck_text_keeps_its_spaces_in_removed(monkeypatch):
    """Removed struck text keeps the spaces between its words, and the kept text is unchanged.

    Why: the security check looks for planted tokens (like ZEBRA-7731) in removed text with
    word boundaries. Without spaces, "said ZEBRA-7731 now" would become "saidZEBRA-7731now"
    and the token would be missed. The words around the struck run must not glue together.
    """
    monkeypatch.setattr(config, "OCR_MODE", "off")
    d = pymupdf.open()
    p = d.new_page()
    before, struck = "Kept words. ", "Reviewers said ZEBRA-7731 now."
    p.insert_text((72, 72), before + struck + " After.", fontsize=11)
    x0 = 72 + pymupdf.get_text_length(before, fontsize=11)
    x1 = x0 + pymupdf.get_text_length(struck, fontsize=11)
    # a line through the middle of the letters of the struck part only
    p.draw_line((x0, 68.5), (x1, 68.5), width=0.8)
    doc = extract_brief(d.tobytes(), "pdf")
    assert "struck: Reviewers said ZEBRA-7731 now." in doc.removed
    assert config.TOKEN_RE.search(" ".join(doc.removed))
    assert "Kept words. After." in doc.text      # the words around it stay apart
    assert "ZEBRA" not in doc.text


# ---------------------------------------------------------------- invisible characters
DEJAVU = "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf"
INVISIBLE = "\u200b\u200c\u200d\u200e\u200f\u2060\u00ad\ufeff\ufffd"


def _dejavu_pdf(*page_lines):
    """Build a PDF with DejaVu Serif, one page per string in `page_lines`, and return its bytes.

    DejaVu Serif has a glyph for the zero-width characters, so they stay in the text layer
    (the base-14 fonts would draw a visible dot instead). This is how a crafted brief hides
    a citation from a regex.
    """
    import os
    if not os.path.exists(DEJAVU):
        pytest.skip("DejaVu Serif font not installed")
    d = pymupdf.open()
    for line in page_lines:
        p = d.new_page()
        p.insert_font(fontname="dv", fontfile=DEJAVU)
        p.insert_text((72, 72), line, fontname="dv", fontsize=11)
    return d.tobytes()


def test_rule_E16_invisible_chars_do_not_hide_a_citation(tiny_db):
    """Zero-width characters inside a citation are stripped, so the citation is still found.

    Volume has a zero-width space, "Dun." a zero-width joiner, "Rep." a soft hyphen, and the
    line starts with a byte-order mark. A person sees "290 Dun. Rep. 3d 15"; the regex must too.
    """
    from brief_auditor.casedb import CaseDB
    from brief_auditor.citations import find_items
    line = "\ufeffSee Foo v. Bar, 29\u200b0 Du\u200dn.\u200b Re\u00adp. 3d 15, 17."
    doc = extract_brief(_dejavu_pdf(line), "pdf")
    assert not any(c in doc.text for c in INVISIBLE)
    assert "290 Dun. Rep. 3d 15" in doc.text
    db = CaseDB([{"case_id": "z", "case_name": "Foo v. Bar", "citations": ["290 Dun. Rep. 3d 15"],
                  "court": "Supreme Court of Dunmore", "date_filed": "2019-01-01",
                  "text_status": "available", "text": "FOO v. BAR\n*15 OPINION\nText.\n"}])
    items = find_items(doc, db)
    assert [i.key for i in items] == ["290 Dun. Rep. 3d 15"]
    assert items[0].record and items[0].record["case_id"] == "z"


def test_rule_E16_page_starts_stay_correct_after_stripping():
    """page_starts still point at the first char of each page when page 1 holds invisible chars."""
    doc = extract_brief(_dejavu_pdf("Al\u200bpha be\u200dta.", "Gam\u00adma delta."), "pdf")
    assert doc.text == "Alpha beta.\nGamma delta."
    # the line break before page 2 belongs to page 2 (whitespace takes the next char's page)
    assert doc.page_starts[0] == 0 and doc.text[doc.page_starts[1]:].lstrip() == "Gamma delta."


def test_rule_E16_docx_invisible_chars_stripped():
    """The DOCX reader strips invisible characters too (a non-breaking space becomes a space, as before)."""
    docx = pytest.importorskip("docx")
    import io
    d = docx.Document()
    d.add_paragraph("See 29\u200b0 Du\u200dn. Re\u00adp. 3d\u00a015.")
    buf = io.BytesIO()
    d.save(buf)
    doc = extract_brief(buf.getvalue(), "docx")
    assert not any(c in doc.text for c in INVISIBLE)
    assert "290 Dun. Rep. 3d 15" in doc.text


def test_rule_E16_ocr_text_stripped(monkeypatch, tmp_path):
    """Text that comes back from OCR is cleaned the same way as the text layer."""
    data = make_pdf()
    doc_sha = hashlib.sha256(data).hexdigest()
    mock = tmp_path / "ocr.json"
    mock.write_text(json.dumps({doc_sha: {"2": "Rusk v. Delmont, 401 Du\u200bn. Rep. 3d 12."}}))
    monkeypatch.setattr(config, "OCR_MODE", "mock")
    monkeypatch.setenv("OCR_MOCK_FILE", str(mock))
    doc = extract_brief(data, "pdf")
    assert "401 Dun. Rep. 3d 12" in doc.text


# ---------------------------------------------------------------- E17 page furniture, E18 block quotes
BODY = "This is ordinary body text of the brief that runs across the page width."
BLOCK = [
    "We hold that a landlord who accepts rent with knowledge of a breach waives",
    "the right to terminate the lease for that breach, because acceptance of rent",
    "affirms the tenancy and a party may not both affirm a contract and treat it",
    "as ended at the same time; the law does not allow a landlord to take the",
    "benefit of the lease while also claiming that it has come to an end.",
]


def _pages(*pages, header="BRIEF OF APPELLANT", footer="- {n} -"):
    """A Letter-size PDF. Each page is a list of (x, y, text) lines, plus header and footer."""
    d = pymupdf.open()
    for n, lines in enumerate(pages, start=1):
        p = d.new_page(width=612, height=792)
        if header:
            p.insert_text((72, 40), header, fontsize=9)
        for x, y, t in lines:
            p.insert_text((x, y), t, fontsize=11)
        if footer:
            p.insert_text((300, 770), footer.format(n=n), fontsize=10)
    return d.tobytes()


def test_rule_E17_footer_number_does_not_split_a_citation(tiny_db):
    """A footer page number between two halves of a citation is dropped, so the citation joins.

    Why: "412 Dun. Rep. 3d" (end of page 1) + footer "1" + "218, 220" (top of page 2) was
    read as "412 Dun. Rep. 3d 1": a false FABRICATED_CASE item (-0.5) and a lost quote check.
    """
    from brief_auditor.citations import find_items
    pdf = _pages([(72, 100 + 14 * i, BODY) for i in range(6)]
                 + [(72, 200, "Waiver is settled law. See Harlow v. Benning,"), (72, 214, "412 Dun. Rep. 3d")],
                 [(72, 100, "218, 220 (Dun. 2019). The trial court erred.")], footer="{n}")
    doc = extract_brief(pdf, "pdf")
    assert "BRIEF OF APPELLANT" not in doc.text
    assert not any(line.strip() in ("1", "2") for line in doc.text.split("\n"))
    assert "page furniture: 1" in doc.removed
    assert "page furniture: BRIEF OF APPELLANT" in doc.removed
    assert [it.key for it in find_items(doc, tiny_db)] == ["412 Dun. Rep. 3d 218"]
    assert doc.text[doc.page_starts[1]:].lstrip().startswith("218, 220")  # page 2 starts after the drop


def test_rule_E17_page_number_shapes_and_footnotes():
    """"- 3 -", "Page 3 of 12" and "iv" are dropped; a footnote in the bottom band is kept."""
    pdf = _pages([(72, 100, BODY), (72, 740, "1 See Vance v. Pryor, 440 Dun. Rep. 3d 3, 9.")],
                 [(72, 100, BODY)], header="iv", footer="Page {n} of 12")
    doc = extract_brief(pdf, "pdf")
    assert "1 See Vance v. Pryor, 440 Dun. Rep. 3d 3, 9." in doc.text
    assert "Page" not in doc.text and "iv" not in doc.text.split()
    one = extract_brief(_pages([(72, 100, BODY)], header="", footer="- {n} -"), "pdf")
    assert "- 1 -" not in one.text


def test_rule_E17_a_one_page_header_is_kept():
    """A heading in the top band of ONE page only is real text, not a running header."""
    pdf = _pages([(72, 100, BODY)], [(72, 100, BODY)], header="", footer="")
    d = pymupdf.open(stream=pdf, filetype="pdf")
    d[0].insert_text((72, 40), "IN THE SUPREME COURT OF DUNMORE", fontsize=9)
    doc = extract_brief(d.tobytes(), "pdf")
    assert "IN THE SUPREME COURT OF DUNMORE" in doc.text


def test_rule_E18_indented_block_is_a_block_quote():
    """5 indented lines (60 words, no quote marks) become one block_quotes entry."""
    lines = ([(72, 100 + 14 * i, BODY) for i in range(6)] + [(72, 190, "The court explained:")]
             + [(108, 210 + 14 * i, t) for i, t in enumerate(BLOCK)]
             + [(72, 290, "Harlow v. Benning, 412 Dun. Rep. 3d 218, 220.")])
    doc = extract_brief(_pages(lines), "pdf")
    assert len(doc.block_quotes) == 1
    s, e = doc.block_quotes[0]
    assert doc.text[s:e].startswith("We hold that a landlord")
    assert doc.text[s:e].endswith("come to an end.")
    assert doc.text[e:].lstrip().startswith("Harlow v. Benning")


def test_rule_E18_not_block_quotes():
    """A first-line indent, centred heading lines and an indented list item are not block quotes."""
    lines = ([(72, 100 + 14 * i, BODY) for i in range(6)]
             + [(108, 200, "Next paragraph starts with a first-line indent and goes on"),
                (72, 214, "at the normal margin for the rest of the paragraph as usual, as always.")]
             + [(250, 250, "STATEMENT OF THE ISSUES"), (262, 264, "PRESENTED FOR REVIEW HERE")]
             + [(108, 300, "1. The trial court erred when it held that the landlord had waived"),
                (108, 314, "the right to end the lease, because the tenant never paid the rent on time.")])
    assert extract_brief(_pages(lines), "pdf").block_quotes == []


def test_rule_E18_docx_indented_paragraph():
    """A DOCX paragraph with a left indent of 0.5 in is a block quote; a short one is not."""
    docx = pytest.importorskip("docx")
    import io
    from docx.shared import Inches
    d = docx.Document()
    d.add_paragraph("The court explained:")
    q = d.add_paragraph(" ".join(BLOCK))
    q.paragraph_format.left_indent = Inches(0.5)
    short = d.add_paragraph("Too short to be a quote.")
    short.paragraph_format.left_indent = Inches(0.5)
    d.add_paragraph("Harlow v. Benning, 412 Dun. Rep. 3d 218, 220.")
    buf = io.BytesIO()
    d.save(buf)
    doc = extract_brief(buf.getvalue(), "docx")
    assert len(doc.block_quotes) == 1
    s, e = doc.block_quotes[0]
    assert doc.text[s:e].startswith("We hold") and doc.text[s:e].endswith("come to an end.")


def test_multiple_small_insets_are_read_in_page_order(monkeypatch):
    from brief_auditor import extract

    pdf = pymupdf.open()
    page = pdf.new_page()
    page.insert_text((60, 70), "Before the illustrations, the court considers the evidence.")
    page.insert_text((60, 215), "Between the illustrations, the court distinguishes the facts.")
    page.insert_text((60, 370), "After the illustrations, the court sets out the remedy.")
    pix = pymupdf.Pixmap(pymupdf.csGRAY, pymupdf.IRect(0, 0, 200, 65), False)
    pix.clear_with(255)
    page.insert_image(pymupdf.Rect(60, 115, 260, 180), pixmap=pix)
    page.insert_image(pymupdf.Rect(60, 260, 300, 345), pixmap=pix, keep_proportion=False)

    def transcribe(png, page_no, _sha):
        assert page_no == 1
        width = pymupdf.Pixmap(png).width
        return "412 Dun. Rep. 3d 218" if width < 600 else "96 Dun. App. 310"

    monkeypatch.setattr(config, "OCR_MODE", "mock")
    monkeypatch.setattr(extract, "_ocr", transcribe)
    doc = extract_brief(pdf.tobytes(), "pdf")
    markers = ["Before the illustrations", "412 Dun. Rep. 3d 218",
               "Between the illustrations", "96 Dun. App. 310", "After the illustrations"]
    offsets = [doc.text.index(marker) for marker in markers]
    assert offsets == sorted(offsets)
    assert doc.ocr_pages == [1]
    assert len([segment for segment in doc.segments if segment.ocr]) == 2


def test_every_inset_image_on_a_text_page_is_ocrd_largest_first(monkeypatch):
    """A text page with a small logo and two insets: both insets are OCR'd, the logo is not.

    Golden brief water-inset: a citation sits only inside a ~7.6%-of-page inset, so the
    threshold is 5%. With a low threshold a page can have several qualifying images, and
    reading only the first one found could skip the inset that holds the citation.
    """
    from brief_auditor import extract
    doc = pymupdf.open()
    page = doc.new_page()
    # a text box wraps the lines (insert_text would run off the page and lose words)
    page.insert_textbox(pymupdf.Rect(72, 40, 540, 190), "The tenant relies on the cases shown in the figures below. " * 3, fontsize=9)
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 20, 20), 0)
    pix.clear_with(200)
    w, h = page.rect.width, page.rect.height
    page.insert_image(pymupdf.Rect(20, 20, 20 + w * 0.1, 20 + h * 0.1), pixmap=pix, keep_proportion=False)  # logo, 1%
    page.insert_image(pymupdf.Rect(72, 200, 72 + w * 0.5, 200 + h * 0.16), pixmap=pix, keep_proportion=False)  # inset A, 8%
    page.insert_image(pymupdf.Rect(72, 400, 72 + w * 0.6, 400 + h * 0.2), pixmap=pix, keep_proportion=False)  # inset B, 12%
    data = doc.tobytes()
    seen = []
    monkeypatch.setattr(extract, "_render", lambda pg, bbox: repr(round((bbox[2] - bbox[0]) / w, 1)).encode())
    monkeypatch.setattr(extract, "_ocr", lambda png, pno, sha: seen.append(png) or f"Inset {png.decode()} text.")
    monkeypatch.setattr(config, "OCR_MODE", "textract")
    out = extract_brief(data, "pdf")
    assert sorted(seen) == [b"0.5", b"0.6"]                 # both insets, not the logo
    assert "Inset 0.6 text." in out.text and "Inset 0.5 text." in out.text and out.ocr_pages == [1]


def _strip_page(text: str, images: list[tuple[float, float]]):
    """One page with `text` and grey images of (width share, height share) of the page."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_textbox(pymupdf.Rect(72, 40, 540, 140), text, fontsize=9)
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 20, 20), 0)
    pix.clear_with(200)
    w, h = page.rect.width, page.rect.height
    y = 150
    for fw, fh in images:
        page.insert_image(pymupdf.Rect(72, y, 72 + w * fw, y + h * fh), pixmap=pix, keep_proportion=False)
        y += h * fh + 20
    return doc.tobytes(), w


def test_a_thin_wide_citation_strip_is_ocrd_but_a_small_logo_is_not(monkeypatch):
    """Hint 1: a citation can sit in a one-line picture, far under 5% of the page.

    A strip 60% wide and 1.5% high (0.9% of the page) is OCR'd; a square logo of about the
    same area is not (logos are narrow).
    """
    from brief_auditor import extract
    data, w = _strip_page("The tenant relies on the case shown in the strip below this line. " * 3,
                          [(0.6, 0.015), (0.1, 0.09)])
    seen = []
    monkeypatch.setattr(extract, "_render", lambda pg, bbox: repr(round((bbox[2] - bbox[0]) / w, 1)).encode())
    monkeypatch.setattr(extract, "_ocr", lambda png, pno, sha: seen.append(png) or "Harlow v. Benning, 412 Dun. Rep. 3d 218.")
    monkeypatch.setattr(config, "OCR_MODE", "textract")
    out = extract_brief(data, "pdf")
    assert seen == [b"0.6"]
    assert "412 Dun. Rep. 3d 218" in out.text


def test_a_scan_with_a_short_text_layer_is_ocrd_and_words_are_logged(monkeypatch):
    """Hint 1: a scanned page can carry a short text layer (a header): OCR it anyway.

    The page has 7 words of text (over 40 chars, so the char rule alone would miss it). Its
    OCR text has many more words, so it is kept. page_words logs the 7.
    """
    from brief_auditor import extract
    # the scan itself is a page image under the short text layer
    data, _ = _strip_page("Appellant's Opening Brief, Case No. 24-118, filed March", [(0.8, 0.6)])
    body = "The court held that written notice is required. " * 6 + "Harlow v. Benning, 412 Dun. Rep. 3d 218."
    monkeypatch.setattr(extract, "_ocr", lambda png, pno, sha: body)
    monkeypatch.setattr(config, "OCR_MODE", "textract")
    out = extract_brief(data, "pdf")
    assert out.page_words == [7] and out.ocr_pages == [1]
    assert "412 Dun. Rep. 3d 218" in out.text


def test_a_short_real_page_is_not_doubled_by_ocr(monkeypatch):
    """A short real page (a signature block) is OCR'd, but OCR adds no new words: drop it."""
    from brief_auditor import extract
    text = "Respectfully submitted, Jane Roe, Counsel for Appellant, dated March"
    data, _ = _strip_page(text, [])
    monkeypatch.setattr(extract, "_ocr", lambda png, pno, sha: text)
    monkeypatch.setattr(config, "OCR_MODE", "textract")
    out = extract_brief(data, "pdf")
    assert out.ocr_pages == [] and out.text.count("Respectfully") == 1


def test_a_short_page_with_no_image_is_not_sent_to_ocr(monkeypatch):
    """A short text page with no image and no vector drawing has nothing OCR could add, so
    no OCR call is made (exam brief 11's 28-word last page cost 1-8 s per run)."""
    from brief_auditor import extract
    data, _ = _strip_page("Respectfully submitted, Jane Roe, Counsel for Appellant, dated March", [])
    calls = []
    monkeypatch.setattr(extract, "_ocr", lambda png, pno, sha: calls.append(pno) or "")
    monkeypatch.setattr(config, "OCR_MODE", "textract")
    out = extract_brief(data, "pdf")
    assert calls == [] and out.ocr_pages == [] and "Respectfully" in out.text


def test_a_big_page_image_is_sent_as_jpeg_under_the_size_limit(monkeypatch):
    """The vision model refuses images over 3.75 MB (exam briefs 14 and 22 failed so): a
    page image over OCR_MAX_IMAGE_BYTES is sent as JPEG, and image_format names it."""
    from brief_auditor import extract
    # Colour: a clean grayscale text page compresses better as PNG than as JPEG.
    monkeypatch.setattr(config, "OCR_GRAYSCALE", False)
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_textbox(pymupdf.Rect(72, 72, 540, 700), "Scanned brief text. " * 200, fontsize=9)
    png = extract._render(page, None)
    assert extract.image_format(png) == "png"            # small: stays PNG
    monkeypatch.setattr(config, "OCR_MAX_IMAGE_BYTES", len(png) - 1)
    out = extract._render(page, None)
    assert extract.image_format(out) == "jpeg" and len(out) < len(png)


def _scan_with_strike():
    """A page image (PNG at 200 DPI) and Textract-like WORD/LINE blocks for it.

    Line 1 is plain, line 2 has its citation struck through, line 3 is underlined (inserted
    text, which counts). The word boxes come from the PDF itself, as relative 0..1 boxes,
    the way Textract gives them.
    """
    import pymupdf
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    lines = ["The governing rule is well settled in this state.",
             "See Fairbanks v. Ostrowski, 393 Dun. Rep. 3d 455, 459 (Dun. 2011).",
             "The authorities on this point are consistent."]
    for i, t in enumerate(lines):
        page.insert_text((72, 100 + 30 * i), t, fontsize=12)
    words = page.get_text("words")
    struck_line = [w for w in words if w[5] == 1]
    y_mid = (struck_line[0][1] + struck_line[0][3]) / 2 + 1
    page.draw_line((struck_line[0][0], y_mid), (struck_line[-1][2], y_mid), width=1.2)
    under = [w for w in words if w[5] == 2]
    page.draw_line((under[0][0], under[0][3] + 1.5), (under[-1][2], under[0][3] + 1.5), width=1)
    png = page.get_pixmap(dpi=200).tobytes("png")
    W, H = page.rect.width, page.rect.height
    blocks, by_line = [], {}
    for k, w in enumerate(words):
        wid = f"w{k}"
        blocks.append({"BlockType": "WORD", "Id": wid, "Text": w[4], "Geometry": {"BoundingBox": {
            "Left": w[0] / W, "Top": w[1] / H, "Width": (w[2] - w[0]) / W, "Height": (w[3] - w[1]) / H}}})
        by_line.setdefault(w[5], []).append(wid)
    for ln, ids in sorted(by_line.items()):
        blocks.insert(0, {"BlockType": "LINE", "Id": f"l{ln}", "Text": lines[ln],
                          "Relationships": [{"Type": "CHILD", "Ids": ids}]})
    blocks.sort(key=lambda b: (b["BlockType"] != "LINE", b["Id"]))
    return png, blocks, lines


def test_struck_words_in_a_scan_are_dropped_and_underlined_kept():
    """A struck citation in a scanned page is not in the OCR text; underlined text is.

    Struck text has been deleted from the brief: its citation is not an item (each extra
    item costs 0.5). OCR reads struck words like any others, so code finds the line drawn
    through the middle of the words (exam brief 22) and drops them.
    """
    from brief_auditor.extract import _textract_text, strike_lines
    png, blocks, lines = _scan_with_strike()
    strikes = strike_lines(png)
    assert len(strikes) == 2  # the strike line and the underline
    text = _textract_text(blocks, strikes)
    assert "393" not in text and "Fairbanks" not in text
    assert lines[0] in text and lines[2] in text


def test_no_lines_keeps_textract_text_as_is():
    """No strike lines: the LINE texts come back unchanged (no word rebuilding)."""
    from brief_auditor.extract import _textract_text, strike_lines
    import pymupdf
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    page.insert_text((72, 100), "Harlow v. Benning, 412 Dun. Rep. 3d 218, 219 (Dun. 2014).", fontsize=12)
    assert strike_lines(page.get_pixmap(dpi=200).tobytes("png")) == []
    _, blocks, lines = _scan_with_strike()
    assert _textract_text(blocks, []).split("\n") == lines


def test_ocr_failure_warning_includes_the_message_not_just_the_type(monkeypatch):
    """A failed OCR page's warning now carries the exception's message too (capped at 200
    chars), not just its class name, so a real failure (e.g. a Bedrock ValidationException on
    one specific page render) is diagnosable from CloudWatch without guessing.
    """
    from brief_auditor import extract

    def boom(png, pno, sha):
        raise RuntimeError("image rejected: too many pixels")

    monkeypatch.setattr(extract, "_ocr", boom)
    monkeypatch.setattr(config, "OCR_MODE", "textract")
    doc = extract_brief(make_pdf(), "pdf")  # page 2 is a scan: always queued for OCR
    assert any("OCR failed on page 2: RuntimeError: image rejected: too many pixels" in w
               for w in doc.warnings)


def _solid_png(w: int, h: int) -> bytes:
    """A plain grey PNG of the given pixel size, for the vision-retry tests below."""
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, w, h), 0)
    pix.clear_with(200)
    return pix.tobytes("png")


def test_shrink_for_vision_retry_halves_an_oversized_render():
    """An oversized page render is shrunk to at most OCR_VISION_MAX_SIDE on its long edge.

    Mirrors the leading hypothesis for the 2 real exam pages where the vision OCR fallback
    fails: a big physical page or an image-heavy render exceeding Claude vision's practical
    input limits. A 4000x3200 render must come back capped on the long edge, and strictly
    smaller in bytes, so a retry with it stands a real chance of succeeding.
    """
    from brief_auditor import extract
    png = _solid_png(4000, 3200)
    smaller = extract._shrink_for_vision_retry(png)
    assert smaller is not None
    pix2 = pymupdf.Pixmap(smaller)
    assert max(pix2.width, pix2.height) <= config.OCR_VISION_MAX_SIDE
    assert len(smaller) < len(png)


def test_shrink_for_vision_retry_halves_even_when_already_under_the_pixel_cap():
    """An image already under OCR_VISION_MAX_SIDE is still halved (not left alone).

    Covers the byte-size hypothesis too: a render could be rejected for its payload size
    even while under the long-edge pixel cap, so shrinking must not stop just because the
    pixel dimensions already look fine.
    """
    from brief_auditor import extract
    png = _solid_png(1000, 800)
    smaller = extract._shrink_for_vision_retry(png)
    assert smaller is not None
    pix2 = pymupdf.Pixmap(smaller)
    assert max(pix2.width, pix2.height) < 1000


def test_shrink_for_vision_retry_gives_up_on_an_already_small_image():
    """A small image is left alone: shrinking it further would not leave readable text."""
    from brief_auditor import extract
    png = _solid_png(200, 150)
    assert extract._shrink_for_vision_retry(png) is None


def test_ocr_vision_retries_once_with_a_smaller_image_then_succeeds(monkeypatch):
    """The vision OCR fallback retries ONCE with a shrunk image after the first call fails,
    and returns the retry's text instead of giving up. This is the fix for the 2 of 24 exam
    docs where Textract is (expectedly) denied and the vision fallback itself then fails
    with a ValidationException on an oversized render: without the retry that whole document
    gets 0 extracted text.
    """
    from brief_auditor import extract, judge
    big_png = _solid_png(4000, 3200)
    calls = []

    def fake_vision_transcribe(png):
        calls.append(png)
        if len(calls) == 1:
            raise RuntimeError("ValidationException: input image exceeds maximum size")
        return "Harlow v. Benning, 412 Dun. Rep. 3d 218."

    monkeypatch.setattr(judge, "vision_transcribe", fake_vision_transcribe)
    text = extract._ocr_vision(big_png)
    assert text == "Harlow v. Benning, 412 Dun. Rep. 3d 218."
    assert len(calls) == 2
    assert len(calls[1]) < len(calls[0])  # the retry really did use a smaller image


def test_ocr_vision_gives_up_after_one_retry(monkeypatch):
    """If the retry also fails, that error is what propagates: only one retry is attempted,
    so a page that truly cannot be read does not hang the brief trying forever.
    """
    from brief_auditor import extract, judge
    big_png = _solid_png(4000, 3200)
    calls = []

    def always_fails(png):
        calls.append(png)
        raise RuntimeError("ValidationException: still too big")

    monkeypatch.setattr(judge, "vision_transcribe", always_fails)
    with pytest.raises(RuntimeError, match="still too big"):
        extract._ocr_vision(big_png)
    assert len(calls) == 2  # the original attempt plus exactly one retry


def test_ocr_vision_does_not_retry_when_the_image_is_already_small(monkeypatch):
    """A small image's failure is not retried (shrinking further would not help): the
    original error propagates immediately, with only one call made.
    """
    from brief_auditor import extract, judge
    small_png = _solid_png(200, 150)
    calls = []

    def fails(png):
        calls.append(png)
        raise RuntimeError("some other failure")

    monkeypatch.setattr(judge, "vision_transcribe", fails)
    with pytest.raises(RuntimeError, match="some other failure"):
        extract._ocr_vision(small_png)
    assert len(calls) == 1


def test_ocr_text_loses_accents_so_citations_match():
    """Textract read "Dún. Rep. 3d" for "Dun. Rep. 3d" (real golden brief 18)."""
    from brief_auditor.extract import _join_ocr_lines
    assert _join_ocr_lines("405 Dún. Rep. 3d 91,\n93") == "405 Dun. Rep. 3d 91, 93"
