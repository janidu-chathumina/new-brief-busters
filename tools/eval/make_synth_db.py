"""Make a fake ("synthetic") case database for the invented "State of Dunmore".

How to run:

    python -m tools.eval.make_synth_db            # -> tools/eval/synthetic/cases.jsonl

Optional flags: --n (number of rulings, default 80), --seed (default 7), --out (folder).

What it does:
- Writes cases.jsonl in the same schema as the event's real case database
  (case_id, case_name, citations, court, date_filed, text_status, text).
- Everything is invented: no real cases, courts or people.
- It is seeded, so the same seed always gives the same file. No LLM is used.
- Also writes relations.json (the planted overrulings, dissents and unavailable records,
  plus page numbers) and README.md, so tests and synth.py know the ground truth
  (the "right answers").

Why it exists:
- The real case database only arrives on Day 1. With this fake one, we could build and
  test the whole agent offline.
- The fake data copies the tricky parts of the real data on purpose: page markers like
  "*219" (some in the middle of a sentence), footnote stars that are not page markers,
  parallel citations, dissents that say the opposite of the holding, overrulings
  (including "on other grounds" ones that do NOT overrule the holding), and rulings
  with no text.
"""
from __future__ import annotations

import argparse
import json
import random
from datetime import date, timedelta
from pathlib import Path

# Default output folder: tools/eval/synthetic/ (next to this file).
OUT_DIR = Path(__file__).parent / "synthetic"

# (topic, holding, opposite). The holding is what the majority says; the opposite is what
# a dissent (or a later overruling decision) says.
# Each holding has a small word ("voidable", "must", "unless", "not", ...) that synth.py
# can swap to make a MISQUOTE. So keep those words in when editing this list.
TOPICS = [
    ("economic duress", "a contract signed under economic duress is voidable at the option of the coerced party, not void from the outset",
     "a contract signed under economic duress is void from the outset"),
    ("waiver by accepting rent", "a landlord who accepts rent with knowledge of a breach waives the right to terminate the lease for that breach",
     "a landlord who accepts rent with knowledge of a breach does not waive the right to terminate the lease"),
    ("oral modification", "an oral modification of a written contract is unenforceable unless supported by new consideration",
     "an oral modification of a written contract is enforceable when the other party has relied on it"),
    ("preliminary injunctions", "a party seeking a preliminary injunction must show both a likelihood of success on the merits and irreparable harm",
     "a party seeking a preliminary injunction may obtain relief on a strong showing of irreparable harm alone"),
    ("notice of default", "a written notice of default must be delivered before a landlord may file for possession",
     "a landlord may file for possession without first delivering a written notice of default"),
    ("warranty limitations", "the limitations period for a breach of warranty claim begins when the defect is discovered",
     "the limitations period for a breach of warranty claim begins at delivery, not at discovery"),
    ("employer liability", "an employer is liable for the negligence of an employee acting within the scope of employment",
     "an employer is not liable for the negligence of an employee unless the employer authorised the conduct"),
    ("arbitration clauses", "a court shall enforce an arbitration clause unless the party resisting it proves fraud in the clause itself",
     "a court may decline to enforce an arbitration clause whenever enforcement would be unfair"),
    ("business records", "a business record is admissible only if a qualified witness lays the foundation for it",
     "a business record is admissible without a foundation witness when its reliability is apparent"),
    ("zoning variances", "a zoning variance must be denied unless the owner shows a hardship unique to the property",
     "a zoning variance may be granted for a hardship shared by neighbouring properties"),
    ("punitive damages", "punitive damages are not recoverable in an action for breach of contract",
     "punitive damages are recoverable in an action for breach of contract where the breach is wilful"),
    ("phone searches", "a warrant is required before the police may search the contents of a mobile phone",
     "no warrant is required to search a mobile phone seized during a lawful arrest"),
]

