# Running Brief Auditor locally

## Setup

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
pip install reportlab pillow pypdf        # only for tools.golden
cp .env.example .env                       # then edit: WORKSPACE_ID, CASES_PATH
```

`.env` is read by `app/agent/brief_auditor/config.py` at import. A variable already set in the shell wins.

| Variable | Meaning |
|---|---|
| `LLM_PROVIDER` | `tr` (TR hosted Anthropic models) or `bedrock` (default) |
| `TR_TOKEN_API`, `WORKSPACE_ID` | TR token API URL and your plain workspace ID (needed for `tr`) |
| `MODEL_ID` | Optional. Default `claude-haiku-4-5` (tr) or the Bedrock Haiku profile |
| `OCR_MODE` | `vision` (uses the LLM), `textract` (needs AWS credentials), `mock`, `off` |
| `JUDGE_MODE` | `real` (default) or `mock` (no LLM call, free, offline) |
| `CASES_PATH` | Absolute path to the case database, normally `fixtures/cases.jsonl` |
| `SSL_CERT_FILE` | Corporate CA bundle, if TLS fails |

## Data in this folder

- `fixtures/cases.jsonl` 462 rulings (a generated fixture database, not event data), `requests.jsonl` 20 requests, `answers.jsonl` reference answers, `catalog.json`.
- `fixtures/pdf/brief-01.pdf` ... `brief-20.pdf` the briefs. In `requests.jsonl` the PDF URL is a placeholder; the tools swap in `fixtures/pdf`.
- `fixtures/golden/brief-NN/` the true inputs per stage (see below). `runs/` (outputs of single runs) is git-ignored.

## Full flow (one request, all steps)

**Local server (same entrypoint as AgentCore):**

```bash
(cd app/agent && python main.py)          # listens on :8080; run the curl below from the project root
```

```bash
sed -n 19p fixtures/requests.jsonl | sed "s|https://FIXTURE_HOST/practice/brief-auditor/docs|file://$PWD/fixtures/pdf|" > /tmp/req.json
curl -s -X POST localhost:8080/invocations -H 'Content-Type: application/json' -d @/tmp/req.json
```

The response is one JSON object (`items`, `summary`). Compare with line N of `fixtures/answers.jsonl`.

**Or from the command line, printing OK/!! against the reference answers:**

```bash
python -m tools.stage judge 19 --redo     # read -> find -> judge -> final response
```

All 20 briefs:

```bash
for n in $(seq 1 20); do python -m tools.stage judge $n --redo; done
```

## Individual steps (`tools/stage.py`)

| Command | Step | Saves |
|---|---|---|
| `python -m tools.stage read N` | 1. fetch PDF, extract text, OCR | `runs/stages/brief-NN/read.json` |
| `python -m tools.stage find N` | 2. find citations, look up, code checks | `.../find.json` |
| `python -m tools.stage judge N` | 3. AI judge, then build the final response | `.../judge.json` |

`N` is the line number in `fixtures/requests.jsonl`, or a path to a request `.json` file.

- Each step starts from the saved file of the step before; if it is missing, the earlier step runs first. Edit a saved file to test the next step alone. `--redo` rebuilds the earlier steps.
- `read` also prints similarity to the true text, citations lost and planted text leaked (needs the golden set).
- `find` prints missing and extra citations against `answers.jsonl`.
- `judge` marks each verdict `OK` or `!!` against `answers.jsonl`. `JUDGE_MODE=mock` runs it without an LLM.

## Individual steps on true inputs (golden set)

```bash
python -m tools.golden                      # rebuilds fixtures/golden/ (needs ../brief-auditor/scripts; not needed to just run)
python -m tools.stage find  N --golden      # step 2 on the true text
python -m tools.stage judge N --golden      # step 3 on the true citations and findings
```

`fixtures/golden/brief-NN/` holds `read.json` (true text, input of step 2), `find.json` (true citations, input of step 3) and `expected.json` (true text, keys, traps, reference answers). With `--golden`, outputs go to `runs/stages-golden/` and `find` also prints how many quotes differ from the true ones.

The golden set is committed in `fixtures/golden/`. `tools.golden` is only needed to rebuild it; it imports the fixture generator from `../brief-auditor/scripts` (override with `BRIEF_GENERATOR`).

## Tests

```bash
python -m pytest -q                         # 78 tests, offline (mock judge, no OCR)
```

The test for `tools.stage` runs the three steps on brief 1 with the mock judge and is skipped if `fixtures/cases.jsonl` is missing.

## Hybrid verdicts and replay

`JUDGE_STRATEGY=hybrid` resolves established findings in code and sends unresolved comparisons to the model.
The hybrid verifier uses Bedrock. `HYBRID_MODEL_ID` selects the inference profile and defaults to
`global.openai.gpt-5.6-sol`. Use `JUDGE_STRATEGY=model` to run the original model judgement path with
the configured `LLM_PROVIDER`.
The hybrid verifier makes one evidence recheck when time permits. It copies evidence from the selected ruling
offsets and abstains when the supplied comparison remains unsupported.

Generate the scoped overruling dataset from the same case file the runtime will load:

```bash
python -m tools.build_overrule_map --cases fixtures/cases.jsonl --scope-out runs/overrule_index.json
export OVERRULE_INDEX_PATH="$PWD/runs/overrule_index.json"
```

The loader also finds `overrule_index.json` beside the case file. The index includes the case file's SHA-256
and verbatim source offsets so a stale index can be regenerated from the rulings. For verified parallel page
maps, a case record can supply `verified_page_spans` keyed by registered citation and then by pinpoint page.
Each value is a reviewed, half-open `[start, end]` range into that record's ruling text.

With AWS credentials configured, replay the same golden text and fixture PDFs through each strategy:

```bash
for strategy in model hybrid; do
  OCR_MODE=off python -m tools.eval.run --set fixtures --golden-text --real --strategy "$strategy"
  OCR_MODE=off python -m tools.eval.run --set fixtures --real --strategy "$strategy"
done
```

Omit `--real` for an offline replay. The runner reports false flags, missed errors, invalid replies, model calls,
and p95 latency. Give `--price-per-million INPUT OUTPUT` for single-model runs with known prices.
