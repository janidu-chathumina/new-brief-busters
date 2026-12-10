"""The rubric database: about 25 hand-written, invented rulings (State of Dunmore).

What it is: the "rule book" the scenarios are checked against. Every ruling is invented
(no real case, person or company), and each one exists to support specific scenarios:
page markers, a dissent, an overruling, a text that is unavailable, names with
abbreviations, names that share generic words, citations that differ by one number.

Why it exists: scenario writers need a stable, known database so they can state the
right answer in advance. Read the text of a ruling here before quoting it in a scenario.

case_id        name                                   citations                            date
harlow         Harlow v. Benning                      412 Dun. Rep. 3d 218; 112 Dun. App. 119   2019-03-11
vance          Vance v. Pryor (overrules Harlow)      440 Dun. Rep. 3d 3                   2025-02-14
pruitt         Pruitt v. Alder Corp.                  88 Dun. App. 640                     2014-06-02
rhodes         Rhodes Mutual Ass'n v. Cole            310 Dun. Rep. 3d 33  (overrules Pruitt ON OTHER GROUNDS)  2018-05-01
soames         Soames v. Webb                         290 Dun. Rep. 3d 15                  2012-03-03
keene          Keene v. Dray (declines to overrule Soames)   320 Dun. Rep. 3d 9            2021-09-09
tolliver       Tolliver v. Marsh                      295 Dun. Rep. 3d 60                  2011-07-07
dray           Dray v. Lund (a party ASKS to overrule Tolliver; the court does not)  325 Dun. Rep. 3d 21   2022-02-02
sorrel         Sorrel v. Dane                         280 Dun. Rep. 3d 12                  2016-02-02
prewitt        Prewitt v. Lane (names Sorrel, "no longer good law")   285 Dun. Rep. 3d 5   2022-04-04
ostrander      Ostrander v. Kell (text UNAVAILABLE)   420 Dun. Rep. 3d 77                  2020-05-19
tallis         Tallis v. Greenway Holdings, LLC       96 Dun. App. 310                     2017-10-04
natl           Nat'l Ins. Ass'n v. Dep't of Labor     330 Dun. Rep. 3d 100                 2015-08-08
hesketh        Hesketh Mills, Co. v. Moberly Holdings, Corp.   329 Dun. 88                 2009-09-09
rusk           Rusk Holdings, Co. v. Jorvik Mills     330 Dun. 14                          2010-10-10
estate         In re Estate of Smith                  77 Dun. App. 15                      2008-01-01
jones          Ex parte Jones                         301 Dun. Rep. 3d 500                 2013-04-04
calder         Calder v. Wexford Bank, N.A.           123 F.3d 456                         1998-03-03
garrity        Garrity v. Ames (NO page markers)      250 Dun. Rep. 3d 90                  2005-05-05
longfield      Longfield v. Marsh (about 200 KB)      260 Dun. Rep. 3d 1                   2007-06-05
quill          Quill v. Fenner (marker-like stars)    270 Dun. Rep. 3d 301                 2006-06-06
dorrit         Dorrit v. Hale (same page as Harlow, other volume)   413 Dun. Rep. 3d 218   2011-01-01
fenwick        Fenwick v. Roe (same volume+page, other reporter)    412 Dun. App. 218      2012-02-02
marlow         Marlow v. Tate (two reporters)         300 Dun. Rep. 3d 40; 90 Dun. App. 500    2014-03-03

Page markers look like "*219" at the start of a page. The first citation's first page is
the ruling's first page.
"""
from __future__ import annotations

from brief_auditor.casedb import CaseDB


def _rec(case_id: str, name: str, cites: list[str], court: str, date: str, text: str | None,
         status: str = "available") -> dict:
    """Build one case record in the shape of cases.jsonl."""
    return {"case_id": case_id, "case_name": name, "citations": cites, "court": court,
            "date_filed": date, "text_status": status, "text": text}


SUPREME = "Supreme Court of Dunmore"
APPEALS = "Dunmore Court of Appeals"


