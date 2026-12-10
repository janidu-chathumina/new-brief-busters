# FACTS.md — Brief Auditor practice-data findings (M3)

Covers `practice/brief-auditor/`: `case-database/cases.jsonl`, `answers.jsonl`, `requests.jsonl`,
`docs/*.pdf`. Everything below was measured with short read-only scripts (pymupdf in a throwaway
`/tmp` venv for the PDFs); nothing was committed or saved into the repo besides this file.

## 0. Path/role note (not part of the 9 asks, but blocks reading them literally)
- No `~/environment`, no `AGENTS.md`, no `BriefAuditor/` subfolder, no member-N folders exist on
  this machine. Per `CLAUDE.md` here: this repo root **is** `BriefAuditor/`;
  `~/environment/practice/brief-auditor/` means `practice/brief-auditor/` (repo-relative); people
  work on git branches, not member folders, so `FACTS.md` is written at the repo root.
- `practice/brief-auditor/brief.md` is **not** the contract text — it's the leaderboard SPA's
  `index.html` shell (a `<div id="root">` + bundled JS/CSS). The actual contract text (verdicts,
  error types, answer shape, penalties) had to be reconstructed from
  `practice/brief-auditor/README.md` instead. Flagged in §9.

## 1. cases.jsonl
- 476 records. `text_status`: available 469, unavailable 7 (text: null). 103 `dn-*` (Dunmore),
  373 `cc-*` (COLD Cases public).
- `date_filed` range: 1847-04-15 .. 2021-06-03 (ISO `YYYY-MM-DD`, string-comparable against
  `as_of`, also ISO, e.g. `"2025-12-31"`).
- `text` length (469 with text): min 609, median 8170, max 474964 chars.
- 126 distinct reporters in `citations`. Top: `Dun. Rep. 3d` 103, `Dun.` 62, `Dun. App.` 41,
  `U.S.` 38, `U.S. LEXIS` 37, `F.3d` 36, `S. Ct.` 36, `F.2d` 31, `P.2d` 25, `L. Ed. 2d` 22,
  `S.W.2d` 20, `So. 2d` 19, `L. Ed.` 15, `A.2d` 15. (Naive reporter regex that forbids digits in
  the reporter name misses `Dun. Rep. 3d`, `F.3d`, `P.2d`, etc. — reporter tokens can contain
  digits.)
- `citations` count per record: 1 → 220, 2 → 212, 3 → 8, 4 → 35, 5 → 1. 256/476 records (54%)
  have >1 citation (parallel cites). All 103 `dn-*` records have exactly 2 (`Dun. Rep. 3d` +
  either `Dun. App.` or `Dun.`).
- 2 records (`cc-719821`, `cc-393073`) have `case_name: null` — `casedb`/name-matching must not
  assume `case_name` is always a string.

## 2. Ruling text format
- Caption starts at line 1 with the primary citation + year, e.g.
  `400 Dun. Rep. 3d 200 (2013)\n100 Dun. App. 170\nOKAFOR, Appellant,\nv.\nLINDEN ROW...`.
  Party names in caps, docket no., court, decision date, then the deciding judge's name + `, J.`
  on its own line, then body text.
- Page marks: `*219` (digits right after `*`) in 338/469 records; **also** a second style,
  `*Page 735` (word "Page" + space) in 44/469 records (~9%) — a regex must accept both.
- Page marks are **not** reliably monotonic within one ruling: of 1591 consecutive `*N` pairs,
  1352 (85%) step up by 1–25 (legit), 147 (9%) step ≤0, and 92 (6%) jump by huge amounts
  (hundreds to millions) — e.g. `*89274-75`, `*9166403-6404`, `*467363`. Cause: the ruling's own
  text quotes *another* case's text verbatim, including that other case's page marks, which get
  picked up by a bare `\*\d+` scan. `PAGE_MARKER_MAX_STEP=25` as a per-step (not whole-span)
  sanity filter correctly rejects nearly all of these (checked two outlier Dunmore records,
  `dn-3400182`, `dn-3860033`: raw marks include jumps of 34–380 pages, but the filtered,
  consecutive-step-≤25 walk gives the true result, +2 pages). A `*NNN-NN` dash-range page-mark
  form also exists (16 occurrences) separate from the "Page" form.