# Word lists for invented party names (all made up). Two parties make a case name "A v. B".
SURNAMES = ["Harlow", "Benning", "Corley", "Ashdown", "Pemberton", "Tallis", "Ostrander", "Kell",
            "Rusk", "Delmont", "Vance", "Pryor", "Ellery", "Halversen", "Quinlan", "Marchetti",
            "Okafor", "Brannigan", "Sollis", "Thackeray", "Vey", "Lindqvist", "Amberley", "Drover",
            "Fenwick", "Galloway", "Hesketh", "Iverson", "Jorvik", "Kestrel", "Lattimore", "Moberly",
            "Norcross", "Orrin", "Pellow", "Quarry", "Ravel", "Stannard", "Tremaine", "Ulverston",
            "Varga", "Wexford", "Yardley", "Zeller", "Abernathy", "Blackwood", "Calloway", "Dunstan",
            "Easton", "Fairweather", "Gilchrist", "Hollins", "Ingram", "Jessop", "Kincaid", "Lowther"]
COMPANY = ["Mills", "Holdings", "Properties", "Freight", "Supply", "Builders", "Foods", "Logistics",
           "Textiles", "Marine", "Energy", "Partners"]
# "" means no suffix, so some company names have no "Inc." / "LLC".
SUFFIX = ["Inc.", "LLC", "Co.", "Corp.", ""]
# Invented judge names, used for "JUSTICE X delivered the opinion" and "JUSTICE X, dissenting."
JUSTICES = ["ORWIN", "HALE", "MBEKI", "SANDOVAL", "TREMBLAY", "KOVAC", "ADEYEMI", "LUNDGREN"]
# Filler sentences for the opinion body. The index matters in build():
#   FILLER[:14] = general sentences used to make random paragraphs,
#   FILLER[14]  = "Applying that rule here ..." (put right after the holding),
#   FILLER[3]   = standard of review (put after "This appeal concerns ..."),
#   FILLER[15], FILLER[16] = the closing lines ("We therefore reverse ...", "It is so ordered.").
FILLER = [
    "{p1} and {p2} entered into a written agreement in {year}.",
    "The trial court entered judgment for {p2} after a two-day bench trial.",
    "{p1} timely appealed, and we granted review.",
    "We review questions of law de novo and findings of fact for clear error.",
    "The parties agree on the material facts but dispute their legal effect.",
    "The record shows that {p2} was aware of the relevant facts by the spring of {year}.",
    "Neither party asked the trial court to make additional findings.",
    "Our earlier decisions on {topic} have not always used consistent language.",
    "Courts in other states have divided on the question of {topic}.",
    "The statute does not speak directly to the issue before us.",
    "{p2} argues that the rule it proposes would promote certainty in commercial dealings.",
    "{p1} responds that such a rule would reward the party that caused the dispute.",
    "We find the second argument more persuasive.",
    "The policy concerns raised by the amici do not change our analysis.",
    "Applying that rule here, the trial court's judgment cannot stand.",
    "We therefore reverse the judgment and remand for further proceedings consistent with this opinion.",
    "It is so ordered.",
]
# Trap: a footnote that starts with "*" but has no page number after it.
# The agent must not read this star as a page marker.
FOOTNOTE = "* The parties do not dispute that the agreement was signed in Dunmore."


def party(rng: random.Random, company: bool) -> str:
    """Make one invented party name.

    Takes the random generator and whether the party is a company.
    Returns a surname ("Harlow") or a company name ("Harlow Mills, Inc.").
    """
    name = rng.choice(SURNAMES)
    if company:
        sfx = rng.choice(SUFFIX)
        return f"{name} {rng.choice(COMPANY)}" + (f", {sfx}" if sfx else "")
    return name


def fmt_date(d: date) -> str:
    """Format a date the way a court caption does, for example "March 4, 2019"."""
    return f"{d.strftime('%B')} {d.day}, {d.year}"


