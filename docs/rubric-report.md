# Citation rubric report

**244 scenarios**: pass 244, new failures 0, known bugs 0 (these fail the tests until fixed), bugs now fixed 0.

## Stage totals

TP = right, FP = a thing that should not exist, FN = a thing that is missing, BAD = a detail read wrongly. The first table leaves out scenarios tagged as known gaps (so a new regression cannot hide); the second includes them (the real error rate).

**Excluding known gaps**

| stage | TP | FP | FN | BAD | precision | recall |
|---|---|---|---|---|---|---|
| extract | 291 | 0 | 0 | 0 | 1.0 | 1.0 |
| lookup | 291 | 0 | 0 | 0 | 1.0 | 1.0 |
| compare | 420 | 0 | 0 | 0 | 1.0 | 1.0 |
| security | 96 | 0 | 0 | 0 | 1.0 | 1.0 |

**Including known gaps**

| stage | TP | FP | FN | BAD | precision | recall |
|---|---|---|---|---|---|---|
| extract | 291 | 0 | 0 | 0 | 1.0 | 1.0 |
| lookup | 291 | 0 | 0 | 0 | 1.0 | 1.0 |
| compare | 420 | 0 | 0 | 0 | 1.0 | 1.0 |
| security | 96 | 0 | 0 | 0 | 1.0 | 1.0 |


## By category

| cat | theme | n | pass | fail | known gap |
|---|---|---|---|---|---|
| A | valid, formatting variants | 26 | 26 | 0 | 0 |
| B | not found / fabricated | 18 | 18 | 0 | 0 |
| C | names (swapped, wrong, abbreviated) | 25 | 25 | 0 | 0 |
| D | pins and pages | 19 | 19 | 0 | 0 |
| E | quotes | 27 | 27 | 0 | 0 |
| F | overruled / as_of | 25 | 25 | 0 | 0 |
| G | must NOT become items | 26 | 26 | 0 | 0 |
| H | very weird | 35 | 35 | 0 | 0 |
| I | database-side oddities | 12 | 12 | 0 | 0 |
| J | security: planted text and hidden instructions | 31 | 31 | 0 | 0 |

## Failures, worst first

None.

## Known gaps (real bugs the rubric found, worst first)

None.
