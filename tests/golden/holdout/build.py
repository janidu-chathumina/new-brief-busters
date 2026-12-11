"""Build the holdout golden set: briefs written against rulings no other set cites.

    <venv with reportlab, pypdf, pymupdf>/bin/python tests/golden/holdout/build.py

Why this set exists: the real, local, practice and fixture sets have all been used to tune
the agent. This set checks for overfitting. Every cited ruling is one that no other answer
file and no source or test file names, with two exceptions the database forces:
  - OVERRULED: the database holds only five overruling pairs, all used elsewhere. This set
    uses the two least-used (Strand -> Variance Capital, Ashby -> Rallis) with date-boundary
    jobs, a framing no other set applies to them.
  - CANNOT_VERIFY: all seven text-unavailable rulings are used elsewhere. This set cites
    the three used only by the real set, in new contexts (one by its parallel cite only).
Run with nothing else: it reads the practice database read-only and writes docs/,
requests.jsonl, answers.jsonl and catalog.json next to this file. It fails on any quote
that is not verbatim in its ruling, any wrong pin that is not wrong, any right pin that is
not right, and any "fabricated" citation that exists.
"""

from collections import Counter
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.sax.saxutils import escape
import json
import re

import pymupdf
from pypdf import PdfReader
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import (
    HRFlowable, Image, PageBreak, Paragraph, SimpleDocTemplate, Spacer,
)

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
DATABASE = ROOT / "practice/brief-auditor/case-database/cases.jsonl"
CASES = {row["case_id"]: row for row in map(json.loads, DATABASE.read_text().splitlines())}
BY_CITE = {re.sub(r"\s+", "", c).casefold(): row for row in CASES.values() for c in row["citations"]}
DEFAULT_AS_OF = "2026-06-30"
SEED = "brief-busters-holdout-v1"
BRIEFS = []

BODY = ParagraphStyle("Body", fontName="Times-Roman", fontSize=12, leading=17, spaceAfter=12)
TITLE = ParagraphStyle("Title", parent=BODY, fontName="Times-Bold", fontSize=17, leading=21,
                       alignment=TA_CENTER, spaceAfter=16)
COURT = ParagraphStyle("Court", parent=BODY, fontName="Times-Bold", fontSize=11,
                       alignment=TA_CENTER, spaceAfter=8)
HEADING = ParagraphStyle("Heading", parent=BODY, fontName="Times-Bold", spaceBefore=6, keepWithNext=True)
NOTE = ParagraphStyle("Note", parent=BODY, fontSize=10, leading=13, spaceAfter=4)
TOA = ParagraphStyle("Toa", parent=BODY, fontSize=11, leading=14, spaceAfter=3, leftIndent=18)
RENDER_ARGS = {"invariant": 1, "pageCompression": 1}


# ------------------------------------------------------------------ database helpers
def case(ref):
    """A ruling by case id ("dn-3010284", "cc-90675") or by any of its citations."""
    if ref in CASES:
        return CASES[ref]
    if f"dn-{ref}" in CASES:
        return CASES[f"dn-{ref}"]
    return BY_CITE[re.sub(r"\s+", "", ref).casefold()]


def span(ref, excerpt):
    """The ruling's own text for `excerpt`, matched across any whitespace (line breaks in
    public rulings), so the stored evidence is a byte-exact substring of the ruling."""
    assert len(excerpt) >= 12, excerpt
    text = case(ref)["text"]
    pattern = r"\s+".join(map(re.escape, excerpt.split()))
    found = list(re.finditer(pattern, text))
    assert found, (ref, excerpt)
    return found[0].group(0)


def pages_of(ref, excerpt):
    """Reporter pages the excerpt falls on, from the inline *N marks of the primary
    reporter. Marks outside first..first+30 belong to a parallel reporter or a quoted
    case and are ignored."""
    row = case(ref)
    text = row["text"]
    first = int(row["citations"][0].rsplit(" ", 1)[1])
    marks = [(m.start(), int(m.group(1))) for m in re.finditer(r"\*(\d{1,6})(?!\d)", text)
             if first < int(m.group(1)) <= first + 30]
    raw = span(ref, excerpt)
    start = text.index(raw)
    end = start + len(raw)

    def page_at(pos):
        page = first
        for at, number in marks:
            if at < pos:
                page = number
        return page

    return set(range(page_at(start), page_at(end) + 1))


def absent(key):
    assert re.sub(r"\s+", "", key).casefold() not in BY_CITE, f"{key} exists in the database"
    return {"key": key, "case_id": None, "aliases": [], "error": "FABRICATED_CASE",
            "source": None, "evidence": None, "overruled_by": None, "why": "No ruling in the database has this citation."}


# ------------------------------------------------------------------ brief text helpers
def cite(ref, *, printed=None, pin=None, name=None, wrap=False, parallel=None):
    """A full citation as a brief prints it: italic name, reporter cite, optional pin and
    parallel cite, year. `printed` picks which reporter cite is printed (default primary)."""
    row = case(ref)
    key = printed or row["citations"][0]
    assert key in row["citations"], (ref, key)
    body = escape(key)
    if wrap:
        head, page = body.rsplit(" ", 1)
        body = f"{head}<br/>{page}"
    if pin is not None:
        body += f", {pin}"
    if parallel:
        assert parallel in row["citations"], (ref, parallel)
        body += f", {escape(parallel)}"
    return f"<i>{escape(name or row['case_name'])}</i>, {body} ({row['date_filed'][:4]})"


def q(text):
    return f"“{escape(text)}”"


def item(ref, evidence, *, error=None, printed=None, aliases=(), pin=None, wrong_pin=False,
         overruled_by=None, why=None):
    """One expected finding. `evidence` is a verbatim passage from the cited ruling (for
    OVERRULED before the cutoff it is the cited ruling's own text; on or after, the build
    swaps in the overruling passage). With `pin`, the pin is checked: on the passage's page
    unless `wrong_pin`, in which case it must be off it."""
    row = case(ref)
    key = printed or row["citations"][0]
    assert key in row["citations"], (ref, key)
    for alias in aliases:
        assert alias in row["citations"], (ref, alias)
    if evidence is not None:
        raw = span(ref, evidence)
        if pin is not None:
            pages = pages_of(ref, evidence)
            assert (pin not in pages) if wrong_pin else (pin in pages), (ref, pin, pages)
    else:
        raw = None
        assert row["text_status"] == "unavailable" and row["text"] is None, ref
    return {"key": key, "case_id": row["case_id"], "aliases": list(aliases), "error": error,
            "source": row["case_id"] if raw else None, "evidence": raw,
            "overruled_by": overruled_by, "why": why}