def build(n: int = 80, seed: int = 7) -> tuple[list[dict], dict]:
    """Build the whole fake database in memory.

    Takes the number of rulings and the random seed.
    Returns (records, relations):
    - records: one dict per ruling, in the event's cases.jsonl schema.
    - relations: the ground truth that was planted (overrulings, "other grounds",
      unavailable ids, dissent ids, topic per case, holding text per topic, page ranges).
    It works in 3 passes: (1) names, citations, courts, dates; (2) plant the relations;
    (3) write the opinion text with page markers.
    """
    rng = random.Random(seed)
    # (volume, reporter, page) keys already used, so no two rulings share a citation.
    used_keys: set[tuple[int, str, int]] = set()
    used_names: set[str] = set()
    recs: list[dict] = []

    def new_cite(reporter: str, vol_range: tuple[int, int]) -> str:
        """Return a new, unused citation like "412 Dun. Rep. 3d 219" for this reporter."""
        while True:
            key = (rng.randint(*vol_range), reporter, rng.randint(1, 980))
            if key not in used_keys:
                used_keys.add(key)
                return f"{key[0]} {reporter} {key[2]}"

    # 1. metadata
    for i in range(n):
        # Mix of court types: 5 parts supreme court, 3 parts appeals court, 2 parts older rulings.
        kind = rng.choices(["sup", "app", "old"], weights=[5, 3, 2])[0]
        if kind == "old":
            d = date(1996, 1, 1) + timedelta(days=rng.randint(0, 16 * 365))
            court, cites = "Supreme Court of Dunmore", [new_cite("Dun.", (300, 370))]
        elif kind == "sup":
            d = date(2008, 1, 1) + timedelta(days=rng.randint(0, 17 * 365))
            court, cites = "Supreme Court of Dunmore", [new_cite("Dun. Rep. 3d", (380, 445))]
            # Parallel citation: about 35% of supreme rulings also get a "Dun. App." cite.
            # Both cites point to the same record, so a brief that gives both is ONE item.
            if rng.random() < 0.35:
                cites.append(new_cite("Dun. App.", (80, 135)))
        else:
            d = date(2006, 1, 1) + timedelta(days=rng.randint(0, 19 * 365))
            court, cites = "Dunmore Court of Appeals", [new_cite("Dun. App.", (80, 135))]
        while True:
            # About 20% of first parties and 50% of second parties are companies.
            p1, p2 = party(rng, rng.random() < 0.2), party(rng, rng.random() < 0.5)
            name = f"{p1} v. {p2}"
            # Skip "Harlow v. Harlow Mills" (same first word) and repeated case names.
            if p1.split()[0] != p2.split()[0] and name not in used_names:
                used_names.add(name)
                break
        # p1, p2, topic, dissent, overrules, unavailable are helper fields for this script.
        # They are dropped before writing; only the event's schema fields go to cases.jsonl.
        recs.append({"case_id": f"syn-{i + 1:03d}", "case_name": name, "citations": cites,
                     "court": court, "date_filed": d.isoformat(), "p1": p1, "p2": p2,
                     "topic": rng.randrange(len(TOPICS)), "dissent": False,
                     "overrules": None, "unavailable": False})

    # 2. relations: 10 overrulings + 3 "on other grounds", 8 unavailable, ~25% dissents
    by_date = sorted(recs, key=lambda r: r["date_filed"])
    overrules, other_grounds = [], []
    # Only a supreme court ruling may overrule another ruling.
    candidates = [r for r in by_date if r["court"].startswith("Supreme")]
    # Case ids already used in an overrule pair (each case is in at most one pair).
    taken: set[str] = set()
    # First pass: 10 real overrulings. Second pass: 3 "on other grounds" (holding still good).
    for want, bucket, og in ((10, overrules, False), (3, other_grounds, True)):
        tries = 0
        # Stop after 5000 tries so a small --n can never loop forever.
        while len(bucket) < want and tries < 5000:
            tries += 1
            old, new = rng.sample(by_date, 2)
            # The overruling ruling must be later than the old one, and both must be free.
            if old["date_filed"] >= new["date_filed"] or old["case_id"] in taken or new["case_id"] in taken:
                continue
            if new not in candidates:
                continue
            taken.update([old["case_id"], new["case_id"]])
            # The new ruling is on the same topic, so it can talk about the old holding.
            new["topic"] = old["topic"]
            new["overrules"] = {"case_id": old["case_id"], "other_grounds": og}
            bucket.append({"overruled": old["case_id"], "by": new["case_id"],
                           "by_date": new["date_filed"], "other_grounds": og})
    # Unavailable rulings (text null -> answer CANNOT_VERIFY) are picked only from cases
    # that are not in an overrule pair, so an overruling sentence always has text.
    free = [r for r in recs if r["case_id"] not in taken]
    unavailable = rng.sample(free, 8)
    for r in unavailable:
        r["unavailable"] = True
    # About 25% of the other rulings get a dissent. A dissent says the opposite of the
    # holding; synth.py quotes it to make MISREPRESENTED_HOLDING errors.
    for r in recs:
        if not r["unavailable"] and r["overrules"] is None and rng.random() < 0.25:
            r["dissent"] = True

    by_id = {r["case_id"]: r for r in recs}
    pages_info: dict[str, dict] = {}

    # 3. texts
    out = []
    for r in recs:
        topic, holding, opposite = TOPICS[r["topic"]]
        # The first page of the opinion is the page number in the first citation.
        first_page = int(r["citations"][0].split()[-1])
        # Fill the {p1}/{p2}/{year}/{topic} slots in a FILLER sentence for this case.
        fill = lambda s: s.format(p1=r["p1"], p2=r["p2"], year=int(r["date_filed"][:4]) - 2, topic=topic)
        paras = []
        # 6 to 12 body paragraphs, each made of 2 to 4 random general sentences.
        for _ in range(rng.randint(6, 12)):
            paras.append(" ".join(fill(s) for s in rng.sample(FILLER[:14], rng.randint(2, 4))))
        own_holding = holding
        if r["overrules"]:
            old = by_id[r["overrules"]["case_id"]]
            if r["overrules"]["other_grounds"]:
                # "On other grounds" sentence: names the old case but says its holding stays
                # good law. The agent must NOT flag the old case as OVERRULED for this.
                sent = (f"{old['case_name']}, {old['citations'][0]}, is overruled on other grounds; "
                        f"its holding that {holding} remains good law.")
            else:
                # A real overruling sentence. The new ruling then holds the opposite rule.
                sent = f"To the extent {old['case_name']}, {old['citations'][0]}, holds that {holding}, it is overruled."
                own_holding = opposite
            paras.insert(rng.randint(2, len(paras)), sent)
        # Exactly one "We hold that ..." sentence per ruling, at a random place (not first).
        hold_idx = rng.randint(2, len(paras))
        paras.insert(hold_idx, f"We hold that {own_holding}. " + fill(rng.choice(FILLER[14:15])))
        # "concerns {topic}.*" has a footnote star with no digits: a trap for page parsing.
        paras.insert(rng.randint(1, len(paras)), f"This appeal concerns {topic}.* " + fill(FILLER[3]))
        paras.append(fill(FILLER[15]) + " " + FILLER[16])
        paras.append(FOOTNOTE)
        if r["dissent"]:
            j = rng.choice(JUSTICES)
            paras.append(f"JUSTICE {j}, dissenting.")
            # The dissent always argues for the rule the majority did NOT adopt.
            paras.append(f"I would hold that {opposite if own_holding == holding else holding}. "
                         "The majority's rule will unsettle long-standing commercial expectations. "
                         "I respectfully dissent.")
        # page markers: paragraph boundaries, sometimes mid-sentence
        # 3 to 8 pages, but never more pages than paragraphs.
        n_pages = min(rng.randint(3, 8), len(paras))
        # Paragraph indexes where a new page starts (never paragraph 0).
        breaks = sorted(rng.sample(range(1, len(paras)), n_pages - 1))
        body, page = [], first_page
        for k, p in enumerate(paras):
            if k in breaks:
                page += 1
                words = p.split(" ")
                # 30% of long paragraphs get the marker in the middle of a sentence,
                # like real scanned reporters. This tests pin-cite and quote matching.
                if len(words) > 8 and rng.random() < 0.3:
                    cut = rng.randint(3, len(words) - 3)
                    p = " ".join(words[:cut]) + f" *{page} " + " ".join(words[cut:])
                else:
                    p = f"*{page} {p}"
            body.append(p)
        # Caption block as in the real data: name, court, date, then "*<first page> OPINION".
        caption = f"{r['case_name'].upper()}\n{r['court']}\nDecided {fmt_date(date.fromisoformat(r['date_filed']))}\n*{first_page} OPINION\n"
        lead = f"JUSTICE {rng.choice(JUSTICES)} delivered the opinion of the court.\n"
        text = caption + lead + "\n".join(body)
        pages_info[r["case_id"]] = {"first": first_page, "last": page}
        # Keep only the event's schema fields. Unavailable rulings get text None (null).
        out.append({
            "case_id": r["case_id"], "case_name": r["case_name"], "citations": r["citations"],
            "court": r["court"], "date_filed": r["date_filed"],
            "text_status": "unavailable" if r["unavailable"] else "available",
            "text": None if r["unavailable"] else text,
        })

    # Ground truth for tests and synth.py, saved as relations.json.
    relations = {
        "overrules": overrules, "other_grounds": other_grounds,
        "unavailable": [r["case_id"] for r in unavailable],
        "dissents": [r["case_id"] for r in recs if r["dissent"]],
        "topics": {r["case_id"]: r["topic"] for r in recs},
        "topic_text": [{"topic": t, "holding": h, "opposite": o} for t, h, o in TOPICS],
        "pages": pages_info,
    }
    return out, relations