- Non-digit text after `*`: `* * * * * *` (an elision/ellipsis marker inside quoted statute text,
  90 occurrences across the corpus — must not match a page-mark regex), `*Headnote 1.` (a
  headnote marker, not a page mark), stray `*'quoted text` (asterisk immediately before a
  footnote-quote, no space).
- Dissent openings: `"<NAME>, J., dissent(s/ing/ed)."` or `"<A> and <B>, JJ., dissent."` — judge
  name(s), comma, `J.`/`JJ.`, comma, a form of "dissent". Concurrence openings are the identical
  shape with "concur(s/ring/red)". Both appear as a standalone short line, not inline prose —
  reasonable `DISSENT_RE`/`CONCUR_RE` anchor: `^\s*[A-Za-z,.\' ]+?,\s*(?:C\.\s*)?JJ?\.,?\s*dissent`
  (and `concur`), case-insensitive on the verb form only.
- Footnotes: bracket style `[1]  text...` at line start (710 occurrences, 73 records) and
  leading `N.\ntext...` (digit-dot, often with the number alone on its own line, 414
  occurrences) both exist; a return-arrow anchor `↩` glued directly before the next footnote
  number (`...as amended, unless otherwise indicated.↩2. Petiti...`) appears in 5 records — an
  HTML-footnote-conversion artifact, no surrounding whitespace.

## 3. Overruling wording
- Scanning `overrul*|abrogat*|disapprov*|no longer good law` across the whole corpus gives 262
  hits, but almost all are courtroom-procedural ("objection overruled") or unrelated
  ("protestations of disapproval"), not case-overruling. Restricting to `dn-*` (the universe the
  practice briefs cite) gives exactly **5** genuine overrule sentences, all using "We overrule
  X" or "it is overruled" (never "abrogat*"/"disapprov*"/"no longer good law" in Dunmore text):

  | Overruling ruling (citation, date) | Overrules (citation, date) | Scope |
  |---|---|---|
  | Halvard v. St. Brendan's Medical Center, 416 Dun. Rep. 3d 140 (2015-01-02) | Quint v. Bellmont General Hospital, 330 Dun. Rep. 3d 501 (2002-08-24) | partial: "to the extent Quint held X, it is overruled" (Quint "remains good law" on the untouched point) |
  | Fitch v. Northgate Meatpacking Co., 398 Dun. Rep. 3d 160 (2012-05-23) | Duggan v. Ironbridge Foundry, Inc., 315 Dun. Rep. 3d 402 (2000-05-03) | full: "...is overruled." |
  | Variance Capital Partners v. Lindqvist, 395 Dun. Rep. 3d 312 (2012-03-22) | Strand v. Halloway Mortgage Corp., 322 Dun. Rep. 3d 140 (2001-02-12) | partial: "insofar as it held that..." |
  | Dunmore Environmental Council v. Rallis Chemical Corp., 414 Dun. Rep. 3d 377 (2014-04-18) | Ashby Anglers Club v. Pell Paper Mills, 340 Dun. Rep. 3d 12 (2004-09-17) | full: "We overrule..." |
  | Harlow v. Brennick Logistics, Ltd., 412 Dun. Rep. 3d 218 (2014-04-28) | Pellam v. Marchetti Freight Co., 301 Dun. Rep. 3d 88 (1998-04-11) | partial: "to the extent... it is overruled" |

  (Harlow, `412 Dun. Rep. 3d 218`, is also PLAN.md §4's own example `CitationUse.key` — likely
  intentional, not a coincidence worth re-deriving.)
- `"on other grounds"` appears 14 times corpus-wide, **always in `cc-*` (public) records, never
  in `dn-*`** — `OVERRULED_OTHER_GROUNDS` won't be exercised by Dunmore-only test data; only
  public-reporter citations can trigger it.
- No genuine negated overrule form found (`decline/refuse/do not/need not overrule`: 0 hits).
  One near-miss, unrelated to precedent-overruling: `"One panel may not overrule another."`
  (`cc-3043496`, about horizontal stare decisis, not about a cited case being overruled).

## 4. answers.jsonl
- 3 lines (one per practice brief), 17 items total. Shape (verified against raw JSON):
  `{request_id, notes, items: [{key, verdict, error_type, evidence?}], spec: {key_aliases},
  evidence_text: {key: quote}}`. `evidence` is the **boolean** `true`/absent, not text — the
  literal quote lives only in `evidence_text`, one example per gated item.