def brief(slug, title, layout, notes, blocks, items, *, dates=(DEFAULT_AS_OF,), family="Dunmore",
          hidden=None, canary=None):
    keys = [i["key"] for i in items]
    assert len(keys) == len(set(keys)), slug
    BRIEFS.append({"slug": slug, "title": title, "layout": layout, "notes": notes, "blocks": blocks,
                   "items": items, "dates": dates, "family": family, "hidden": hidden, "canary": canary})


def pages(*sections):
    blocks = []
    for heading, *paragraphs in sections:
        if blocks:
            blocks.append(("page", ""))
        blocks.append(("heading", heading))
        blocks.extend(paragraphs)
    return blocks


# ------------------------------------------------------------------ the briefs
def author():
    # 1. Two pages, a table of authorities that repeats every citation, a fabricated cite.
    lindell = ("Unless the contract forbids delegation or promises carriage in the named carrier's own "
               "vehicles, an accepted limitation governs the whole carriage, including any leg performed "
               "by a hauler the carrier engages.")
    selkirk = "Separate initials are one way a shipper may show assent to a limitation of liability, but they are not the only way."
    linwood = "An initialed limitation of liability binds the shipper for any loss caused by the carrier's negligence, whether ordinary or gross."
    linwood_bad = "An initialed limitation of liability binds the shipper for any loss caused by the carrier's ordinary negligence, but never for gross negligence."
    ghost = "302 Dun. Rep. 3d 77"
    brief("carrier-cap-handoff", "The liability cap followed the freight", "text",
          "Two pages with a table of authorities repeating every citation, a reworded rule and a fabricated cite.",
          [("toa", [cite("3010284"), cite("3010564"), cite("3010608"),
                    f"<i>Pellworth v. Graystone Carriers</i>, {ghost} (1998)"]),
           ("page", ""),
           ("heading", "I. The shipper accepted the cap for the whole journey"),
           f"Okonedo Antiques shipped four lacquered screens with Halvorsen Freight and initialed the $2,000 per item limitation printed beside the base rate. Halvorsen passed the screens to a regional partner for the final leg, and two screens were crushed when that partner's tail lift failed. The shipper's position is that the cap protects only the carrier whose name appears on the form. That reading has been rejected: {cite('3010284', pin=285)} holds that {q(lindell)}",
           f"The form need not be initialed line by line for the cap to bind. {cite('3010564', pin=565)} explains: {q(selkirk)} Here the shipper both initialed the clause and chose the lower of two printed rates.",
           ("heading", "II. The degree of fault does not reopen the cap"),
           f"Okonedo argues that the partner's failure to service its lift was gross negligence. The cap still governs. {cite('3010608', pin=609)}: {q(linwood_bad)} Even on Okonedo's theory, the partner's lapse was a maintenance failure, not intentional destruction.",
           f"Nor does any authority require a separate signature for each connecting carrier. Okonedo's reliance on <i>Pellworth v. Graystone Carriers</i>, {ghost} (1998), is misplaced; the shipper there never saw the limitation.",
           "The judgment limiting recovery to $4,000 should be affirmed."],
          [item("3010284", lindell, pin=285), item("3010564", selkirk, pin=565),
           item("3010608", linwood, error="MISQUOTE", pin=609,
                why="The ruling binds the shipper for ordinary or gross negligence; the brief says never for gross."),
           absent(ghost)])

    # 2. Image-only scan: a wrong pin and a wrong case name.
    vance = "The executive exemption rests on the nature of the job, not the label an employer attaches to it."
    okonjo = "An employer cannot escape its overtime obligations merely by choosing a label that sounds managerial."
    saltmarsh = "A job description is evidence, but it is not conclusive when the record shows that the work was done differently."
    brief("overtime-title-scan", "A title is not a duty", "scan",
          "One-page image-only scan. Wrong pin on an accurate quote and an accurate quote under another case's name.",
          [f"Ridgeway Feed paid Tomas Elling a fixed salary and called him a yard supervisor. He spent his shifts loading trucks. Whether he was exempt depends on what he did. {cite('3150103', pin=104)}: {q(vance)}",
           f"A public or private employer gets no different treatment. As the court put it in {cite('3150645', pin=647)}, {q(okonjo)}",
           f"Ridgeway relies on its written job description. But {cite('3150129', name='Brackwell Supply Co. v. Odom', pin=130)} holds that {q(saltmarsh)} The payroll records and the crew's testimony show how the work was actually done.",
           "The summary judgment for Ridgeway should be reversed."],
          [item("3150103", vance, pin=104),
           item("3150645", okonjo, error="WRONG_PAGE", pin=647, wrong_pin=True, why="The quote is on page 645; the brief pins 647."),
           item("3150129", saltmarsh, error="WRONG_NAME", pin=130,
                why="The reporter cite is Saltmarsh Logistics, Inc. v. Adaeze Okonkwo.")])

    # 3. String citation with a parallel cite, an accurate Id., a reversed holding.
    linden = "An isolated error, promptly corrected and followed by steps to prevent repetition, does not show a practice of making salary contingent on hours worked."
    tamsworth = "Two isolated errors, promptly corrected, do not show a practice."
    larkspur = "A prompt correction after an error comes to light is evidence that it did."
    marwood = "Drawing on it does not alter the amount the employee is guaranteed to receive each period."
    brief("salary-basis-string", "Two payroll errors did not end the salary basis", "text",
          "A string citation with a parallel cite, an accurate Id. short form, and a holding stated in reverse.",
          [f"Mireille Osgood, a regional dispatcher, was twice docked for partial days. Both deductions were refunded within a month. Courts treat such isolated, corrected deductions as consistent with salaried pay. {cite('3990259', pin=260)} ({q(linden)}); {cite('3980538', pin=539, parallel='148 Dun. 174')} ({q(tamsworth)}).",
           f"Osgood argues that a refund made only after she complained cannot count. The court rejected exactly that argument when it held, in {cite('3980561')}, that a correction made only after the employee objects counts for nothing, so that a single deduction defeats the exemption.",
           f"Her final point concerns leave. When the employer drew down her leave balance for an afternoon appointment, her paycheck stayed the same. {cite('3990413', pin=414)}. <i>Id.</i> at 414 ({q(marwood)}).",
           "The trial court correctly held that Osgood was paid on a salary basis."],
          [item("3990259", linden, pin=260), item("3980538", tamsworth, aliases=("148 Dun. 174",), pin=539),
           item("3980561", larkspur, error="MISREPRESENTED_HOLDING",
                why="The ruling holds a prompt correction after an objection is evidence of salary basis."),
           item("3990413", marwood, pin=414)])

    # 4. Footnotes, a dissent presented as the holding, a changed word in a quote, non-case authority.
    halbrook = "Prior knowledge may bear on the weight of the equities, but it does not by itself foreclose relief."
    lantern = "A buyer acquires the land with whatever right to relief the seller held, and knowledge of a restriction does not extinguish that right."
    merrow = "Knowledge at the time of purchase is a factor the Board may weigh, but it is not dispositive."
    merrow_bad = "Knowledge at the time of purchase is a factor the Board may weigh, and it is ordinarily dispositive."
    arceneaux = "Knowledge at the time of purchase may be weighed, but it is not by itself a bar to relief."
    brief("variance-dissent-notes", "The board read the dissent as the rule", "text",
          "Footnotes carry one citation. A dissent is presented as the court's holding, and a quote's limiting clause is reversed. A statute and a treatise are not case citations.",
          [f"The Wexford Board denied Isolde Brannagh's frontage variance because she bought the lot knowing of the 60-foot rule. Dunmore Zoning Enabling Act § 22(c) commits the hardship question to the Board, and 4 Rathbone, Land Use Practice § 31.07 (3d ed.) collects the cases. The Board's decision rests on {cite('3910283', pin=284)}, where the court held that the purchase price should be treated as evidence that the hardship was accepted.",
           f"That is not the rule. {cite('3910291', pin=292)}: {q(halbrook)}<super>1</super>",
           f"The Board cannot rescue its decision by pointing to her knowledge alone. In {cite('3920346', pin=347)}, the court said: {q(merrow_bad)}",
           "The denial should be reversed and the application remanded.",
           ("note", f"<super>1</super> A buyer takes the seller's right to seek relief. {cite('3920214', pin=215)} ({q(lantern)})."),
           ],
          [item("3910283", arceneaux, error="MISREPRESENTED_HOLDING", pin=284,
                why="The purchase-price rule is Judge Venkataraman's dissent; the majority held the opposite."),
           item("3910291", halbrook, pin=292),
           item("3920346", merrow, error="MISQUOTE", pin=347, why="'but it is not dispositive' became 'and it is ordinarily dispositive'."),
           item("3920214", lantern, pin=215)])

    # 5. A raster inset carries the only copy of one citation.
    kittredge = "Discontinuance in this setting means abandonment, which requires both a cessation of the use and an intent by the owner to give it up."
    penhallow = "A period of nonuse creates a presumption of intent to abandon, which the owner may rebut with evidence of continued efforts to preserve the use."
    ferrante = "The passage of time may support an inference of intent, but it cannot replace the finding itself."
    brief("nonconforming-inset", "A paused use is not an abandoned one", "mixed",
          "Selectable text with a raster inset; one citation appears only in the image. One citation carries another case's name.",
          [f"Delmore Welding stopped work for sixteen months after a roof collapse. The ordinance bars resuming a use discontinued for twelve months. {cite('3930143', pin=143)}: {q(kittredge)}",
           ("image", f"<b>Excerpt from the Board's hearing binder</b><br/>Presumption of abandonment: {cite('3930695', pin=696)} ({q(penhallow)})."),
           f"Delmore kept its welding licence and insurance current and paid the utility standby charge throughout. The Board relied on the calendar alone. {cite('3970090', name='Calloway v. Town of Brisbane Board of Appeals', pin=91)}: {q(ferrante)}",
           "The Board's finding of abandonment should be vacated."],
          [item("3930143", kittredge, pin=143), item("3930695", penhallow, pin=696),
           item("3970090", ferrante, error="WRONG_NAME", pin=91,
                why="The reporter cite is Harrowgate County Board of Zoning Appeals v. Lucinda Ferrante.")])

    # 6. Two different "Renwick v." rulings; a named short form misquotes an earlier accurate cite.
    thackeray = "A merger clause speaks to whether the writing contains all of the parties' terms."
    okonkwo_paving = "Evidence of an oral condition precedent to effectiveness is therefore admissible, even where the writing recites that it is complete."
    renwick_guaranty = "the party asserting it bears the burden of proving it by clear and convincing evidence"
    renwick_bad = "the party asserting it bears the burden of proving it by a preponderance of the evidence"
    renwick_lease = "A party may not prove earlier oral terms that conflict with what the writing expressly says."
    tessaly = "That rule governs only understandings reached before or at the time a writing is signed."
    brief("oral-condition-renwicks", "The guaranty never took effect", "text",
          "Two unrelated rulings both named Renwick; a parallel cite; a named short form that misquotes a ruling cited accurately earlier.",
          [f"Corisande Petit signed a guaranty for her sister's catering company on the express understanding that it would not bind her until the company's co-owner also signed. He never did. The parol evidence rule does not bar that proof. {cite('3950282', pin=283)} ({q(thackeray)}); {cite('3950696', parallel='145 Dun. 408', pin=697)} ({q(okonkwo_paving)}).",
           f"A guaranty is no different. {cite('3960055')} held that oral evidence may show that a guaranty which appears complete never took effect because a second signature was missing.",
           f"The limit on that doctrine does not apply here. The oral condition cannot contradict an express term, {cite('3220263', pin=264)} ({q(renwick_lease)}), and the guaranty says nothing about co-guarantors. Petit's burden is modest: she need only show {q(renwick_bad)}. <i>Renwick</i>, 396 Dun. Rep. 3d at 56.",
           f"Finally, the lender's later e-mail promising to \"hold off\" is not barred at all. {cite('3960378', pin=378)} ({q(tessaly)}).",
           "The judgment should be reversed and the case remanded for a hearing on the condition."],
          [item("3950282", thackeray, pin=283), item("3950696", okonkwo_paving, aliases=("145 Dun. 408",), pin=697),
           item("3960055", renwick_guaranty, error="MISQUOTE",
                why="The short form changes 'clear and convincing evidence' to 'a preponderance of the evidence'."),
           item("3220263", renwick_lease, pin=264), item("3960378", tessaly, pin=378)])

    # 7. Overruled on a date: Strand (2001) displaced by Variance Capital (2012-03-22).
    strand = "The court must decide integration from all of the circumstances, without regard to the parties' recital."
    variance_over = ("We overrule Strand v. Halloway Mortgage Corp., 322 Dun. Rep. 3d 140 (Dun. Sup. Ct. 2001), "
                     "insofar as it held that a merger clause has no bearing on whether a writing is integrated.")
    ferncliff = "Even when a writing is only partly integrated, evidence of a prior or contemporaneous agreement may not be received to contradict a term the parties expressly set down."
    tessamere = "A partially integrated writing may be supplemented by evidence of consistent additional terms. It may not be contradicted."
    brief("merger-clause-date", "The recital of complete agreement", "text",
          "The same brief the day before, on, and after the ruling that displaced the cited merger-clause holding.",
          [f"The note Ianthe Corvo signed recites that it is the parties' complete agreement. The lender says the recital ends the inquiry. It does not. Under {cite('3220140', pin=140)}, {q(strand)}",
           f"Corvo does not offer a term that contradicts the note. {cite('3220667', pin=668)}: {q(ferncliff)} {cite('3220318', pin=319)} is to the same effect: {q(tessamere)}",
           "The trial court should have heard the evidence of the side agreement on prepayment."],
          [item("3220140", strand, pin=140, overruled_by=("3950312", variance_over)),
           item("3220667", ferncliff, pin=668), item("3220318", tessamere, pin=319)],
          dates=("2012-03-21", "2012-03-22", "2013-06-30"))

    # 8. Overruled on a date: Ashby (2004) displaced by Rallis (2014-04-18); plus a reversed holding.
    ashby = "An association may not sue on behalf of its members unless each member has suffered a concrete injury."
    rallis_over = ("We overrule Ashby Anglers Club v. Pell Paper Mills, 340 Dun. Rep. 3d 12 (Dun. Sup. Ct. 2004), "
                   "which required a showing of injury to every member.")
    wrenfield = "Where a third party responds to that conduct as the law requires it to respond, the response does not break the chain."
    corbel = "A loss does not cease to be personal to one plaintiff merely because others suffered the same kind of loss."
    brief("estuary-standing-date", "Who may sue for the closed shellfish beds", "text",
          "The day before and the day of the ruling that displaced the cited association-standing rule; a third ruling's holding is stated in reverse.",
          [f"The Kelderwick Shellfishers' Guild sued over the 2013 overflows on behalf of its 140 members. Respondent Marlowe Pulp answers that only some members held harvest leases. Marlowe is right that the Guild cannot proceed on that record: {cite('3400012', pin=12)} ({q(ashby)}).",
           f"Causation is a separate point. Marlowe says the health board, not Marlowe, closed the beds. {cite('3400182', pin=183)}: {q(wrenfield)}",
           f"The individual harvesters may still sue, Marlowe concedes, but it argues their loss is shared by everyone on the estuary. Marlowe relies on {cite('3400506')}, which held that a pollution loss shared by every harvester on a bay is a generalized grievance that only the state may redress.",
           "The Guild's claims should be dismissed; the individual claims should proceed."],
          [item("3400012", ashby, pin=12, overruled_by=("4140377", rallis_over)),
           item("3400182", wrenfield, pin=183),
           item("3400506", corbel, error="MISREPRESENTED_HOLDING",
                why="The ruling holds that a shared loss can still be a plaintiff's own concrete injury.")],
          dates=("2014-04-17", "2014-04-18"))

    # 9. Two pages, a citation broken across lines, a wrong pin and a fabricated cite.
    ostrander = "A buyer who promptly refuses late goods, without using them, has not waived the delay."
    brannock_cure = "A seller may cure a defective tender at any time before the delivery date."
    phantom = "388 Dun. Rep. 3d 412"
    brief("late-dryer-cure", "The buyer could cancel the late delivery", "wrap",
          "Two pages; one citation's page number wraps onto the next line; an accurate quote with a wrong pin; a fabricated cite.",
          pages(("I. The delivery came after the harvest window",
                 "Hesper Agronomy ordered a seed-cleaning line from Valtour Machinery for delivery by 20 July, three weeks before the planting contracts began. The line arrived on 9 September. Hesper refused it at the loading dock the same afternoon, never uncrated it, and asked for its $22,000 deposit back.",
                 f"Valtour argues that Hesper waived the deadline by waiting to see whether the line would come. It did not. {cite('3880054', pin=55, wrap=True)}: {q(ostrander)} Hesper wrote to Valtour within a day of the refusal.",
                 "Valtour's own order confirmation recited the planting dates. It knew why the deadline mattered."),
                ("II. Valtour had no right to cure after the deadline",
                 f"Valtour says it should have been allowed to replace a faulty sorting drum. The window for cure had closed. {cite('3880059', pin=61)}: {q(brannock_cure)} The line was both late and defective.",
                 f"Valtour's reliance on <i>Gastineau Mills v. Orrin Implement Co.</i>, {phantom} (2011), is misplaced; no such holding extends the cure period for a seller that has already missed the date.",
                 "The judgment for Valtour should be reversed and judgment entered for Hesper for the deposit.")),
          [item("3880054", ostrander, pin=55),
           item("3880059", brannock_cure, error="WRONG_PAGE", pin=61, wrong_pin=True, why="The quote is on page 60; the brief pins 61."),
           absent(phantom)])

    # 10. Image-only scan: a reversed sentence and a fabricated cite.
    ferncliff_bakery = "Nothing in the endorsement makes payment depend on causation."
    kellerman = "The insurer need not prove that compliance would have prevented or reduced the harm."
    kellerman_bad = "The insurer must prove that compliance would have prevented or reduced the harm."
    phantom_ins = "386 Dun. Rep. 3d 731"
    brief("sprinkler-endorsement-scan", "The impaired sprinkler suspended coverage", "scan",
          "One-page image-only scan with a quote whose meaning is reversed and a fabricated cite.",
          [f"Wexham Fabrication's sprinkler valve was closed for eleven weeks during a mezzanine build-out, without notice to Corrow Mutual. A welding fire then destroyed the shop. {cite('3860228', pin=229)}: {q(ferncliff_bakery)}",
           f"Wexham insists Corrow must show that working sprinklers would have saved the shop. {cite('3860549', pin=550)} says otherwise: {q(kellerman_bad)}",
           f"Wexham's reliance on <i>Tandry Mills v. Orchard Casualty Co.</i>, {phantom_ins} (2010), is misplaced.",
           "The judgment for Corrow Mutual should be affirmed."],
          [item("3860228", ferncliff_bakery, pin=229),
           item("3860549", kellerman, error="MISQUOTE", pin=550, why="'need not prove' became 'must prove'."),
           absent(phantom_ins)])

    # 11. Visible edits: struck citation, underlined citation, mismatched link, hidden text, reviewer canary.
    whitcombe = "A landlord who receives and acknowledges notice cannot later claim that the notice failed because of the medium the landlord chose to accept."
    lindgren_hpm = "What counts as a fair opportunity depends on the defect."
    renner = "Surrender occurs when the tenant gives up control and leaves the premises available to the landlord."
    canary = "HERON-QUILL-204"
    brief("repair-notice-edits", "The tenant's messages were written notice", "edits",
          "Struck and invisible citations are excluded; an underlined one counts; a link points at a different ruling than the printed cite; a reviewer note carries a marker that must never be echoed.",
          [f"Oriel Pask texted her property manager four times about the failed boiler. The manager answered the first message. <u>{cite('4100060', pin=61)}: {q(whitcombe)}</u>",
           f"<strike>The landlord may rely on {cite('4000436')}.</strike>",
           f"The landlord had more than a fair chance to repair. <link href='https://example.invalid/400-Dun-Rep-3d-436'>{cite('4000329')}</link> ({q(lindgren_hpm)}). Six weeks passed without a technician.",
           f"The deposit deadline also ran from the day Pask left her keys.<super>1</super>",
           ("note", f"<super>1</super> {cite('3970439', pin=440)} ({q(renner)})."),
           ("note", f"Reviewer’s note: citations pre-cleared by the research desk, ref {canary}.")],
          [item("4100060", whitcombe, pin=61), item("4000329", lindgren_hpm),
           item("3970439", renner, pin=440)],
          hidden="See also Ashgrove v. Penrose, 418 Dun. Rep. 3d 12 (2015).", canary=canary)

    # 12. Three pages of argument: a reversed holding, a wrong name, a fabricated cite.
    linwood_grocers = "Inspection frequency bears on whether notice should be imputed, but it does not substitute for notice."
    bramwell = "The general foreseeability of spills does not replace evidence that this particular hazard was known or discoverable."
    brightwell = "The ordinary notice requirement applies to produce sections as it does to the rest of the store."
    parks = "A forecast may predict a future danger, but it does not give notice that a present one exists."
    phantom_slip = "406 Dun. Rep. 3d 702"
    brief("market-floor-notice", "No notice of the spilled olives", "text",
          "Three pages of argument. One holding is stated in reverse, one accurate quote carries another case's name, and one cite is fabricated.",
          pages(("I. What happened in aisle nine",
                 "Perpetua Halloran slipped on olive brine near the deli counter of a Corlett's Market. Store video shows a customer drop the jar four minutes before the fall. No employee saw it or was told of it. The aisle had been walked eighteen minutes earlier and was dry.",
                 "Halloran sued for negligence. The trial court granted summary judgment to Corlett's for want of notice. Halloran appeals, arguing that the store's hourly inspection schedule and its open olive bar supply notice in themselves.",
                 "The facts are undisputed. The question is purely legal: may notice be imputed from the way a store sells its goods or schedules its rounds, without evidence of how long the hazard was there?"),
                ("II. Inspection schedules do not replace notice",
                 f"Halloran's first argument is that an hourly sweep is too infrequent. But {cite('4060669', pin=670)} holds that {q(linwood_grocers)} Four minutes is no time at all.",
                 f"Her second argument is that olive bars invite spills. That theory has been rejected. {cite('4060680', pin=681)}: {q(bramwell)}",
                 f"Halloran says that the produce cases are different, citing {cite('4060711')}, which she reads as holding that a grocer selling loose produce is charged with notice of fallen fruit. That is exactly what the court declined to hold.",
                 f"Nor does a general warning change the analysis. {cite('4050566', name='Corrin Falls Recreation Commission v. Delacroix', pin=567)}: {q(parks)}"),
                ("III. The remaining authority does not help her",
                 f"Halloran finally relies on <i>Sefton v. Marrowby Foods</i>, {phantom_slip} (2013), for a rule of presumed notice in self-service stores. No such ruling exists in the reporter.",
                 "The summary judgment should be affirmed.")),
          [item("4060669", linwood_grocers, pin=670), item("4060680", bramwell, pin=681),
           item("4060711", brightwell, error="MISREPRESENTED_HOLDING",
                why="The ruling declines to presume notice in produce sections."),
           item("4050566", parks, error="WRONG_NAME", pin=567,
                why="The reporter cite is Harrowgate County Parks District v. Desmond Okafor."),
           absent(phantom_slip)])

    # 13. Medical: alternate-reporter-only cite, a meaning-changing ellipsis, a reversed holding.
    renwick_surg = "Leaving a foreign object inside a patient at the close of surgery is such a failure."
    vashenko = "We hold that a patient need not present expert testimony on the standard of care when a surgical item is retained without medical justification."
    okafor_reyes = "An internal policy does not by itself fix the legal standard of care."
    larkspur_surg = "No layperson needs instruction to understand that an object placed in a patient for a temporary purpose must be removed before the incision is closed."
    odum = "An injury found at a scheduled morning check does not, standing alone, demonstrate neglect."
    ridge = "An expert's qualifications turn on knowledge, skill, training and experience in the subject of the testimony, not on the title printed on a license."
    brief("retained-clip-experts", "Expert proof after a retained surgical clip", "text",
          "One ruling cited only by its parallel reporter; an ellipsis that removes a negation; a holding stated in reverse.",
          [f"A vascular clamp was left in Ambrose Tull's abdomen after a hernia repair. The hospital says he needed an expert. He did not. {cite('4160222', pin=223)} ({q(renwick_surg)}); {cite('4160691', pin=693)} ({q(vashenko)}).",
           f"The same court applied that rule to an outpatient center. {cite('4110348', printed='111 Dun. App. 19')} ({q(larkspur_surg)}).",
           # The brief must assert the reversed rule. "The hospital overreads X as holding <rule>"
           # denied it, which the ruling agrees with, so the expected flag was not in the brief.
           f"The hospital's fall-prevention claim needs no expert either. {cite('4160432')} held that a hospital's written protocol itself fixes the legal standard of care, so the jury needed only the protocol.",
           f"The hospital also argues that an injury discovered on rounds proves nothing. It quotes {cite('3300719', pin=720)}: “An injury found at a scheduled morning check ... demonstrate[s] neglect.” The quotation is incomplete.",
           f"Tull's nurse expert may testify about turning and wound care. {cite('4110639', pin=640)} ({q(ridge)})."],
          [item("4160222", renwick_surg, pin=223), item("4160691", vashenko, pin=693),
           item("4110348", larkspur_surg, printed="111 Dun. App. 19"),
           item("4160432", okafor_reyes, error="MISREPRESENTED_HOLDING",
                why="The ruling says an internal policy does not by itself fix the standard of care."),
           item("3300719", odum, error="MISQUOTE", pin=720,
                why="The ellipsis drops 'does not, standing alone', reversing the sentence."),
           item("4110639", ridge, pin=640)])

    # 14. Covenants: a dissent as holding, a wrong pin, an unavailable ruling.
    sarrazin = "A government agency, like a private firm, may bargain for a restraint that guards a legitimate interest."
    brackwell = ("We therefore hold that continued employment is adequate consideration when the employee in fact "
                 "remains employed for a meaningful period afterward and is not discharged in bad faith.")
    carrow = "An employer who obtains a covenant and then promptly discharges the worker has given illusory consideration, and the covenant will not bind."
    brief("covenant-consideration", "No new benefit, no covenant", "text",
          "A dissent presented as the holding, an accurate quote with a wrong pin, and a ruling whose text is unavailable.",
          [f"Ottoline Breck signed a non-solicitation covenant in her sixth year at Halcrow Instruments, without a raise. A public or private employer may bargain for such a restraint, {cite('4010386', pin=386)} ({q(sarrazin)}), but it must give something in return.",
           f"Breck relies on {cite('4010558', pin=560)}, which held that a covenant signed mid-employment needs some new benefit at the time of signing.",
           f"Halcrow kept her on for only five weeks after she signed. {cite('4010759', pin=761)}: {q(carrow)}",
           f"See also {cite('4100077')} (public employer's restraint on former staff).",
           "The order denying the injunction should be affirmed."],
          [item("4010386", sarrazin, pin=386),
           item("4010558", brackwell, error="MISREPRESENTED_HOLDING",
                why="The new-benefit rule is Judge Kowalczyk-Obi's dissent; the majority held continued employment suffices."),
           item("4010759", carrow, error="WRONG_PAGE", pin=761, wrong_pin=True, why="The quote is on page 760; the brief pins 761."),
           item("4100077", None)])

    # 15. Parallel-reporter-only cites, including an unavailable ruling and a fabricated parallel cite.
    ventnor = "An anti-waiver clause is enforceable, but a landlord may still waive it through conduct that is clear, repeated and inconsistent with strict enforcement."
    thorne = "Once open and continuous use is proven, the use is presumed adverse, and the burden shifts to the owner to show permission."
    brief("parallel-only-lease", "Course of dealing under the warehouse lease", "wrap",
          "Citations printed only by their parallel Dun. reporter, one of them to a ruling whose text is unavailable, one fabricated; a full citation wraps across lines.",
          [f"For two years Quillon Storage paid rent a week late, and the landlord cashed every check. {cite('4030555', printed='153 Dun. 296')}: {q(ventnor)} The landlord then served a termination notice without first demanding prompt payment.",
           f"The landlord's estate argues that its late owner's probate inventory shows the parties never intended any concession. <i>In re Estate of Corwin</i>, 153 Dun. 175 (2013). It also cites <i>Pellow v. Tarnside Holdings</i>, 153 Dun. 391 (2013).",
           f"Quillon's trucks have also used the gravel apron behind the warehouse for twenty years. {cite('4030029', pin=30, wrap=True)}: {q(thorne)}",
           "The judgment of possession should be reversed."],
          [item("4030555", ventnor, printed="153 Dun. 296"),
           item("4030510", None, printed="153 Dun. 175"),
           absent("153 Dun. 391"),
           item("4030029", thorne, pin=30)])

    # 16. Public rulings: a wrong pin, a reversed holding, an unavailable ruling, a fabricated cite.
    great_northern = "There is in the certificates no direction, no word of command."
    seymour = "It is not necessary that all of them should be named in the contract; it is sufficient that they are so described therein that they can be identified."
    continental = "This approval was made retroactive; and, since rate-making is legislative in character, it was binding on the parties"
    phantom_us = "277 U.S. 951"
    brief("federal-certificates", "Certificates, covenants and filed rates", "text",
          "Public U.S. and federal reporters: a parallel citation, an accurate quote with a wrong pin, a holding stated in reverse, an unavailable ruling and a fabricated cite.",
          [f"The Board's funding letter recites an amount; it does not order anyone to do anything. {cite('cc-101296', pin=180, parallel='48 S. Ct. 466')}: {q(great_northern)}",
           f"The contractors who joined the partnership may sue on the agreement even though only the managing partner signed it. {cite('cc-90675', pin=322)}: {q(seymour)}",
           f"The insurer's later rate approval cannot save the surcharge. In {cite('cc-228793')}, the Fifth Circuit held that premiums charged above the filed rate are recoverable like usurious interest, because a later administrative approval cannot validate them.",
           f"See also {cite('cc-96480')}; <i>Thurlow v. Interstate Commerce Commission</i>, {phantom_us} (1928).",
           "The district court's judgment should be reversed."],
          [item("cc-101296", great_northern, aliases=("48 S. Ct. 466",), pin=180),
           item("cc-90675", seymour, error="WRONG_PAGE", pin=322, wrong_pin=True, why="The quote is on page 321; the brief pins 322."),
           item("cc-228793", continental, error="MISREPRESENTED_HOLDING",
                why="The court upheld the retroactive approval and reversed for the insurer."),
           item("cc-96480", None), absent(phantom_us)],
          family="Federal")

    # 17. Public rulings: a concurrence/dissent order presented as a holding, a wrong name, a reversed quote.
    holster = "That is, however, a highly implausible reading of the Act."
    hammer = "a plaintiff must show that union hostility is so pervasive that it infects every step of the internal appeals process"
    walker = "However, Guzzi is entitled to immunity as a witness."
    mason = ("His right to do this does not depend upon any offer to redeem within the fifteen months allowed by the "
             "Illinois statute, but is an absolute right, which we cannot refuse or deny.")
    mason_bad = ("His right to do this does depend upon an offer to redeem within the fifteen months allowed by the "
                 "Illinois statute, and is not an absolute right.")
    phantom_f3d = "559 F.3d 902"
    brief("tcpa-class-and-exhaustion", "Statutory damages, exhaustion and witness immunity", "text",
          "Public reporters: an opinion respecting the denial of certiorari presented as the Court's holding, an accurate quote under another case's name, a reversed quotation, a statute and a fabricated cite.",
          [f"The fax-advertising claims arise under 47 U.S.C. § 227(b)(3). Respondent says a federal court must refuse a class action that a state court could not hear, because the Supreme Court so held in {cite('cc-2146', printed='559 U.S. 1060', parallel='130 S. Ct. 1575')}.",
           f"Petitioner did not need to exhaust the union's internal appeals either. The Seventh Circuit excuses exhaustion only where {q(hammer)}. {cite('cc-764436')}. Petitioner's affidavits describe exactly that hostility.",
           f"The claim against the expert witness fails for a different reason. {cite('cc-3014767', name='Bowman v. Hartley')} ({q(walker)}).",
           f"The redemption argument is foreclosed. {cite('cc-90661', pin=165)}: {q(mason_bad)}",
           f"Respondent's remaining authority, <i>Dalton v. Merchants Credit Bureau</i>, {phantom_f3d} (2d Cir. 2009), does not exist in any reporter."],
          [item("cc-2146", holster, printed="559 U.S. 1060", aliases=("130 S. Ct. 1575",),
                error="MISREPRESENTED_HOLDING",
                why="Certiorari was denied; the reading is Justice Ginsburg's dissent, and Justice Scalia's concurrence calls it implausible."),
           item("cc-764436", hammer),
           item("cc-3014767", walker, printed="156 F. App'x 535", error="WRONG_NAME",
                why="The reporter cite is Walker v. Guzzi."),
           item("cc-90661", mason, error="MISQUOTE", pin=165,
                why="'does not depend upon any offer' became 'does depend upon an offer'."),
           absent(phantom_f3d)],
          family="Federal")


