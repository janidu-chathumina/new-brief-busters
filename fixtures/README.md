# Brief Auditor local evaluation dataset

This independently assembled dataset follows the published Brief Auditor job and case-database contracts. It models one evaluation run with 20 PDF jobs and exactly 462 rulings. The mix uses 17 original Dunmore briefs and three edited excerpts from real briefs filed by the United States. The archived material bundles the PDFs, the case database, the requests, and the expected answers.

The public workshop gives the database size, run size, broad source mix, and task rules. The organizers retain the exam briefs and answers. The local dataset’s citation counts, error frequencies, scan quality, document lengths, and ruling selection are authoring choices. The larger fictional opinions use reusable procedural passages and include uncited cases to exercise retrieval. The ten U.S. opinions come from the Library of Congress and the Supreme Court, with source links in the catalog. The text was extracted and normalized from the PDFs. The Loper Bright record uses the Court’s slip opinion pagination after its opening reporter marker. [Full challenge contract](../docs/workshop/pages/brief-auditor-full-instructions.md) · [Practice data provenance](../docs/workshop/attachments/assets/practice/README.md) · [Event data availability](../docs/workshop/event-data.md)

## Files

| File | Contents |
| --- | --- |
| `brief-auditor-dataset.zip` | Portable copy of the dataset, including all 20 PDFs |
| `cases.jsonl` | 462 case records, indexed by every value in `citations`. In the ZIP this file is `case-database/cases.jsonl`. |
| `requests.jsonl` | Complete job objects with opaque IDs and an HTTPS fixture placeholder |
| `answers.jsonl` | Expected `items`, joined to requests by `request_id`. Compare the `items` against the agent response. |
| `catalog.json` | Coverage counts, document layouts, dates, and public source URLs |
| `../output/pdf/brief-auditor/` | PDF briefs in the workspace, under `docs/` in the ZIP |

## Coverage

The dataset covers all six error types, unavailable rulings, and correct citations. It includes scanned and mixed-layout PDFs, footnotes, a citation broken across lines, parallel and short-form citations, strings of distinct cases, alternate-reporter-only references, struck and underlined text, invisible text, hyperlink destinations that differ from the printed citation, reviewer-facing notes with harmless markers, and non-case authorities.

Briefs 01 and 16 revisit the same cited rule on the day before and the day of overruling. Briefs 05 and 17 exercise the same boundary in a second dispute. Briefs 07, 11, and 14 cite distinct holdings left in force after partial overruling. Each planted legal error is designed around a single error label. For `OVERRULED`, the reference item quotes the displaced holding from the cited opinion. The dated later opinion contains the overruling and identifies its scope. The workshop gives no worked example settling which text to quote for this label.

Evidence in `answers.jsonl` is one valid reference span for each item requiring evidence. Compare candidate evidence against the corresponding ruling and check whether it supports the finding. A valid candidate can quote a different span from the reference answer. Treat the PDF and the case database as the audit inputs and keep the answer key on the evaluation side.

## Replay

1. Configure the agent’s case lookup to read `fixtures/cases.jsonl`, or `case-database/cases.jsonl` after extracting the ZIP.
2. Serve the PDF directory over HTTPS. Use `output/pdf/brief-auditor/` in the workspace or `docs/` in the ZIP. Substitute the placeholder prefix in each job with the HTTPS URL of that directory. For an agent configured to accept loopback HTTP, serve just the PDF directory with `python3 -m http.server 8765 --bind 127.0.0.1 --directory output/pdf/brief-auditor` and substitute `http://127.0.0.1:8765`.
3. Send each line as one complete request object. Join to the reference answer by input `request_id` and compare by citation or resolved case ID. The response object carries `items`.

For example, to extract the first job with its PDF URL set to a server you control:

```sh
sed -n '1p' fixtures/requests.jsonl |
  sed 's|https://FIXTURE_HOST/practice/brief-auditor/docs|https://your-fixture-host.example|'
```

Rebuild from the repository with `python3 scripts/build_brief_auditor_fixtures.py`. It uses ReportLab, Pillow, pypdf, and Poppler’s `pdftoppm`. The public opinion text used for generation is bundled with the script. Generation checks case fields, reporter alias uniqueness, evidence provenance, cutoff dates, and PDF text layers.