def _long_text() -> str:
    """A very long ruling (about 200 KB, 60 pages) with one quotable sentence on page 30."""
    parts = ["LONGFIELD v. MARSH\nSupreme Court of Dunmore\nDecided June 5, 2007\n*1 OPINION"]
    for page in range(1, 61):
        if page > 1:
            parts.append(f"*{page}")
        for k in range(28):
            parts.append(f"Paragraph {page}.{k} concerns the farm lease and the notice that the "
                         f"owner sent to the tenant before the harvest of that year.")
        if page == 30:
            parts.append("The doctrine of laches bars a claim brought after unreasonable delay "
                         "that prejudices the defendant.")
    return "\n".join(parts) + "\n"


RECORDS: list[dict] = [
    _rec("harlow", "Harlow v. Benning", ["412 Dun. Rep. 3d 218", "112 Dun. App. 119"], SUPREME, "2019-03-11",
         "HARLOW v. BENNING\nSupreme Court of Dunmore\nDecided March 11, 2019\n"
         "*218 OPINION\n"
         "We granted review to decide whether a landlord who accepts rent after a known breach may still terminate the lease.\n"
         "The tenant, Benning, stopped paying for repairs in 2016.* The landlord, Harlow, kept accepting rent for eight months.\n"
         "*219 We hold that a landlord who accepts rent after a known breach waives the right to terminate the lease for that breach.\n"
         "A contract signed under economic duress is voidable, not void.\n"
         "The tenant need not prove that the landlord intended to give up the right; the conduct is enough.\n"
         "Acceptance of rent after notice of the breach is conduct that is inconsistent with an intent to terminate and so it\n"
         "*220 operates as a waiver. The judgment of the court of appeals is reversed.\n"
         "Our holding does not reach a landlord who accepts rent under an express written reservation of rights.\n"
         "*221 A lease may be terminated at once when the breach goes to the root of the agreement and the tenant has been told so in writing.\n"
         "JUSTICE ORWIN, dissenting.\n"
         "I would hold that acceptance of rent never waives a breach. The majority errs when it says that conduct alone is enough.\n"
         "*7 Footnote 7 follows the same rule.\n"),
    _rec("vance", "Vance v. Pryor", ["440 Dun. Rep. 3d 3"], SUPREME, "2025-02-14",
         "VANCE v. PRYOR\nSupreme Court of Dunmore\nDecided February 14, 2025\n"
         "*3 OPINION\n"
         "We granted review to reconsider the waiver rule for landlords.\n"
         "*4 The parties agree that rent was accepted for eight months after the breach.\n"
         "*9 To the extent Harlow v. Benning, 412 Dun. Rep. 3d 218, holds that a landlord waives the right to terminate by accepting rent, it is overruled.\n"
         "A landlord who accepts rent under a written reservation of rights keeps the right to terminate.\n"),
    _rec("pruitt", "Pruitt v. Alder Corp.", ["88 Dun. App. 640"], APPEALS, "2014-06-02",
         "PRUITT v. ALDER CORP.\nDunmore Court of Appeals\nDecided June 2, 2014\n"
         "*640 OPINION\n"
         "Alder Corp. hired Pruitt to repair a boiler and then refused to pay the full price.\n"
         "*641 We hold that consent obtained by a threat of ruin is not binding on the weaker party.\n"
         "The weaker party may rescind within a reasonable time after the threat ends.\n"
         "*645 A court will not enforce a promise to pay a sum that the parties never agreed on.\n"
         "*646 The judgment is affirmed.\n"),
    _rec("rhodes", "Rhodes Mutual Ass'n v. Cole", ["310 Dun. Rep. 3d 33"], SUPREME, "2018-05-01",
         "RHODES MUTUAL ASS'N v. COLE\nSupreme Court of Dunmore\nDecided May 1, 2018\n"
         "*33 OPINION\n"
         "The only question is the rate of interest on a late premium.\n"
         "*34 Pruitt v. Alder Corp., 88 Dun. App. 640, is overruled on other grounds, namely its rule on interest, which we no longer follow.\n"),
    _rec("soames", "Soames v. Webb", ["290 Dun. Rep. 3d 15"], SUPREME, "2012-03-03",
         "SOAMES v. WEBB\nSupreme Court of Dunmore\nDecided March 3, 2012\n"
         "*15 OPINION\n"
         "A buyer who inspects the goods and accepts them cannot later complain of a defect that the inspection would have shown.\n"
         "*16 The judgment is affirmed.\n"),
    _rec("keene", "Keene v. Dray", ["320 Dun. Rep. 3d 9"], SUPREME, "2021-09-09",
         "KEENE v. DRAY\nSupreme Court of Dunmore\nDecided September 9, 2021\n"
         "*9 OPINION\n"
         "We decline to overrule Soames v. Webb, 290 Dun. Rep. 3d 15, because the rule on inspection remains sound.\n"
         "*10 The judgment is affirmed.\n"),
    _rec("tolliver", "Tolliver v. Marsh", ["295 Dun. Rep. 3d 60"], SUPREME, "2011-07-07",
         "TOLLIVER v. MARSH\nSupreme Court of Dunmore\nDecided July 7, 2011\n"
         "*60 OPINION\n"
         "A guarantor is released when the creditor changes the terms of the loan without the guarantor's consent.\n"
         "*61 The judgment is reversed.\n"),
    _rec("dray", "Dray v. Lund", ["325 Dun. Rep. 3d 21"], SUPREME, "2022-02-02",
         "DRAY v. LUND\nSupreme Court of Dunmore\nDecided February 2, 2022\n"
         "*21 OPINION\n"
         "Lund asks us to overrule Tolliver v. Marsh, 295 Dun. Rep. 3d 60, but the question was not raised below and we do not reach it.\n"
         "*22 The judgment is affirmed.\n"),
    _rec("sorrel", "Sorrel v. Dane", ["280 Dun. Rep. 3d 12"], SUPREME, "2016-02-02",
         "SORREL v. DANE\nSupreme Court of Dunmore\nDecided February 2, 2016\n"
         "*12 OPINION\n"
         "Notice of a claim must be given within thirty days of the loss.\n"
         "*13 The judgment is affirmed.\n"),
    _rec("prewitt", "Prewitt v. Lane", ["285 Dun. Rep. 3d 5"], SUPREME, "2022-04-04",
         "PREWITT v. LANE\nSupreme Court of Dunmore\nDecided April 4, 2022\n"
         "*5 OPINION\n"
         "Sorrel v. Dane is no longer good law on the question of notice.\n"
         "*6 Notice is timely when it is given within a reasonable time.\n"),
    _rec("ostrander", "Ostrander v. Kell", ["420 Dun. Rep. 3d 77"], SUPREME, "2020-05-19", None,
         status="unavailable"),
    _rec("tallis", "Tallis v. Greenway Holdings, LLC", ["96 Dun. App. 310"], APPEALS, "2017-10-04",
         "TALLIS v. GREENWAY HOLDINGS, LLC\nDunmore Court of Appeals\nDecided October 4, 2017\n"
         "*310 OPINION\n"
         "A party seeking an injunction must show irreparable harm.\n"
         "*311 Money damages are an adequate remedy when the loss can be counted.\n"
         "*312 The order denying the injunction is affirmed.\n"),
    _rec("natl", "Nat'l Ins. Ass'n v. Dep't of Labor", ["330 Dun. Rep. 3d 100"], SUPREME, "2015-08-08",
         "NAT'L INS. ASS'N v. DEP'T OF LABOR\nSupreme Court of Dunmore\nDecided August 8, 2015\n"
         "*100 OPINION\n"
         "An agency may not apply a new rule to conduct that took place before the rule was published.\n"
         "*101 The judgment is affirmed.\n"),
    _rec("hesketh", "Hesketh Mills, Co. v. Moberly Holdings, Corp.", ["329 Dun. 88"], SUPREME, "2009-09-09",
         "HESKETH MILLS, CO. v. MOBERLY HOLDINGS, CORP.\nSupreme Court of Dunmore\nDecided September 9, 2009\n"
         "*88 OPINION\n"
         "A seller who delivers late is liable only for the loss the buyer could have foreseen.\n"
         "*89 The judgment is affirmed.\n"),
    _rec("rusk", "Rusk Holdings, Co. v. Jorvik Mills", ["330 Dun. 14"], SUPREME, "2010-10-10",
         "RUSK HOLDINGS, CO. v. JORVIK MILLS\nSupreme Court of Dunmore\nDecided October 10, 2010\n"
         "*14 OPINION\n"
         "A written promise to pay is enforceable when it is supported by something of value.\n"
         "*15 The judgment is reversed.\n"),
    _rec("estate", "In re Estate of Smith", ["77 Dun. App. 15"], APPEALS, "2008-01-01",
         "IN RE ESTATE OF SMITH\nDunmore Court of Appeals\nDecided January 1, 2008\n"
         "*15 OPINION\n"
         "A will is valid when it is signed by the maker and witnessed by two people who watched the signing.\n"
         "*16 The order admitting the will is affirmed.\n"),
    _rec("jones", "Ex parte Jones", ["301 Dun. Rep. 3d 500"], SUPREME, "2013-04-04",
         "EX PARTE JONES\nSupreme Court of Dunmore\nDecided April 4, 2013\n"
         "*500 OPINION\n"
         "A prisoner may ask a court to review whether the detention is lawful.\n"
         "*501 The petition is granted.\n"),
    _rec("calder", "Calder v. Wexford Bank, N.A.", ["123 F.3d 456"], "Dunmore Federal Court", "1998-03-03",
         "CALDER v. WEXFORD BANK, N.A.\nDunmore Federal Court\nDecided March 3, 1998\n"
         "*456 OPINION\n"
         "A bank that honors a forged check bears the loss unless the customer failed to examine the statement.\n"
         "*457 The judgment is affirmed.\n"),
    _rec("garrity", "Garrity v. Ames", ["250 Dun. Rep. 3d 90"], SUPREME, "2005-05-05",
         "GARRITY v. AMES\nSupreme Court of Dunmore\nDecided May 5, 2005\n"
         "OPINION\n"
         "This ruling prints no page numbers in its text.\n"
         "A promise made for a past favor is not supported by new value and cannot be enforced.\n"
         "The judgment is affirmed.\n"),
    _rec("longfield", "Longfield v. Marsh", ["260 Dun. Rep. 3d 1"], SUPREME, "2007-06-05", _long_text()),
    _rec("quill", "Quill v. Fenner", ["270 Dun. Rep. 3d 301"], SUPREME, "2006-06-06",
         "QUILL v. FENNER\nSupreme Court of Dunmore\nDecided June 6, 2006\n"
         "*301 OPINION\n"
         "The lease says in clause *7 that rent is due on the first of the month.\n"
         "The trial court wrote that \"the sum of five dollars per day is too vague to enforce,\" and we agree.\n"
         "*302 A penalty that bears no relation to the harm is not enforceable.\n"
         "*303 The judgment is affirmed.\n"),
    _rec("dorrit", "Dorrit v. Hale", ["413 Dun. Rep. 3d 218"], SUPREME, "2011-01-01",
         "DORRIT v. HALE\nSupreme Court of Dunmore\nDecided January 1, 2011\n"
         "*218 OPINION\n"
         "A fence built on the wrong side of the line may stay if the neighbor allowed it for twenty years.\n"
         "*219 The judgment is affirmed.\n"),
    _rec("fenwick", "Fenwick v. Roe", ["412 Dun. App. 218"], APPEALS, "2012-02-02",
         "FENWICK v. ROE\nDunmore Court of Appeals\nDecided February 2, 2012\n"
         "*218 OPINION\n"
         "A driver who runs a red light is negligent as a matter of law.\n"
         "*219 The judgment is reversed.\n"),
    _rec("marlow", "Marlow v. Tate", ["300 Dun. Rep. 3d 40", "90 Dun. App. 500"], SUPREME, "2014-03-03",
         "MARLOW v. TATE\nSupreme Court of Dunmore\nDecided March 3, 2014\n"
         "*40 OPINION\n"
         "A seller who knows of a hidden defect must tell the buyer before the sale.\n"
         "*41 Silence about a known defect is a form of fraud.\n"
         "*42 The judgment is affirmed.\n"),
]


def build_db(records: list[dict] | None = None) -> CaseDB:
    """Build a CaseDB from the rubric records (or from a custom list for special cases)."""
    return CaseDB(records if records is not None else RECORDS)
