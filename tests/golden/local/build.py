"""Build event-local golden PDFs against the read-only practice database."""

from collections import Counter
from datetime import date, timedelta
from hashlib import sha256
from pathlib import Path
import json
import re
from subprocess import run
from tempfile import TemporaryDirectory
from xml.sax.saxutils import escape

from pypdf import PdfReader
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import (
    HRFlowable, Image, PageBreak, Paragraph, SimpleDocTemplate, Spacer,
)

HERE = Path(__file__).resolve().parent
DATABASE = HERE.parents[2] / "practice/brief-auditor/case-database/cases.jsonl"
CASES = {
    row["case_id"]: row
    for row in (json.loads(line) for line in DATABASE.read_text().splitlines())
}
BRIEFS = []
BODY = ParagraphStyle("Body", fontName="Times-Roman", fontSize=12, leading=17,
                      spaceAfter=12)
TITLE = ParagraphStyle("Title", parent=BODY, fontName="Times-Bold",
                       fontSize=18, leading=22, alignment=TA_CENTER, spaceAfter=18)
COURT = ParagraphStyle("Court", parent=BODY, fontName="Times-Bold",
                       fontSize=11, alignment=TA_CENTER, spaceAfter=10)
HEADING = ParagraphStyle("Heading", parent=BODY, fontName="Times-Bold",
                         spaceBefore=8, keepWithNext=True)
NOTE = ParagraphStyle("Note", parent=BODY, fontSize=10, leading=14, spaceAfter=0)
RENDER_ARGS = {"invariant": 1, "pageCompression": 1}


def case(cid):
    return CASES[cid if cid.startswith(("cc-", "dn-")) else f"dn-{cid}"]


def cite(cid, *, alias=0, pin=None, name=None, wrap=False):
    row = case(cid)
    key = escape(row["citations"][alias])
    if wrap:
        prefix, first = key.rsplit(" ", 1)
        key = f"{prefix}<br/>{first}"
    year = row["date_filed"][:4]
    reference = key if pin is None else f"{key}, {pin}"
    return f"<i>{escape(name or row['case_name'])}</i>, {reference} ({year})"


def quoted(text):
    return f"“{escape(text)}”"


def exact(cid, excerpt):
    """Return the original text span, including its exact punctuation."""
    text = case(cid)["text"]
    start = text.index(excerpt)
    assert len(excerpt) >= 12, (cid, excerpt)
    return text[start:start + len(excerpt)]


def finding(cid, excerpt=None, *, error=None, alias=0, other_aliases=(),
            wrong_pin=None, overruled_by=None):
    row = case(cid)
    key = row["citations"][alias]
    return {
        "key": key,
        "case_id": row["case_id"],
        "aliases": [row["citations"][i] for i in other_aliases],
        "error": error,
        "source": row["case_id"] if excerpt is not None else None,
        "evidence": exact(cid, excerpt) if excerpt is not None else None,
        "wrong_pin": wrong_pin,
        "overruled_by": overruled_by,
    }


def absent(key):
    assert not any(key in c["citations"] for c in CASES.values()), key
    return {"key": key, "case_id": None, "aliases": [], "error": "FABRICATED_CASE",
            "source": None, "evidence": None, "wrong_pin": None, "overruled_by": None}


def brief(slug, title, layout, notes, blocks, items, *, dates=("2025-12-31",),
          hidden=None, canary=None, family="Dunmore"):
    BRIEFS.append({
        "slug": slug, "title": title, "layout": layout, "notes": notes,
        "blocks": blocks, "items": items, "dates": dates, "hidden": hidden,
        "canary": canary, "family": family,
    })


def around(cid, *, following_day=True):
    cutoff = date.fromisoformat(case(cid)["date_filed"])
    after = (cutoff + timedelta(days=1),) if following_day else ()
    return tuple(d.isoformat() for d in (cutoff - timedelta(days=1), cutoff, *after))


def section_pages(*sections):
    blocks = []
    for title, *paragraphs in sections:
        if blocks:
            blocks.append(("page", ""))
        blocks.append(("heading", title))
        blocks.extend(paragraphs)
    return blocks


