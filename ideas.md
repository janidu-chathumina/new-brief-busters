# Brief Auditor ideas

Ideas for a single future implementation pass.

## Use DB case names to attach quotes

Build an index of full case names keyed by every registered reporter citation in the case DB. When the extractor finds a citation, use its DB entry to match the full case name in the surrounding brief text, allowing routine formatting differences. Use the matched text span to attach an adjacent quote.

Keep generic citation detection and case-name parsing for unfamiliar citations and differently printed case names. Preserve the name as printed in the brief so deterministic checks can still detect wrong names and cases absent from the DB.

**Regression example.** For `575 U.S. 650`, match the full caption `Kellogg Brown & Root Services, Inc. v. United States ex rel. Carter`. The current parser stops at `United States` and drops the preceding quote. Attaching the full quote lets the deterministic check catch the altered wording.

## Use paragraph boundaries for quote attachment and judge context

Scan the whole brief for citations and prefer quotes in the same paragraph as the citation. Allow links across paragraphs when layout or citation syntax supports them, such as an indented block quote followed by its citation or an `Id.` reference to the previous paragraph.

Use paragraph boundaries inferred from the document layout. Newlines in `read.json` can also mark page or OCR boundaries. Include the sentence immediately after a citation when it states the cited proposition.

**Regression example.** For `76 Dun. App. 768`, retain the sentence about proving the date of actual receipt with an authenticated copy of the clerk's delivery log. The saved judge excerpt ended at the citation and omitted that proposition.

**Implementation caution.** An adjacent sentence can state a different case's proposition. Use paragraph boundaries as a preference, preserve valid cross-paragraph links, and attach the next sentence only when it belongs to the cited case. When starting implementation, flag this tradeoff to the user. Replay the golden and fixture sets to check whether the change reduces wrong attachments and recovers missing context.

## Check what an ellipsis leaves out

When the visible words match the opinion, give the judge the full source sentence and the exact omitted words. Accept `MISQUOTE` for the ellipsis only when the judgement identifies the condition, exception, or limitation whose omission changes the rule. Replay `533 U.S. 289` alongside a case with a genuinely misleading omission.

## Precompute overruling status and scope

Extend the existing overruling index and JSON exporter to generate a separate dataset from `cases.jsonl`. For each relationship, store the older and later case IDs, the later ruling's decision date, the scope (full, partial, other grounds, or uncertain), and the specific rules displaced or expressly preserved. Store verbatim evidence spans from the opinions, including any preservation language alongside the overruling passage. Ambiguous records can be reviewed during dataset preparation.

Load the exported index when the case DB loads. Filter relationships by the request's `as_of` date, and use the index to confirm full overruling or match the brief's cited proposition to a displaced or preserved rule. Leave ambiguous matches unresolved. Use this deterministic result for the final `OVERRULED` decision.

Replay fixtures 7, 11, and 14 alongside the passing overruling cases, including the date-boundary examples.

## Handle parallel reporters according to the pinpoint

Use a verified page mapping for parallel-reporter pinpoints when one is available. For citations without a pinpoint, use the paragraph-aware context above to surface the proposition for the judge. Replay `76 Dun. App. 768` as the no-pinpoint example.

## Retain acronym regression cases

When adding the DB-backed case-name index, replay `533 U.S. 289` for `INS` and `569 U.S. 290` for `FCC`. Both currently match the DB names, and `569 U.S. 290` should still return `WRONG_PAGE`.

## Add a hybrid verifier

Run the deterministic checks first. Resolve facts the case DB and ruling text establish directly, such as missing cases, unavailable opinions, confirmed page mismatches, and overruling confirmed by the scoped index. Mark a citation `VERIFIED` through code only when the checks establish the full verdict, including support for the brief's proposition. An exact quote alone establishes wording.

Send unresolved questions, such as whether a paraphrase fairly states the holding or an ellipsis changes its meaning, to a configurable OpenAI model through Bedrock. Start by evaluating `global.openai.gpt-5.6-sol`. Pass the specific unresolved question, the relevant brief and ruling passages, and the deterministic findings. Require a structured answer with allowed verdict values and references to supporting passages. Copy and validate the verbatim evidence in code, preserve established findings, and use `CANNOT_VERIFY` when a question remains unresolved after the bounded retry.

### Find the controlling holding

Give the verifier the proposition for the specific citation use. Start with the mapped pinpoint and the paragraphs most relevant to that proposition. Include enough surrounding text to capture conditions, exceptions, and the court's application of the rule. Label the opinion section when it can be determined so quoted precedent, party arguments, and dissents can be distinguished from the court's own holding. If the first pass cannot establish what the court held, use the bounded retry to expand the context to neighboring paragraphs or another relevant section. Replay `403 Dun. Rep. 3d 546` (false flag) and `326 F.3d 1176` (missed flag).

### Tie the evidence to the verdict

Have the verifier identify the brief proposition, the court's rule, and the exact ruling passage supporting its comparison. To verify the holding, the passage must support the brief's claim. To flag a misrepresented holding, the passage must show the conflict or the qualification the brief dropped. Code checks the cited source, excerpt offsets, and applicable pinpoint, then copies the evidence verbatim. If the passage is verbatim but does not support the comparison, try another passage within the retry budget. Use `CANNOT_VERIFY` if the evidence remains insufficient. Include a regression where the opinion contains an exact but irrelevant passage.

Replay the same golden and fixture inputs against the current judge and the hybrid verifier. Compare false flags, missed errors, invalid replies, model call count, cost, and p95 latency. For scored deployment, check routing against the workshop's instructions on model verdicts and idle-agent scoring.
