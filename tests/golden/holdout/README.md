# Holdout golden set (overfitting check)

The other sets (`real`, `local`, practice, fixtures) have all been used to tune the agent. This set
has not. Use it to check whether a change generalises: if a change raises `golden-real` but not
`golden-holdout`, it probably fits the tuned briefs rather than the task.

**Do not tune on this set.** Look at its score, not at its individual failures. Once you fix code
because of a specific holdout item, the set is no longer a holdout: rebuild it with new scenarios.

## What is new

- 17 newly written PDFs (15 Dunmore, 2 public-reporter) and 20 jobs, 76 expected items.
- Every cited ruling is one that no other answer file, source file or test names, with two exceptions
  the database forces:
  - **OVERRULED.** The database has only five overruling pairs, all used elsewhere. This set uses the
    two least-used (Strand → Variance Capital, Ashby → Rallis) as date-boundary jobs, a framing no other
    set gives them.
  - **CANNOT_VERIFY.** All seven text-unavailable rulings are used elsewhere. This set cites the three
    used only by the real set, in new contexts (Corwin by its parallel cite only).
- The as-of date is `2026-06-30` (the other sets use `2025-12-31`), except the date-boundary jobs.

| Finding | Count |
| --- | ---: |
| VERIFIED | 40 |
| MISREPRESENTED_HOLDING | 9 |
| FABRICATED_CASE | 7 |
| MISQUOTE | 6 |
| WRONG_NAME | 4 |
| WRONG_PAGE | 4 |
| OVERRULED | 3 |
| CANNOT_VERIFY | 3 |

Layouts and traps covered: image-only scans (2), a raster inset holding the only copy of a citation,
two- and three-page briefs, a table of authorities that repeats every citation, footnotes, struck and
invisible citations, an underlined citation, a hyperlink pointing at a different ruling, a reviewer
marker that must not be echoed, citations split across lines, parallel cites, citations printed only by
their parallel reporter, `Id.` and named short forms, two unrelated rulings with the same party name
(`Renwick v.`), dissents presented as holdings (Dunmore and the U.S. Supreme Court), an ellipsis that
removes a negation, statutes and treatises that are not case citations.

## Files

| File | Contents |
| --- | --- |
| `build.py` | All scenarios and the generator. It fails on any quote that is not verbatim in its ruling, any right pin that is wrong, any wrong pin that is right, and any "fabricated" cite that exists. |
| `docs/` | The 17 PDFs |
| `requests.jsonl` | Exam-shaped jobs, `https://GOLDEN_HOST/` placeholder |
| `answers.jsonl` | Expected items, aliases, forbidden markers, evidence spans with source IDs, and a rationale per non-trivial item |
| `catalog.json` | Layout, pages, PDF hash, coverage note per job; the case database hash |

## Run it

From the repository root:

```sh
python3 tests/golden/check.py --set holdout validate
OCR_MODE=off GATEWAY_MODE=off python -m tools.eval.run --set golden-holdout            # offline, mock judge
python -m tools.eval.run --set golden-holdout --real                                    # Bedrock judge + Textract (AWS creds)
```

Compare against `--set golden-real` run the same way, at the same commit, and use the median of
three or more `--real` runs per set: single runs vary by several points.

To rebuild after an intentional edit, install `reportlab`, `pypdf` and `pymupdf` in any venv and run
`python tests/golden/holdout/build.py`. The case database is read only; it is never changed.

The PDFs quote event-use-only Dunmore rulings (see `practice/brief-auditor/LICENSE`).