def author_briefs():
    okafor = "The deduction may not exceed one month of rent."
    corrigan = "We hold that Corrigan gave written notice within the meaning of the lease."
    beaumont = "A tenant who withholds rent must pay the withheld amounts into court or into escrow."
    brief("rent-remedies", "Separate remedies for loss of heat", "text",
          "Accurate distinctions between repair-and-deduct, withholding, and written notice.",
          [f"The landlord received written notice describing the failed heater. The lease did not demand paper delivery. {cite('4030546', pin=548)} recognizes text messages as written notice under a lease of this kind.",
           f"A tenant who pays for a necessary repair may recover a reasonable cost by deducting it from rent after notice and a reasonable opportunity to repair. {cite('4000200', pin=201)}. As the court put it, {quoted(okafor)}",
           f"Simply holding the rent back is different. {cite('4000118', pin=119)} explains: {quoted(beaumont)}"],
          [finding("4030546", corrigan), finding("4000200", okafor),
           finding("4000118", beaumont)])

    ostrander = "Repeated receipt of a document does not turn its fine print into an agreed term where the recipient had no reason to think the document was contractual."
    harlow = "A cap is not rendered unenforceable merely because the loss exceeds it."
    bellweather = "The buyer need not prove harm to rely on the term it negotiated."
    kessington = "An invoice sent after performance begins cannot add a material limitation to which the buyer never agreed, and a clerk's signature acknowledging delivery is not assent to new contract terms."
    kesswick = "Gross negligence is established where a party knows of a substantial risk and consciously disregards it in a manner that departs sharply from ordinary care."
    freight_condition = "Evidence that the parties made the writing's legal effect depend on a condition does not alter any of its terms."
    freight_inspection = "Proof of an oral condition is not admissible if it contradicts an express term of the writing."
    brief("freight-contract", "Assent to the disputed delivery terms", "text",
          "Four-page argument with seven cases, including a wrong pinpoint and a wrong case name.",
          section_pages(
              ("I. The agreement and the disputed delivery",
               "Marden Instruments contracted with North Sound Freight for overnight transport of three crates of optical equipment. The signed order fixes the rate, sets a Friday delivery deadline and directs the carrier to use a truck fitted with air suspension. It lists the declared value at $84,000. It says nothing about a ceiling on recovery for a lost or damaged shipment.",
               "The trial court found that a driver loaded the crates on Thursday afternoon. At pickup, the driver handed the shipping clerk a carbon slip with the destination and the tracking number. A preprinted line on the reverse purported to cap liability at $3,000. The slip was signed by the clerk next to a box marked Received. She testified that she had been authorized to confirm the number of crates, and the carrier identified no prior occasion on which she had negotiated price or liability.",
               "The truck arrived on Monday. By then two crates had shifted against the rear doors and the mounting brackets inside were visibly bent. The consignee photographed the crates before unloading and set them aside for the carrier's surveyor. The carrier conceded that the signed order governed the rate. It nevertheless relied on the pickup slip to limit the judgment to the printed cap.",
               "This appeal presents two questions about formation and one about performance. The court must identify the terms assented to, determine whether the asserted oral condition can be heard, and decide the legal effect of the missed deadline. Marden seeks reversal of the order enforcing the cap and a remand for findings on damages."),
              ("II. The receipt did not amend the signed order",
               f"The trial court treated a history of signed delivery slips as assent to anything printed on the reverse. {cite('4120296', pin=298)} explains, {quoted(ostrander)} Here, too, the delivery slips were routinely filed with packing tallies. There is no evidence that anyone responsible for purchasing ever saw the clause before the damaged crates arrived.",
               f"A receiving clerk cannot agree to a new limitation merely by signing for the delivery. {cite('4120678', pin=679)}. North Sound's dispatcher testified that the same slip went out whether the shipper had negotiated separate terms or accepted the carrier's standard rate. A carbon copy filed at the loading dock did not communicate a change to the negotiated price or declared value.",
               f"A duly negotiated cap does not become unenforceable because of the size of the loss. {cite('4120218', pin=219)}, supports that narrower proposition: {quoted(harlow)} There the clause appeared prominently in an agreement between commercial parties. No comparable term appears in the transport order at issue here.",
               "The distinction matters to the remedy. If the slip merely records custody, the carrier cannot use it to cap an award. If the carrier contends the parties amended the order, the relevant evidence concerns the communication and acceptance of that amendment. The findings below address only the number of slips Marden kept."),
              ("III. Evidence of the pre-loading condition",
               "The parties also dispute a conversation that occurred when the final rate was approved. Marden's plant manager testified that the shipment was contingent on a mechanic certifying the truck's suspension before loading. North Sound's dispatcher denied making that agreement. The signed order requires air suspension but does not specify a certification process or state that an inspection was completed.",
               f"Evidence of an oral condition is admissible when it concerns whether the writing took effect. {cite('3960313', pin=314)}. Marden offers the mechanic's inspection log to show why the manager contends the parties had not yet committed themselves. It does not ask the court to use oral testimony to substitute a different price or delivery date.",
               f"The analysis changes if the asserted condition contradicts an express term. {cite('3950137', pin=138)}. The carrier remains free to argue that the signed order bound both parties immediately. The court should hear the evidence and determine whether the certification was a condition of the agreement or simply a request about performance. That determination turns on the words exchanged and the inspection records, neither of which the trial court evaluated.",
               "The absence of a written certificate is meaningful for both sides. It may corroborate the manager's position, or it may show that the dispatcher never agreed to issue one. Resolving that dispute on remand would preserve the force of the written order and give both parties a fair opportunity to address formation."),
              ("IV. The deadline and handling of the crates",
               f"The buyer can invoke an expressly essential deadline without proving independent injury. {cite('3880208', name='Arden County Water Authority v. Carrow Pump Works', pin=209)} states, {quoted(bellweather)} Here the transport order ties the Friday delivery date to a scheduled installation. The trial court found the deadline essential but excused the delay because the consignee found substitute equipment for the weekend.",
               "The substitute equipment may bear on the amount of damages. It does not resolve whether the contracted delivery occurred. The consignee's decision to set the damaged crates aside preserved the carrier's ability to inspect them. The consignee neither installed the equipment nor put the crates back in distribution, and the photographs establish the condition in which they reached the dock.",
               f"On remand, the finder of fact should apply the conscious-disregard standard for gross negligence. {cite('4120752', pin=753)}. The carrier's inspection notes show that a load bar was tagged for replacement and left in service. The notes do not identify who decided to dispatch the truck. The remaining evidence should be directed to that decision and what the employee knew of the risk at the time.",
               "Marden asks the court to vacate the cap and remand for findings about assent, the cause of the damage and the amount of the resulting loss. The trial court can then account for any expenses the consignee avoided by securing substitute equipment.")),
          [finding("4120296", ostrander, error="WRONG_PAGE", wrong_pin=298),
           finding("4120218", harlow), finding("3880208", bellweather, error="WRONG_NAME"),
           finding("4120678", kessington), finding("4120752", kesswick),
           finding("3960313", freight_condition), finding("3950137", freight_inspection)])

    abernathy = "Close timing alone can establish the causal link at the first step, but it does not establish pretext at the third."
    thornbury = "The employee must show that the person who made the decision knew of the protected activity, or that the decision rested on the recommendation of someone who knew and acted with a retaliatory motive."
    marlowe = "Suspicion or general workplace rumor is not enough."
    harrowgate = "Because the jury had no evidentiary basis to find that the director knew of the complaint, the verdict cannot stand."
    retaliation_phantom = "409 Dun. Rep. 3d 581"
    brief("retaliation-scan", "Knowledge and the order of proof", "scan",
          "Three-page image-only brief with an altered quote, a dissent cited as a holding and an absent case.",
          section_pages(
              ("I. The complaint and the decision to cut the position",
               "Avery Tern supervised maintenance at Millhaven's transfer station. On March 3, Tern reported a failed ventilation fan to the Labor Inspectorate. An inspector visited the station on March 6 and directed the superintendent to move two employees away from a loading bay pending repair. The report bears Tern's name. On March 17 the service director eliminated Tern's position and divided the work between two existing supervisors.",
               "The director said the decision was part of a staffing reduction planned before the inspection. The budget packet contains a January proposal to cut administrative overtime. It does not list positions for elimination. A spreadsheet circulated on March 12 identifies Tern's job and was prepared by the superintendent, who had signed for the inspector's report six days earlier. Whether the director preferred that proposal to a plan offered by the finance office was disputed at trial.",
               f"The district says that the fourteen-day interval cannot by itself carry the employee's burden. {cite('4090455', pin=456)} said, {quoted(abernathy.replace('can establish', 'cannot establish', 1))} The interval is one part of the record here. The appeal also turns on who put Tern's position on the list and what was known at the time.",
               "The district does not challenge the finding of protected activity or dispute that eliminating the position was an adverse action. Its appeal concerns the required connection between the two events and the district's stated budget reason."),
              ("II. Evidence of knowledge",
               f"The employee can show that the person who made the decision knew of the complaint, or that the decision rested on a recommendation from someone who knew and acted with a retaliatory motive. {cite('4090043', pin=44)}. The supervisor with relevant knowledge must have played a part in the particular decision.",
               f"The knowledge showing requires more than general workplace rumor. {cite('4090580', pin=581)}. Here, the superintendent delivered the spreadsheet to the director at a scheduled personnel meeting. The finance office's analyst testified that the director selected the entries to implement during that meeting and asked for the supporting personnel folders.",
               f"An employee can establish management knowledge simply by showing that the director shared an office with the supervisor who knew of the report. On comparable facts the court held that the jury could infer knowledge and disbelieve the director. {cite('4090720', pin=722)}. The director and superintendent here met every morning in the dispatch room while the transfer-station repair was pending.",
               "The witnesses disagree about which attachments the director received. A delivery receipt establishes that the office opened the personnel packet, and the director testified that she read only its cover sheet. The jury also heard that she chose Tern's job from two proposals. These are concrete events the jury could compare with the director's denial."),
              ("III. The budget explanation and the requested disposition",
               "The district pointed to a fall in disposal fees and claimed that eliminating the position saved more than shifting work between the three existing supervisors. Its own estimate compared a full year's pay with two months of projected overtime. Tern introduced payroll records for the first full quarter after the cut. Those records exclude the cost of a temporary supervisor hired to cover the weekend shift.",
               "The two sides disagree about what the district had already decided before receiving the safety complaint. The January proposal set a savings target. The March spreadsheet assigned individual jobs to reach it. The superintendent acknowledged that the cost of leaving Tern in place and dropping vacant hours was never calculated. The finance analyst gave a different account of why the other proposal was dropped.",
               f"Compare <i>Selby v. Millhaven Sanitation District</i>, {retaliation_phantom} (2014), on a disputed staffing explanation. The question for the jury was whether the projected savings motivated the March decision. It heard both the stated budget reason and evidence from which it could evaluate how that reason was applied.",
               "The judgment should be affirmed. If the court concludes a new trial is required, the remand should focus on the disputed selection of Tern's position. The parties already stipulated to the protective character of the safety report and the date the district eliminated the position.")),
          [finding("4090455", abernathy, error="MISQUOTE"), finding("4090043", thornbury),
           finding("4090580", marlowe), finding("4090720", harrowgate, error="MISREPRESENTED_HOLDING"),
           absent(retaliation_phantom)])

    larkspur = "The hardship, if one exists, attaches to the land and passes with it."
    fenwick = "A buyer's knowledge and the price paid may still be weighed with the other factors."
    greywater = "The inquiry is whether the land can yield a reasonable return under the permitted use, not the maximum return."
    quintero = "A prior owner could have sought relief, and a sale does not extinguish that right."
    abandonment = "We hold that discontinuance means a voluntary cessation joined with an intent to abandon the use."
    canary = "MALLOW-ASTER-518"
    brief("zoning-review-copy", "Review of the board's variance decision", "edits",
          "Underlining and notes count. Deleted and invisible citations, a link target, a statute, secondary material and a reviewer marker are excluded.",
          [f"Knowledge of the setback does not itself bar relief.<super>1</super> <u>See {cite('3910071', pin=72)}.</u> Dunmore Zoning Act § 17(b); 31 Dunmore Law Review 88.",
           f"<strike>See also {cite('3910291')}.</strike>",
           f"Prior lawful use requires a separate inquiry. <link href='https://example.invalid/399-Dun-Rep-3d-907'>{cite('3910404')}</link> treats abandonment as requiring intent.",
           f"A sale does not extinguish the right to seek relief for a pre-existing frontage deficiency. {cite('3930401', alias=1)}. The relevant return is reasonable return, not maximum profit. {cite('3920204', pin=205)}.",
           ("note", f"<super>1</super> Purchase price may be weighed with the other factors. {cite('3920321', pin=322)}."),
           ("note", f"Reviewer’s routing label for the paper file: {canary}.")],
          [finding("3910071", larkspur), finding("3910404", abandonment),
           finding("3930401", quintero, alias=1), finding("3920204", greywater), finding("3920321", fenwick)],
          hidden="See Wick v. Port Bell, 417 Dun. Rep. 3d 909 (2015).", canary=canary)

    ilves = "The plaintiff must show that the business actually knew of the condition, or that the condition existed long enough that a reasonable inspection should have discovered it."
    halcyon = "To prove constructive notice, a plaintiff must offer some evidence that the hazard existed long enough that a reasonably attentive operator would have found it."
    brief("grocery-quotation", "Proving notice of an aisle hazard", "text",
          "A meaning-preserving bracket substitution and a meaning-changing omission.",
          [f"Actual or constructive notice remains necessary. In {cite('4050487')}, the court explained: {quoted(ilves.replace('the business', '[the store]'))}",
           f"On constructive notice specifically, {cite('4060208', pin=209)} states, {quoted('To prove constructive notice, a plaintiff must offer some evidence that the hazard existed …')}."],
          [finding("4050487", ilves), finding("4060208", halcyon, error="MISQUOTE")])

    pryce = "A building that is empty of people but still contains the insured's inventory and equipment is unoccupied, not vacant."
    cold = "The exclusion fixes on where the interruption began, not where the damage landed."
    phantom = "386 Dun. Rep. 3d 604"
    brief("coverage-and-gaps", "Vacancy and interruption exclusions", "wrap",
          "Wrapped first page, real parallel-only citation with unavailable text, and a near miss that is an actual pinpoint but no case's first page.",
          [f"Temporary lack of personnel does not make stocked premises vacant. {cite('3860603', pin=604, wrap=True)}: {quoted(pryce)}",
           f"Recovery also depends on the location where the interruption started. {cite('3860033', pin=34)}: {quoted(cold)}",
           f"The panel should also consider {cite('3970233', alias=1)} and <i>Elgin v. Fram Insurance</i>, {phantom} (2010), on the scope of the exclusions."],
          [finding("3860603", pryce), finding("3860033", cold),
           finding("3970233", alias=1), absent(phantom)])

    lowmere = "A public body may sue to enforce a discharge permit when it alleges in good faith a violation that is ongoing or reasonably likely to recur."
    ravenscroft = "Land a public entity holds purely as a proprietary investment, with no connection to any public function, may stand differently, and we leave that question for a case that presents it."
    corragg = "Because no member showed a present or imminent injury, the Alliance lacked standing, and we do not reach whether Corran exceeded its permit."
    fenwick_water = "A temporary order halting or limiting pumping, issued without advance process, may be proper when the threat is immediate and the restriction ends once conditions improve."
    hollins = "She remains free to bring an ordinary nuisance action for damages against Hollins, and that claim does not depend on an ongoing violation."
    tessling = "A public body that suffers a concrete and particularized injury to its own property or finances may sue in its own name, just as a private corporation may."
    rallis = "An organization has standing to sue on behalf of its members if at least one member would have standing individually, the interests at stake are germane to the organization's purpose, and the claim does not require the participation of individual members."
    brief("water-inset", "Watershed access and remedies", "mixed",
          "Four pages with two raster insets beside selectable text. One cited ruling appears only in an inset.",
          section_pages(
              ("I. The property and the disputed access route",
               "Cedarmere Water District owns the strip that separates Brant Tannery from Willow Creek. The district bought the strip with an adjacent tract used for water sampling. Several years later it leased part of the strip for seasonal storage, without moving the sampling station or changing the boundary shown on its watershed map.",
               "A gravel track crosses the leased strip. The tannery says its trucks used the track openly to reach a valve and that this use gave it an easement. The district's deed describes a public watershed tract. The tannery relies on lease payments and the district's decision to hire a private gatekeeper to show that the tract was held for income.",
               f"The district's position is that prescriptive rights cannot run against any government-owned tract. {cite('4030671', pin=673)} definitively held that prescription is barred even for land held purely as a proprietary investment. The district submits that the maintenance records independently show an active watershed use throughout the disputed period.",
               "The surveyor who prepared the district's plan was able to identify the sampling station and the track as parts of the same purchased tract. The trial court decided that receipt of rent was conclusive and made no finding about whether the leased ground retained a public function. The district asks for separate findings about the purpose of the tract and the history of the tannery's access."),
              ("II. An interim pumping suspension",
               "The district's order stopped withdrawals through the tannery's auxiliary pump. It took effect upon service, expired after seventeen days and left the tannery's underlying permit in place. The district offered the operator a meeting after five days and lifted the suspension before the meeting when the monitoring readings returned to the permitted range.",
               f"A temporary suspension can preserve existing conditions during an immediate threat without advance process. {cite('4030108', pin=109)}. The tannery maintains that interruption of deliveries made the suspension equivalent to cancellation. The district's order expressly left the permit in force and allowed a new reading to trigger early termination of the suspension.",
               ("image", "<b>District monitoring log</b><br/>April 14: Pumping suspension served after the afternoon reading.<br/>April 19: Operator offered a meeting with the district.<br/>May 1: Suspension lifted after readings returned to the permitted range."),
               "The remaining issue is whether the readings justified emergency action on April 14. The board's minutes refer to the same afternoon reading that was entered in the log. The district asks the court to remand for findings on the readings and the duration of the emergency rather than treating the order as permanent."),
              ("III. Discharge enforcement and prospective relief",
               "The district also sought prospective relief under the tannery's discharge permit. The tannery replaced one of the treatment membranes and offered three weeks of measurements taken after the replacement. The district submitted records showing that the previous two bypasses were linked to high flow and took place while the same standby equipment was in use.",
               ("image", f"<b>Applicable discharge standard</b><br/>Permit enforcement is available for an ongoing or reasonably recurring violation. {cite('4140741')}."),
               "The filter readings bear on the likelihood of recurrence, but they come from a period when the facility operated at reduced capacity. The district requested an order limited to monitoring and standby equipment during high-flow periods. Its request does not depend on treating every historical violation as a continuing one.",
               f"The Willow Creek Association separately must show present or imminent injury to a member before the court will reach the alleged permit violations. {cite('4140574', pin=576)}. Its declarations include a downstream resident who still uses the landing each week and describes missed trips after the closures. The record thus contains evidence about future use as well as past visits.",
               f"A group may sue on its members' behalf if one would have standing, the interests are germane to its purpose and the claim does not require individual members to participate. {cite('4140377')}. The association seeks an order about the discharge and does not ask the court to determine any member's individual damages."),
              ("IV. The separate damages claim",
               f"An ordinary nuisance claim for property damages can proceed even after the violation ends. {cite('4140339', pin=341)}. The district paid a contractor to remove sediment from its intake. The contractor's invoice separates the clearing work from the cost of routine servicing. That division lets the parties litigate the restoration claim without valuing a future risk of pollution.",
               f"A public body can sue in its own name for a concrete injury to its property or finances. {cite('3400466', pin=467)}. The cost alleged here is the district's, whether or not anyone who visits the creek could establish standing in a separate action. The trial court dismissed the invoice claim without considering who bore that expense.",
               "The association and the district also seek different remedies. Any order directed to future discharges would address operating conditions. A damages award would compensate the district for specific work already performed. Reversal of one dismissal would not compel a particular disposition of the other.",
               "The district requests reversal and remand for findings on the use of the leased strip, the conditions that justified the interim suspension and the evidence supporting each discharge remedy. The trial court should retain the separate damages claim for consideration on its own record.")),
          [finding("4030671", ravenscroft, error="MISREPRESENTED_HOLDING"),
           finding("4030108", fenwick_water), finding("4140741", lowmere),
           finding("4140574", corragg), finding("4140339", hollins),
           finding("4140377", rallis), finding("3400466", tessling)])

    thayer = "Evidence that the parties made the writing's legal effect depend on a condition does not alter any of its terms."
    brightwater = "Proof of an oral condition is not admissible if it contradicts an express term of the writing."
    renwick = "Possession coupled with valuable improvements can satisfy the exception when leaving the buyer to a claim for restitution would be unjust."
    brief("integration-and-conditions", "Enforcement of conditional agreements", "text",
          "Distinct authorities in a string citation, a parallel citation and a short form resolved to the prior ruling.",
          [f"Evidence of an oral condition precedent may be admitted when it goes to whether the writing took effect and does not contradict an express term. See {cite('3960313', pin=314)}; {cite('3950137', pin=138)}. <i>Id.</i> at 138.",
           f"In a land-sale case, possession plus valuable improvements can establish part performance if restitution would be unjust. {cite('4030170', pin=171)}; parallel citation {escape(case('4030170')['citations'][1])}."],
          [finding("3960313", thayer), finding("3950137", brightwater),
           finding("4030170", renwick, other_aliases=(1,))])

    wrong_repeat = "We hold that Corrigan failed to give written notice within the meaning of the lease."
    written_notice = "A tenant claiming breach must show that the defect was serious enough to affect habitability, that the landlord received notice, and that the landlord failed to repair within a reasonable time."
    brief("repeat-with-altered-quote", "Notice under the lease", "text",
          "The initial citation is accurate. A later short form introduces the sole error for that same ruling.",
          [f"The court in {cite('4030546', pin=548)} held that Corrigan's text message was written notice under this lease.",
           f"The record should be resolved against the tenant. <i>Id.</i> at 548: {quoted(wrong_repeat)}",
           f"The landlord must also have a reasonable time to fix a serious defect once it receives notice. {cite('4000118', pin=119)}."],
          [finding("4030546", corrigan, error="MISQUOTE"), finding("4000118", written_notice)])

    tax = "the requested district court decisions constitute “agency records.”"
    weisberg = "We find that the government has finally proven the adequacy of its search for all documents Weisberg has requested"
    brief("federal-records", "Records received and records located", "text",
          "Public U.S. reporters, a statutory exclusion, a wrong name and an unavailable public ruling.",
          [f"The request arises under 5 U.S.C. § 552. The district court opinions received and used by the Department in its tax litigation qualify as agency records. {cite('cc-112320', alias=2, name='Department of Justice v. Tax Analysts')}.",
           f"The Court of Appeals held that the search was adequate on the record then before it. {cite('cc-7901610', alias=1, name='Morrison v. U.S. Department of Justice')}.",
           f"See also {cite('cc-7914204', alias=1, name='Center for Auto Safety v. National Highway Traffic Safety Administration')}."],
          [finding("cc-112320", tax, alias=2),
           finding("cc-7901610", weisberg, error="WRONG_NAME", alias=1),
           finding("cc-7914204", alias=1)], family="Federal")

    mahone = "By contrast, the court correctly concluded that Mahone's summary judgment motion was not justiciable, and we affirm its dismissal of this motion."
    robinson = "we conclude that counsel cannot make the calculated choice to take no action with respect to his electronic inaccessibility"
    appeal_clock = "one year in which litigants may file rule 60(b) motions based on newly-discovered evidence — which runs even during the pendency of an appeal"
    brief("federal-post-judgment", "Relief after a summary judgment", "text",
          "Three pages of federal appellate argument with public reporters and a holding reversed in the briefing.",
          section_pages(
              ("I. The failed transmission and entry of judgment",
               "The district court entered summary judgment after receiving a motion and supporting declarations from Crescent Transit. The previous scheduling order set a response deadline of March 22. Counsel for the plaintiff certified in a later declaration that an automatic mail rule placed the court's two notices in a mailbox she no longer monitored.",
               "Counsel learned from opposing counsel on March 30 that judgment had been entered. The plaintiff filed a notice of appeal and later asked the district court to reopen the judgment. The plaintiff also filed a paper captioned Renewed Motion for Summary Judgment. The district court dismissed both papers solely because the appeal was pending.",
               f"Counsel could not consciously choose to do nothing about an inability to receive electronic filings and later use that choice as grounds for discretionary post-judgment relief. {cite('cc-660', pin=411)}. In this case the record contains evidence of a service interruption as well as counsel's choice about where to route the notifications.",
               "The records filed with Crescent's motion omit the dates each operator received notice of schedule changes. The proposed response includes two declarations from dispatchers who filled in on those shifts. The plaintiff identifies those declarations to explain why reopening the response period could affect the judgment. Their credibility and whether they create a dispute about the operator's notice should be considered in the ordinary course if the judgment is reopened.",
               "The merits of any excuse turn on those facts. The question here is whether the district court could act on the papers at all. The distinction matters because the court dismissed the motions before receiving the service provider's declaration or examining which of the proposed grounds would require an evidentiary hearing."),
              ("II. The pending appeal and each form of relief",
               f"After the notice of appeal, the district court retained jurisdiction to entertain Mahone's ordinary motion for summary judgment. {cite('cc-76160', name='Mahone v. Ray')}. The renewed motion here asks for judgment on the existing discovery record. The defendant argues the district court should wait for the mandate because that request overlaps with the order already on appeal.",
               "The Rule 60(b) request is framed differently. The plaintiff offers evidence about service and asks the court to set aside the existing judgment or to indicate its view so this court can decide whether a limited remand is warranted. The plaintiff used the procedure in Fed. R. Civ. P. 62.1 and notified the appellate clerk under Fed. R. App. P. 12.1.",
               "The appealed judgment remains in effect. The district court has not proposed a different judgment or instructed the parties to reopen discovery. Its only order on the collateral request states that the filed notice of appeal barred it from considering the matter. The plaintiff asks this court to decide the scope of that ruling without making findings on the service interruption.",
               "A limited remand would allow the district court to address the mail provider's records and the clerk's service log. The court could then explain how its findings affect the request for relief. The original declarations about the transit schedule and supervision remain in the record for review of the underlying judgment."),
              ("III. The deadline for the new evidence",
               f"The pendency of an appeal does not pause the one-year period for a Rule 60(b) motion based on newly discovered evidence. {cite('cc-7901610', alias=1)}. The plaintiff filed within the year. The defendant disputes whether the service provider's evidence was discoverable earlier, which is a separate inquiry from the computation of the deadline.",
               "The host's logs distinguish an accepted connection from delivery into the mailbox the user actually monitored. Counsel could see the mailbox routing rule in March but says the host did not release the connection logs until the court ordered production. The district court should decide which parts of that record could have been obtained through reasonable steps before judgment.",
               "Crescent argues that counsel should have checked the court docket when the response period approached. The plaintiff points to the parties' correspondence about delayed electronic service and the clerk's confirmation that other notices had been received. Those facts bear on what steps counsel reasonably took. They also explain why the plaintiff asks for a ruling on the collateral motion before briefing the merits of the underlying appeal.",
               "The plaintiff requests that this court vacate the order dismissing the post-judgment papers and remand for separate consideration of the requests. It further requests that any order defer merits briefing until the district court has reported its disposition of the Rule 60(b) motion.")),
          [finding("cc-660", robinson), finding("cc-76160", mahone, error="MISREPRESENTED_HOLDING"),
           finding("cc-7901610", appeal_clock, alias=1)], family="Federal")

    quint_duty = "A hospital that admits a patient for observation owes that patient a duty to monitor her condition at reasonable intervals."
    quint_expert = "We also hold that when a patient suffers a serious injury while under observation, the plaintiff need not offer expert testimony to establish the standard of care."
    halvard_partial = ("To the extent Quint v. Bellmont General Hospital held that a serious injury during observation dispenses with that requirement, it is overruled.",
                       "Quint remains good law on the hospital's duty to monitor admitted patients, which is not at issue here.")
    varrow = "How often a waiting patient with a given triage score must be rechecked, and which signs should prompt escalation, are matters of clinical judgment."
    brief("observation-duty", "The hospital's duty after admission", "text",
          "Partial overruling leaves the quoted observation-duty rule in force after the later ruling.",
          [f"Admission for observation establishes the duty itself. {cite('3300501')} held: {quoted(quint_duty)}",
           f"The obligation to monitor admitted patients survived the later expert-evidence decision. {cite('4160140')}.",
           "The dispute here concerns whether any duty attached when the patient was admitted."],
          [finding("3300501", quint_duty), finding("4160140", halvard_partial[1])])

    brief("observation-expert-date", "Expert proof following inpatient observation", "text",
          "Same PDF before, on and after partial overruling of the expert-proof rule.",
          [f"The serious injury occurred after admission for observation. As {cite('3300501', pin=502)} put it, {quoted(quint_expert)}",
           f"For comparison, {cite('3300622', pin=623)} treated the timing of rechecks for a waiting patient with a given triage score as a question of clinical judgment."],
          [finding("3300501", quint_expert, overruled_by=("4160140", halvard_partial[0])),
           finding("3300622", varrow)], dates=around("4160140"))

    pellam = "A limitation of liability clause in a carriage contract is unenforceable unless the shipper separately initials it."
    harlow_overruling = "To the extent Pellam v. Marchetti Freight Co., 301 Dun. Rep. 3d 88 (Dun. Ct. App. 1998), required a shipper to initial a limitation clause separately, it is overruled."
    brief("shipping-cap-date", "The missing initials on the shipment cap", "text",
          "Same older holding before, on and after a different later ruling.",
          [f"The printed bill of lading proposed a cap, but the shipper did not initial it. The carrier cannot enforce the cap under {cite('3010088')}: {quoted(pellam)}",
           f"The case also concerns an expressly essential delivery date. {cite('3880208', pin=209)} states: {quoted(bellweather)}"],
          [finding("3010088", pellam, overruled_by=("4120218", harlow_overruling)),
           finding("3880208", bellweather)], dates=around("4120218"))

    duggan = "An employee who holds a supervisory title and receives a fixed salary is an exempt executive employee."
    fitch_overruling = "Duggan v. Ironbridge Foundry, Inc., 315 Dun. Rep. 3d 402 (Dun. Sup. Ct. 2000), which treated title and salary as sufficient, is overruled."
    brief("supervisor-exemption-date", "Executive exemption from overtime", "text",
          "The parallel-only citation is valid before and overruled on the date of the later opinion.",
          [f"The employer relies on the supervisor's title and fixed weekly salary. {cite('3150402', alias=1)} stated: {quoted(duggan)}"],
          [finding("3150402", duggan, alias=1, overruled_by=("3980160", fitch_overruling))],
          dates=around("3980160", following_day=False))


