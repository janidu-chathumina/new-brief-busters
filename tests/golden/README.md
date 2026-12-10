# Brief Auditor golden set

The separate real-brief golden set replays the original PDFs in `real-tests/`.
Its local instructions are in `tests/golden/real/README.md`. Use
`python3 tests/golden/check.py --set real validate` to check the fixtures.

## Authored briefs

The 20 local jobs use 15 newly written appellate brief excerpts and the existing 476-ruling exam database in `practice/brief-auditor/case-database/cases.jsonl`. The practice README identifies that file as the database used by the exam. The earlier workshop snapshot lists 462 rulings. The new briefs and labels are local regression fixtures. The organizers retain the exam briefs and answers.

The fixtures cover all six error types plus verified citations and unavailable opinions. They include a full-page scan, a raster inset beside selectable text, footnotes, visible edits, invisible text, a mismatched hyperlink, public federal reporters, split citations, parallel and short-form citations, and a repeated citation whose later use misquotes the opinion. Three overruling relationships exercise the date boundary. A separate brief cites the part of a holding left in force after partial overruling.

`local/` is Git-ignored because the fixtures quote event-use-only Dunmore opinions. Keep this directory local and follow `practice/brief-auditor/LICENSE`. Configure the agent's lookup to read the practice database. Give it the request object and access to the PDF it names.

| File under `local/` | Contents |
| --- | --- |
| `docs/` | 15 PDFs to serve for replay |
| `requests.jsonl` | Exam-shaped jobs with an HTTPS placeholder and opaque request IDs |
| `answers.jsonl` | Expected verdicts by ID, accepted printed aliases, and evidence examples and source case IDs |
| `catalog.json` | File and cutoff lookup, coverage notes, counts, and the practice database hash |
| `build.py` | Authored scenarios and deterministic PDF and JSONL generator |

## Longer briefs

Four briefs develop the facts and legal argument across multiple pages. The other eleven are single-page fixtures.

| Brief in `local/docs/` | Pages | Layout | Expected findings |
| --- | ---: | --- | ---: |
| `freight-contract.pdf` | 4 | Selectable text | 7 |
| `retaliation-scan.pdf` | 3 | Image-only scan on every page | 5 |
| `water-inset.pdf` | 4 | Selectable text with two raster insets, one containing a citation | 7 |
| `federal-post-judgment.pdf` | 3 | Selectable text | 3 |

## Validate the fixtures

Run the fixture check from the repository root.

```sh
python3 tests/golden/check.py validate
```

The check joins requests and expectations, verifies the case database hash and expected evidence, checks expected verdicts against the ruling's availability and date, and runs each reference response through the comparator. To regenerate PDFs after an intentional fixture edit, use `python3 tests/golden/local/build.py` with `reportlab`, `pypdf`, and Poppler's `pdftoppm` available.

## Replay a job

Serve `tests/golden/local/docs` at an HTTPS directory reachable by your agent. For an agent that allows loopback HTTP, start the following in one terminal.

```sh
python3 -m http.server 8765 --bind 127.0.0.1 --directory tests/golden/local/docs
```

In another terminal, write a request. Omit `--brief` and `--as-of` to emit the whole run as JSONL. Each line is one request and uses the exam's four input fields plus the opaque request ID.

```sh
python3 tests/golden/check.py requests --base-url http://127.0.0.1:8765 \
  --brief shipping-cap-date.pdf --as-of 2014-04-28 > /tmp/brief-auditor-golden-request.json
```

Send that object to a Brief Auditor batch entry point. Save the raw response object to a file, then compare it against the originating ID.

```sh
request_id=$(python3 -c 'import json,sys; print(json.load(sys.stdin)["request_id"])' < /tmp/brief-auditor-golden-request.json)
python3 tests/golden/check.py compare "$request_id" /tmp/brief-auditor-golden-response.json
```

The comparator requires the full expected set of citations, verdicts and error types. Any qualifying verbatim span from the expected opinion passes its source check. For `OVERRULED`, the expected opinion is the later ruling, following the practice README. The repeated-use fixture expects an error when a short form later misquotes a case that was accurately cited earlier. These are strict local regression checks. The workshop grader uses partial credit and penalties.

The current local scaffold streams chat responses. Batch replay requires a Brief Auditor batch handler that accepts the job and returns one JSON object.