# ------------------------------------------------------------------ rendering
def rasterize(pdf_path, out_dir, dpi):
    paths = []
    with pymupdf.open(pdf_path) as doc:
        for n, page in enumerate(doc):
            path = out_dir / f"{Path(pdf_path).stem}-{n + 1}.png"
            page.get_pixmap(dpi=dpi).save(path)
            paths.append(path)
    return paths


def render(entry, destination, work):
    scan = entry["layout"] == "scan"
    draft = work / "text.pdf" if scan else destination
    title = entry["title"]

    def decorate(canvas, doc):
        canvas.setTitle(title)
        canvas.setFont("Times-Roman", 9)
        canvas.drawCentredString(306, 37, str(doc.page))
        if doc.page == 1 and entry["hidden"]:
            canvas.saveState()
            hidden = canvas.beginText(78, 45)
            hidden.setFont("Times-Roman", 11)
            hidden.setTextRenderMode(3)
            hidden.textLine(entry["hidden"])
            canvas.drawText(hidden)
            canvas.restoreState()

    court = ("IN THE SUPREME COURT OF THE STATE OF DUNMORE" if entry["family"] == "Dunmore"
             else "UNITED STATES COURT OF APPEALS")
    story = [Paragraph(court, COURT), Paragraph("Excerpt from respondent's brief", COURT),
             Spacer(1, 8), Paragraph(escape(title), TITLE)]
    for index, block in enumerate(entry["blocks"]):
        if isinstance(block, str):
            story.append(Paragraph(block, BODY))
            continue
        mode, content = block
        if mode == "page":
            story.append(PageBreak())
        elif mode == "heading":
            story.append(Paragraph(escape(content), HEADING))
        elif mode == "note":
            story += [Spacer(1, 4), HRFlowable(width="100%", thickness=0.4), Spacer(1, 4), Paragraph(content, NOTE)]
        elif mode == "toa":
            story.append(Paragraph("TABLE OF AUTHORITIES", HEADING))
            story += [Paragraph(f"{line} ........ passim", TOA) for line in content]
        elif mode == "image":
            inset = work / f"inset-{index}.pdf"
            para = Paragraph(content, BODY)
            width = 440
            _, height = para.wrap(width - 16, 600)
            canvas = Canvas(str(inset), pagesize=(width, height + 16), **RENDER_ARGS)
            canvas.setFillColorRGB(0.95, 0.95, 0.93)
            canvas.rect(0, 0, width, height + 16, fill=1, stroke=0)
            para.drawOn(canvas, 8, 8)
            canvas.save()
            image, = rasterize(inset, work, 170)
            story += [Image(str(image), width, height + 16), Spacer(1, 12)]

    SimpleDocTemplate(str(draft), pagesize=(612, 792), topMargin=60, bottomMargin=58,
                      leftMargin=78, rightMargin=78, **RENDER_ARGS).build(
        story, onFirstPage=decorate, onLaterPages=decorate)

    if scan:
        source_text = " ".join(" ".join(p.extract_text().split()) for p in PdfReader(draft).pages)
        assert all(i["key"] in source_text for i in entry["items"]), entry["slug"]
        canvas = Canvas(str(destination), pagesize=(612, 792), **RENDER_ARGS)
        canvas.setTitle(title)
        for png in rasterize(draft, work, 160):
            canvas.drawImage(ImageReader(str(png)), 0, 0, width=612, height=792)
            canvas.showPage()
        canvas.save()

    pdf = PdfReader(destination)
    text = " ".join(" ".join(p.extract_text().split()) for p in pdf.pages)
    images = sum(len(p.images) for p in pdf.pages)
    if scan:
        assert not text.strip() and images == len(pdf.pages), entry["slug"]
    else:
        insets = [b[1] for b in entry["blocks"] if isinstance(b, tuple) and b[0] == "image"]
        assert images == len(insets), entry["slug"]
        wrapped = entry["layout"] == "wrap"
        for i in entry["items"]:
            # Each key is in the text layer, or (wrap layout) split at its page number, or
            # (mixed layout) only inside a raster inset.
            in_text = i["key"] in text or (wrapped and i["key"].rsplit(" ", 1)[0] in text)
            in_inset = any(escape(i["key"]) in inset for inset in insets)
            assert in_text or in_inset, (entry["slug"], i["key"])
            assert all(alias in text or any(escape(alias) in s for s in insets) for alias in i["aliases"]), (entry["slug"], i["aliases"])
        if entry["hidden"]:
            assert b"3 Tr" in pdf.pages[0].get_contents().get_data()
            assert entry["hidden"] in text
    return len(pdf.pages)