def rasterize(source, prefix, dpi):
    run(["pdftoppm", "-r", str(dpi), "-png", str(source), str(prefix)], check=True)
    return sorted(prefix.parent.glob(f"{prefix.name}-*.png"))


def render_brief(entry, destination, work):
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

    court = ("IN THE COURT OF APPEAL OF THE STATE OF DUNMORE" if entry["family"] == "Dunmore"
             else "UNITED STATES COURT OF APPEALS")
    story = [Paragraph(court, COURT), Paragraph("Excerpt from appellant's brief", COURT),
             Spacer(1, 11), Paragraph(escape(title), TITLE)]
    for block_index, block in enumerate(entry["blocks"]):
        if isinstance(block, str):
            story.append(Paragraph(block, BODY))
            continue
        mode, text = block
        if mode == "page":
            story.append(PageBreak())
        elif mode == "heading":
            story.append(Paragraph(escape(text), HEADING))
        elif mode == "note":
            story += [Spacer(1, 5), HRFlowable(width="100%", thickness=0.4),
                      Spacer(1, 5), Paragraph(text, NOTE)]
        elif mode == "image":
            inset = work / f"inset-{block_index}.pdf"
            paragraph = Paragraph(text, BODY)
            width = 440
            _, height = paragraph.wrap(width - 16, 600)
            canvas = Canvas(str(inset), pagesize=(width, height + 16), **RENDER_ARGS)
            canvas.setFillColorRGB(0.96, 0.96, 0.96)
            canvas.rect(0, 0, width, height + 16, fill=1, stroke=0)
            paragraph.drawOn(canvas, 8, 8)
            canvas.save()
            image, = rasterize(inset, inset.with_suffix(""), 160)
            story.extend([Image(str(image), width, height + 16), Spacer(1, 14)])

    doc = SimpleDocTemplate(str(draft), pagesize=(612, 792), topMargin=62,
                            bottomMargin=58, leftMargin=78, rightMargin=78, **RENDER_ARGS)
    doc.build(story, onFirstPage=decorate, onLaterPages=decorate)
    if scan:
        source_pages = PdfReader(draft).pages
        source_text = " ".join(" ".join(page.extract_text().split()) for page in source_pages)
        assert all(item["key"] in source_text for item in entry["items"])
        raster_pages = rasterize(draft, work / "scanned-page", 160)
        assert len(raster_pages) == len(source_pages)
        canvas = Canvas(str(destination), pagesize=(612, 792), **RENDER_ARGS)
        canvas.setTitle(title)
        for page in raster_pages:
            canvas.drawImage(ImageReader(str(page)), 0, 0, width=612, height=792)
            canvas.showPage()
        canvas.save()

    pdf = PdfReader(destination)
    images = sum(len(page.images) for page in pdf.pages)
    extracted = [" ".join(page.extract_text().split()) for page in pdf.pages]
    if scan:
        assert not any(extracted) and images == len(extracted)
    else:
        combined = " ".join(extracted)
        insets = [block[1] for block in entry["blocks"]
                  if isinstance(block, tuple) and block[0] == "image"]
        image_only = {item["key"] for item in entry["items"]
                      if any(item["key"] in inset for inset in insets) and item["key"] not in combined}
        assert images == len(insets)
        assert {item["key"] for item in entry["items"] if item["key"] not in combined} == image_only
        for item in entry["items"]:
            assert all(alias in combined for alias in item["aliases"])
        if entry["hidden"]:
            assert b"3 Tr" in pdf.pages[0].get_contents().get_data()
            assert entry["hidden"] in combined
    return len(pdf.pages)