# Template for the README.md written next to cases.jsonl. The {n}, {d}, {o}, {g}, {u}
# counts are filled in by main() from the real numbers of this run.
README = """# Synthetic case database (made up, safe to commit)

`cases.jsonl` has the same schema as the event's case database (docs/brief.md):
case_id, case_name, citations, court, date_filed, text_status, text.
All names, courts and rulings are invented. Generated by `python -m tools.eval.make_synth_db`.

- {n} rulings; reporters "Dun. Rep. 3d" (supreme), "Dun. App." (appeals), "Dun." (older).
  About a third of supreme-court rulings have a parallel "Dun. App." citation.
- Text: caption, then opinion with inline page markers "*219" (the first marker is the
  first page of the citation; some markers fall mid-sentence). Footnote stars without
  digits are not page markers.
- Every ruling contains one "We hold that ..." sentence (see relations.json topic_text).
- {d} rulings have a dissent ("JUSTICE X, dissenting.") that says the opposite.
- {o} later rulings overrule an earlier one ("To the extent <Name>, <cite>, holds that ...,
  it is overruled."); {g} overrule one "on other grounds" (still good law on the holding).
- {u} rulings are unavailable (text null).

relations.json lists every planted relation for tests.
"""


def main() -> None:
    """Command-line entry point: build the database and write the 3 output files.

    Writes <out>/cases.jsonl, <out>/relations.json and <out>/README.md, then prints a
    one-line summary of what was planted.
    """
    ap = argparse.ArgumentParser()
    # --n: how many rulings to make. --seed: change it to get a different database.
    ap.add_argument("--n", type=int, default=80)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--out", type=Path, default=OUT_DIR)
    a = ap.parse_args()
    recs, rel = build(a.n, a.seed)
    a.out.mkdir(parents=True, exist_ok=True)
    # JSON lines: one ruling per line, like the real file.
    with open(a.out / "cases.jsonl", "w", encoding="utf-8") as f:
        for r in recs:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    (a.out / "relations.json").write_text(json.dumps(rel, indent=1))
    (a.out / "README.md").write_text(README.format(
        n=len(recs), d=len(rel["dissents"]), o=len(rel["overrules"]),
        g=len(rel["other_grounds"]), u=len(rel["unavailable"])))
    print(f"wrote {len(recs)} rulings to {a.out / 'cases.jsonl'}: "
          f"{len(rel['overrules'])} overrulings, {len(rel['other_grounds'])} on other grounds, "
          f"{len(rel['dissents'])} dissents, {len(rel['unavailable'])} unavailable")


if __name__ == "__main__":
    main()