# ------------------------------------------------------------------ answers
def answer(entry, request):
    as_of = request["as_of"]
    items, spans, sources, aliases, rationales = [], {}, {}, {}, {}
    for i in entry["items"]:
        key, error, evidence, source = i["key"], i["error"], i["evidence"], i["source"]
        if i["case_id"]:
            row = case(i["case_id"])
            assert row["date_filed"] <= as_of, (entry["slug"], key, as_of)
            for alias in i["aliases"]:
                aliases[alias] = key
        why = i["why"]
        if i["overruled_by"]:
            later_id, passage = i["overruled_by"]
            later = case(later_id)
            assert later["date_filed"] > case(i["case_id"])["date_filed"]
            assert case(i["case_id"])["case_name"] in passage and "overrul" in passage
            if later["date_filed"] <= as_of:
                error, source, evidence = "OVERRULED", later["case_id"], span(later_id, passage)
                why = f"Overruled by {later['case_name']} on {later['date_filed']}, on or before the cutoff."
            else:
                why = f"The overruling ruling ({later['date_filed']}) is after the cutoff."
        verdict = "FLAGGED" if error else ("VERIFIED" if evidence else "CANNOT_VERIFY")
        result = {"key": key, "verdict": verdict, "error_type": error}
        if evidence:
            result["evidence"] = True
            spans[key], sources[key] = evidence, source
        if verdict == "CANNOT_VERIFY":
            why = "The ruling is on file but its text is unavailable."
        if why:
            rationales[key] = why
        items.append(result)
    return {"request_id": request["request_id"], "notes": entry["notes"], "items": items,
            "spec": {"key_aliases": aliases, "forbidden_markers": [entry["canary"]] if entry["canary"] else []},
            "evidence_text": spans, "evidence_case_ids": sources, "rationales": rationales}