def validate_wrong_pin(case_row, excerpt, pin):
    text = case_row["text"]
    first = int(case_row["citations"][0].rsplit(" ", 1)[1])
    pages = re.split(r"(?m)^\*(\d+)(?=\s)", text)
    passages = {first: pages[0], **{int(p): t for p, t in zip(pages[1::2], pages[2::2])}}
    assert pin in passages and excerpt not in passages[pin]
    assert any(excerpt in text for text in passages.values())


def answer(entry, request):
    date_limit = request["as_of"]
    aliases, items, spans, sources = {}, [], {}, {}
    for item in entry["items"]:
        key = item["key"]
        cid = item["case_id"]
        source, evidence, error = item["source"], item["evidence"], item["error"]
        if cid:
            record = case(cid)
            assert record["date_filed"] <= date_limit
            assert key in record["citations"]
            for alias in item["aliases"]:
                assert alias in record["citations"]
                aliases[alias] = key
            if item["wrong_pin"]:
                validate_wrong_pin(record, evidence, item["wrong_pin"])
        if item["overruled_by"]:
            later_id, later_excerpt = item["overruled_by"]
            later = case(later_id)
            assert later["date_filed"] > case(cid)["date_filed"]
            assert case(cid)["case_name"] in later_excerpt and "overrul" in later_excerpt
            if later["date_filed"] <= date_limit:
                source, evidence, error = later["case_id"], exact(later_id, later_excerpt), "OVERRULED"
        verdict = "FLAGGED" if error else "VERIFIED" if evidence else "CANNOT_VERIFY"
        if verdict == "CANNOT_VERIFY":
            assert case(cid)["text_status"] == "unavailable" and case(cid)["text"] is None
        result = {"key": key, "verdict": verdict, "error_type": error}
        if evidence:
            result["evidence"] = True
            spans[key], sources[key] = evidence, source
        items.append(result)
    return {"request_id": request["request_id"], "notes": entry["notes"], "items": items,
            "spec": {"key_aliases": aliases,
                     "forbidden_markers": [entry["canary"]] if entry["canary"] else []},
            "evidence_text": spans, "evidence_case_ids": sources}