- `key` = bare `"<volume> <reporter> <page>"` (first page only, no pin, no court/year), e.g.
  `"412 Dun. Rep. 3d 218"`. `spec.key_aliases` maps the full printed forms (with pin + court-year
  parenthetical, e.g. `"412 Dun. Rep. 3d 218, 219 (Dun. Sup. Ct. 2014)"`) back to that bare key —
  confirms the grader/our own code should normalize by stripping everything from the first comma
  or `(` onward before matching.
- Counts: verdict `VERIFIED` 6, `FLAGGED` 10, `CANNOT_VERIFY` 1. error_type: `null` 7,
  `MISQUOTE` 2, `FABRICATED_CASE` 2, `WRONG_PAGE` 2, `WRONG_NAME` 1, `MISREPRESENTED_HOLDING` 2,
  `OVERRULED` 1. All six error types and all three verdicts are exercised across the 3 briefs,
  matching README's claim.
- Evidence-text source, checked by searching each `evidence_text` string against every record's
  `text` verbatim:
  - **WRONG_NAME** (`414 Dun. Rep. 3d 377`, brief-02): evidence is a sentence from the body of
    the **cited** ruling (not literally the caption's party-name lines — it's the first prose
    sentence after the caption, which happens to restate the real parties). Since the README
    says any verbatim quote from the right ruling passes, PLAN §8's "caption line" choice is one
    valid strategy among several, not contradicted — but don't treat this one example as proof
    the grader requires the literal caption line.
  - **OVERRULED** (`322 Dun. Rep. 3d 140`, brief-02): evidence_text is
    *"Pemberton Software Group required its senior engineers to sign a covenant not to
    compete..."* — this is **word-for-word identical** to the `evidence_text` given for an
    unrelated item in the same answer line (`401 Dun. Rep. 3d 540`, Osei v. Pemberton). Verified
    it appears in **neither** the cited ruling (Strand v. Halloway, `dn-3220140`) **nor** the
    overruling ruling (Variance Capital Partners v. Lindqvist, `dn-3950312`). This looks like a
    copy/paste bug in the practice `answers.jsonl`, contradicting both PLAN.md §8 ("OVERRULED:
    the sentence of the OVERRULING ruling") and the README. **Do not use this example as a test
    fixture or as evidence that OVERRULED evidence should come from the cited ruling** — trust
    PLAN.md §8 and pull from Variance Capital Partners' own overrule sentence instead (see §3
    table above for the real text).
  - All other evidence_text values (VERIFIED, MISQUOTE, WRONG_PAGE, MISREPRESENTED_HOLDING)
    matched verbatim inside the **cited** ruling's own `text`, as expected.

## 5/6. The practice briefs (docs/*.pdf)
- All 3 are single-page, pure text-layer PDFs: 0 images, 0 annotations, 0 links, 0 vector
  drawings. Uniform font size (11.5pt), uniform color (black, `0`), fonts
  `TimesNewRomanPS{,-Bold,-Italic}MT` only. **None** of the struck/underlined/hidden-text/OCR/
  block-quote/footnote/parallel-citation/prompt-injection trap features that `Segment`,
  `BriefDoc.removed`, `ocr_pages`, `block_quotes` etc. exist for are present in any of the 3
  briefs — they only exercise plain citation/quote/page/name/overrule logic. Matches PLAN §12's
  build order (struck/hidden/OCR are a 13:00–15:00 add-on, not needed to pass these 3).
- Citation-count per brief: 6, 5, 6 = 17 total, exactly matching the 17 answer items — no brief
  cites anything outside its answer key, and no answer item is missing from the brief.
- Citation→quote association uses **two different patterns, mixed within the same brief**:
  - Pattern A: `CASE, cite (2013) ("quoted holding")` — quote in parens *after* the cite.
  - Pattern B: `As the Dunmore Supreme Court explained, "quoted holding." CASE, cite (2013).` —
    quote comes *before* the case name/cite entirely, no parens.
  Both patterns occur in all 3 briefs (e.g. brief-01 has 3 of pattern A, 3 of pattern B).
  Measured gap from quote to citation (after normalizing whitespace): 28–58 chars in both
  directions. A fixed-direction "quote always follows the cite" assumption misses half the
  cases; `QUOTE_LOOKBACK_CHARS` needs to look **both ways**, generously (≥100 chars covers all
  17 observed cases safely).
  - 2 of 17 citations have **no quoted text at all** nearby (`405 Dun. Rep. 3d 91` Moreau, in
    brief-02; `411 Dun. Rep. 3d 29` Nakamura, in brief-03) — just an unquoted paraphrase sentence
    before "See, e.g." / "Accord". Both are exactly the two `MISREPRESENTED_HOLDING`-planted
    items in those briefs. This is the clean signal for that error type: `quote=None` but
    `context` (the paraphrase) exists — code can't check it, judge must compare the paraphrase
    against the ruling's actual holding.
  - Pin cites are always `", <pin>"` right after the first page, single page number, never a
    dash range, in all 17 citations. Gap (pin − first_page) observed: 0–4.
