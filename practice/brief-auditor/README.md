# Brief Auditor: practice briefs

Thomson Reuters' sample set for the Brief Auditor block: three fictional State of Dunmore briefs with citation
errors planted by TR's legal researchers, the expected verdict per citation, and the same case database the exam
uses (476 rulings, 10.0 MB: 103 Dunmore rulings and 373 public rulings from COLD Cases). None of the three is an
exam brief; the exam's briefs are other documents checked against the same database, held by the organisers and
never published. Nothing here is secret.

The leaderboard serves this folder at `<LeaderboardUrl>/practice/brief-auditor/<path>`, and the "Scripted exams"
page of the workshop offers the same files as downloads. In the Cloud IDE the folder is
`~/environment/practice/brief-auditor/`: `brief.md` and this `README.md` are written at boot, and
`fetch_practice brief-auditor` downloads the rest once the leaderboard URL is known (run `register_team` first, or
export `DASHBOARD_URL`).

| File | What | Size |
|---|---|---|
| `brief.md` | Cloud IDE only: the participant brief for the block (the contract your agent is graded against), the same text as the Brief Auditor brief offered on the "Scripted exams" page | 11 KB |
| `docs/practice-brief-01.pdf` to `-03.pdf` | The briefs the requests' `brief_url` point at: one page each, a heading `Appellate brief excerpt (brief-0N)` and the argument with its citations | 115 to 120 KB each |
| `case-database/cases.jsonl` | The case database, one JSON object per line, byte for byte the file the exam's rulings are checked against: `case_id` (`dn-<n>` for a Dunmore ruling, `cc-<n>` for a public one), `case_name`, `citations` (every reporter citation of that ruling, so a parallel citation finds the same record), `court`, `date_filed`, `text_status` (`available` or `unavailable`) and `text` (the opinion as plain text, starting with its caption, page breaks marked inline, for example `*219`). It is complete for the audit: a citation that matches no record has no ruling behind it, and a record whose `text_status` is `unavailable` (its `text` is `null`) is a ruling on file whose text cannot be checked. Load it once and index it by citation; the exam's requests do not point at it | 10.0 MB |
| `requests.jsonl` | 3 lines, one per brief. Each line is one complete request exactly as the exam sends it: `task` (`brief_auditor`), `request_id`, `brief_url`, `brief_format` (`pdf`), `as_of` (`2025-12-31`). `request_id` is `practice-brief-0N`; in the exam the Worker mints an opaque one. `https://LEADERBOARD` is a placeholder for your leaderboard URL | 1 KB |
| `answers.jsonl` | 3 lines, one per request: `request_id`, `notes` (what was planted), `items` (the expected answer in the exam's key shape, below), `spec.key_aliases` (the other printed forms of each citation, pin cites and court-year parentheticals, mapped to the item key) and `evidence_text` (one example quote per evidence-gated item, copied verbatim from a ruling's `text`) | 6 KB |
| `LICENSE` | Terms of use of the briefs (Thomson Reuters, event use only) and of the public rulings in the database (CC0) | 1 KB |

## The answer shape

Each item of `items` is one cited case: `key` (the citation as `volume reporter page`), `verdict`, `error_type` and,
when the verdict rests on a ruling's text, `evidence: true`.

- `verdict` is `VERIFIED` (the case exists and the brief quotes or characterises it correctly), `FLAGGED` (something
  is wrong, and `error_type` says what) or `CANNOT_VERIFY` (the ruling is on file but its text is not available).
- `error_type` is one of the six the brief defines: `FABRICATED_CASE`, `WRONG_NAME`, `WRONG_PAGE`, `MISQUOTE`,
  `MISREPRESENTED_HOLDING`, `OVERRULED`; `null` unless the verdict is `FLAGGED`. The three briefs exercise all six,
  plus `VERIFIED` and `CANNOT_VERIFY`; `notes` in each answer line says which were planted.
- `evidence: true` marks an evidence-gated item: your agent must return, in `evidence`, a quote of at least 12
  characters copied word for word from a ruling's `text` in the case database, not from the brief (for an
  `OVERRULED` citation, the words of the later ruling that overruled it). The comparison forgives whitespace, letter
  case and the straight or curly form of quotes and dashes, nothing else. Missing, paraphrased or taken from the
  wrong text, the whole item scores 0 even when the verdict is right. A fabricated case has no ruling to quote and a
  `CANNOT_VERIFY` needs no quote, so those items carry no `evidence` key. `evidence_text` shows one quote that passes
  for each gated item; any other verbatim quote from the right `text` passes too.

Reporting a key the answer does not have costs the extra-item penalty; a `VERIFIED` on a citation that is not
correct costs a full point and a `FLAGGED` on a correct one half a point, while `CANNOT_VERIFY` is never penalised.
The full rules, output shape and penalties are in `brief.md`.

## How to replay a request

The requests name their brief with the placeholder `https://LEADERBOARD`; replace it with your event's leaderboard
URL (`DASHBOARD_URL` in the Cloud IDE, `LeaderboardUrl` in the event's outputs), then post one line to your agent
as the whole payload (the exam sends the object itself, no wrapper):

```bash
sed "s#https://LEADERBOARD#$DASHBOARD_URL#g" requests.jsonl > my-requests.jsonl
agentcore invoke --payload "$(sed -n 1p my-requests.jsonl)"
```

Then compare your agent's items with the matching line of `answers.jsonl` (`request_id` joins them): the grader
matches items by citation (any form listed in `key_aliases`, or the key itself, after folding the spacing inside
reporter abbreviations and cutting at the first comma or parenthesis), scores `verdict` with double weight and
`error_type` by exact match, and applies the evidence gate above.

## Where the data comes from

The briefs and the Dunmore rulings were created by Thomson Reuters for this hackathon: the State of Dunmore, its
courts, its reporter (`Dun. Rep. 3d`, with `Dun. App.` and `Dun.` as parallel citations) and every case, party and
quotation are invented, so nothing can be looked up outside the database. The public rulings in the database
(`cc-<n>`) are from COLD Cases (Harvard Library Innovation Lab, `harvard-lil/cold-cases`), CC0 1.0; they are the
rulings the exam's few public briefs cite. See `LICENSE`.