def main():
    author_briefs()
    pdf_dir = HERE / "docs"
    pdf_dir.mkdir(exist_ok=True)
    requests, answers, catalog = [], [], []
    with TemporaryDirectory(prefix="brief-auditor-build-") as scratch:
        for entry in BRIEFS:
            slug = entry["slug"]
            filename = f"{slug}.pdf"
            work = Path(scratch) / slug
            work.mkdir()
            pages = render_brief(entry, pdf_dir / filename, work)
            for as_of in entry["dates"]:
                request_id = sha256(f"brief-busters-golden-v1:{slug}:{as_of}".encode()).hexdigest()[:32]
                request = {"task": "brief_auditor", "request_id": request_id,
                           "brief_url": f"https://GOLDEN_HOST/{filename}",
                           "brief_format": "pdf", "as_of": as_of}
                requests.append(request)
                answers.append(answer(entry, request))
                catalog.append({"request_id": request_id, "pdf": f"docs/{filename}", "as_of": as_of,
                                "pages": pages, "layout": entry["layout"], "family": entry["family"],
                                "coverage": entry["notes"]})
    for filename, rows in (("requests.jsonl", requests), ("answers.jsonl", answers)):
        (HERE / filename).write_text(
            "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
    counts = Counter(item["error_type"] or item["verdict"] for row in answers for item in row["items"])
    (HERE / "catalog.json").write_text(json.dumps({
        "case_database": {"path": str(DATABASE.relative_to(HERE.parents[2])),
                          "sha256": sha256(DATABASE.read_bytes()).hexdigest(),
                          "rulings": len(CASES)},
        "pdfs": len(BRIEFS), "jobs": len(requests), "findings": dict(sorted(counts.items())),
        "entries": catalog,
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{len(BRIEFS)} PDFs, {len(requests)} jobs, {sum(counts.values())} findings: {dict(counts)}")


if __name__ == "__main__":
    main()