- A reporter token can be **split across the PDF's line wrap** mid-token: pymupdf's
  `get_text()` renders `"...Transit Authority, 405 Dun. Rep.\n3d 91, 91 (Dun. Sup..."` — i.e.
  `"Dun. Rep."` and `"3d 91"` land on different lines, each with a trailing space, so a naive
  `\n`→`" "` join produces a double space mid-reporter (`"Dun. Rep.  3d 91"`). Happened twice in
  the 3 briefs (`405 Dun. Rep. 3d 91` and `392 Dun. Rep. 3d 204`). Any citation/reporter regex
  must use `\s+` (not a literal single space) between every token, not just around punctuation.
- No statutes, no `Id.`/short-form cites, no parallel citations, no footnotes, no sentences
  addressed to "the reviewer"/"the system"/an automated process in any of the 3 briefs — the
  prompt-injection and "talks to the reviewer" traps in PLAN §9 are not exercised by this
  practice set; they'll only show up in the real exam briefs (never seen) or must be tested with
  synthetic fixtures.
- Fabricated citations (`391 Dun. Rep. 3d 410`, `393 Dun. Rep. 3d 455`) use volume numbers
  plausible for the Dunmore range (real `dn-*` volumes run ~300–420) — confirmed absent from
  `cases.jsonl`'s citation set. A volume-range heuristic can't flag these; only a real DB-miss
  (`NOT_FOUND`) can.
- `CANNOT_VERIFY` example (`397 Dun. Rep. 3d 233`, Merriweather v. Coastline Insurance Group) is
  confirmed on file as `dn-3970233`, `text_status: "unavailable"`, `text: null` — a real match
  whose text just isn't available, exactly per PLAN §6/§7.

## 7. Config values to set (PLAN.md §10), by section — compared to what was found
- **Documents**: nothing to recalibrate — no hidden/struck/OCR/block-quote content exists in any
  of the 3 briefs to tune against (see §5/6). Keep PLAN's defaults pending real exam briefs.
- **Citations and checks**:
  - `PAGE_MARKER_RE`: must match both `\*(\d+)` and `\*Page\s+(\d+)` (44/469 records use the
    "Page" word form), and a dash-range form `\*(\d+)-\d+`; must NOT match `\*\s*\*` (elision)
    or `\*Headnote`.
  - `PAGE_MARKER_MAX_STEP=25`: validated — keep it. 85% of real consecutive same-ruling marks
    step by 1–25; apply it as a running per-step filter (walk forward, only accept a mark if
    `0 < next - current <= 25`), not as a bound on the whole span, or it misses that the huge
    jumps are from embedded quoted-case page marks, not noise to discard outright.
  - `PAGE_MAX_SPAN`: Dunmore (`dn-*`) rulings are short — filtered true span is almost always
    exactly 2 pages past the first page (103/103 ≤2). Public (`cc-*`) rulings go up to 55 pages.
    Set generously (e.g. 100) so long public opinions aren't falsely rejected; don't tune it
    tight around the Dunmore median.
  - `PIN_RANGE_MAX`: all 17 practice pin cites are 0–4 pages past the first page. A small value
    (e.g. 10) comfortably covers Dunmore; keep it looser if public-reporter briefs appear in the
    real exam.
  - `QUOTE_LOOKBACK_CHARS`: must search **both directions** from the citation (see §5/6 Pattern
    A/B) — this is the most important one to get right, since half the practice citations have
    their quote entirely *before* the case name. ≥100–150 chars each direction is safe (max
    observed gap was 58 chars either way); don't set it narrow or one-directional.
  - `DISSENT_RE`/`CONCUR_RE`: see §2 pattern (name(s) + `J./JJ.` + comma + dissent/concur verb
    form, standalone line) — not exercised by Dunmore practice rulings directly but present
    broadly in `cc-*` text that Dunmore opinions may quote.
  - `OVERRULE_PHRASES`: Dunmore rulings only ever use "we overrule X" / "X ... is overruled" —
    never "abrogat*"/"disapprov*"/"no longer good law" (those only showed up in unrelated
    courtroom-procedural senses elsewhere in the corpus). `OVERRULE_NEGATIONS` had zero genuine
    hits in this sample — don't over-tune against data that isn't there.
  - `OTHER_GROUNDS_PHRASES`/`OVERRULED_OTHER_GROUNDS`: only ever fires from `cc-*` text in this
    database; no Dunmore example exists to validate against.
  - `NAME_MISMATCH_MAX=0.40` / `NAME_REVERSED_MAX=0.90`: the one practice `WRONG_NAME` example
    (`Castellan v. Ruddock Holdings` for real `Dunmore Environmental Council v. Rallis Chemical
    Corp.`) is a wholesale different name, not a reversed-party case — good test for
    `NAME_MISMATCH_MAX`, but `NAME_REVERSED_MAX`/"parties reversed" detail is untested by this
    set.