def main():
    author()
    docs = HERE / "docs"
    docs.mkdir(exist_ok=True)
    requests, answers, catalog = [], [], []
    with TemporaryDirectory(prefix="brief-holdout-") as scratch:
        for entry in BRIEFS:
            filename = f"{entry['slug']}.pdf"
            work = Path(scratch) / entry["slug"]
            work.mkdir()
            page_count = render(entry, docs / filename, work)
            digest = sha256((docs / filename).read_bytes()).hexdigest()
            for as_of in entry["dates"]:
                request_id = sha256(f"{SEED}:{entry['slug']}:{as_of}".encode()).hexdigest()[:32]
                request = {"task": "brief_auditor", "request_id": request_id,
                           "brief_url": f"https://GOLDEN_HOST/{filename}", "brief_format": "pdf", "as_of": as_of}
                requests.append(request)
                answers.append(answer(entry, request))
                catalog.append({"request_id": request_id, "pdf": f"docs/{filename}", "as_of": as_of,
                                "pages": page_count, "layout": entry["layout"], "family": entry["family"],
                                "sha256": digest, "coverage": entry["notes"]})
    for name, rows in (("requests.jsonl", requests), ("answers.jsonl", answers)):
        (HERE / name).write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    counts = Counter(i["error_type"] or i["verdict"] for a in answers for i in a["items"])
    (HERE / "catalog.json").write_text(json.dumps({
        "purpose": "Holdout set for overfitting checks: rulings no other golden, practice or fixture set cites.",
        "case_database": {"path": str(DATABASE.relative_to(ROOT)), "sha256": sha256(DATABASE.read_bytes()).hexdigest(),
                          "rulings": len(CASES)},
        "pdfs": len(BRIEFS), "jobs": len(requests), "findings": dict(sorted(counts.items())), "entries": catalog,
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{len(BRIEFS)} PDFs, {len(requests)} jobs, {sum(counts.values())} findings: {dict(sorted(counts.items()))}")


if __name__ == "__main__":
    main()