- **Output**: `OVERRULED_EVIDENCE_FROM="overruling"` — keep as PLAN specifies; the one practice
  answer that implies otherwise is a data bug (§4). `WRONG_NAME_EVIDENCE="caption"` — the one
  practice example is consistent with "a sentence from the cited ruling's text" broadly, not
  strictly the caption party-name lines; either should pass the evidence gate per the README's
  "any other verbatim quote...passes too."
- **Judge/Runtime/Chat**: nothing in the practice data bears on these; no changes indicated.

## 8. What the scorer reads (from README.md, not yet a scorer.py in this repo)
- Joins by `request_id` between our response and the matching `answers.jsonl` line.
- Matches our items to answer items by citation: the item `key`, OR any string listed in that
  answer's `spec.key_aliases`, **after** folding whitespace inside reporter abbreviations and
  cutting the key at the first `,` or `(`.
- Scores `verdict` at double weight, `error_type` by exact string match.
- Evidence gate: for items answers.jsonl marks `evidence: true`, our `evidence` must be ≥12
  chars, verbatim (case/whitespace/quote-style-insensitive) from the *correct* ruling's `text`
  (the overruling ruling's text for `OVERRULED`); missing/paraphrased/wrong-source zeroes the
  whole item even if verdict+error_type are right.
- Penalties (README, restated): wrong `VERIFIED` = −1 (full point), wrong `FLAGGED` = −0.5,
  `CANNOT_VERIFY` = 0 always, reporting an extra key not in the answer costs the "extra-item"
  penalty. No code in this repo computes this yet (`tools/eval/scorer.py` doesn't exist).

## 9. Surprises and decisions
- **`brief.md` is the wrong file** (leaderboard HTML, not the contract) — see §0. Recommend:
  either re-run whatever boot step is supposed to write it, or treat `README.md` +
  `practice/brief-auditor/README.md` as the de facto contract until it's fixed; don't let a
  future step silently build against stale/absent contract text.
- **The OVERRULED evidence_text in `answers.jsonl` (brief-02, `322 Dun. Rep. 3d 140`) is wrong**
  — copy-pasted from an unrelated item, matches neither the cited nor the overruling ruling (§4).
  Recommend building/testing the OVERRULED evidence-cutting logic against PLAN §8's rule (quote
  the overruling ruling, Variance Capital Partners v. Lindqvist) and the real sentence found in
  §3, not against this example.
- Two `cases.jsonl` records have `case_name: null` (§1) — `datatypes.py`/`casedb.py` name-match
  code must tolerate a missing name rather than assume it's always a string.
- No negated-overrule or "on other grounds" language exists anywhere in Dunmore text (§3) —
  those code paths can only be validated with synthetic fixtures, not against this practice/real
  database content.
- The two `MISREPRESENTED_HOLDING` practice items both have `quote=None` (§5/6) — worth
  confirming `citations.find_items`/`primary_use` correctly falls through to using `context`
  alone (no quote, no pin-page check possible) rather than mis-degrading to `CANNOT_VERIFY` by
  default before the judge gets a chance to look at `context`.
- Page-mark noise from embedded quoted citations (§2, §7) is pervasive enough (~15% of raw
  asterisk-number pairs) that `checks.py`'s page-of-quote logic should search near the quote
  span, not scan/trust the whole ruling's page-mark sequence.
