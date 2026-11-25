# Part 2: answer completeness and premise checking (25 November 2026)
Development evidence only, offline. No model call was made. The cases named below are development/regression cases; nothing here is holdout accuracy.

## First failed stage per failure (retained run events)
| Failure | Run | First failed stage | Then |
|---|---|---|---|
| xdoc-half-degree-rounding: omits that the handbook gives no negative example | practice-holdout-20261123, attempts 731-735 | Generation: the draft covered only the positive example | Completeness check (735) accepted the first draft |
| diagram-b34-morning-row: omits "or present morning's" and the carried MIN value (28, the previous AT OBSN) | holdout-fixes-20261124/part3, attempts 826-829 | Generation | Completeness check (829) accepted the first draft |
| composite 3: false −30 °F handwritten premise not corrected | practice-holdout-20261123, attempts 647-658 | Parsing/OCR: the handwritten minimum column was lost from coop p2 text | The original page was attached, but both drafts cited no form evidence and adopted −30 °F. Both completeness checks (652, 658) accepted them |

The completeness reply is not retained in events. Whether the checklist listed the partial facts and marked them covered, or never listed them, is unknown.

## Change
- `_RequiredFact.parts`: each condition, value, "or" alternative and a source's silence on a named case. Any uncovered part makes the fact missing on the server, whatever its covered flag says.
- `_CoverageChecks.premises`: numbers the question asserts about the sources, with status matches, contradicted or not_shown. The server rejects premise numbers that are not in the question, a contradiction with no evidence, and unknown IDs. An uncorrected contradiction is an issue, including for an abstention. An adopted not_shown premise is an issue for a nonempty answer.
- The draft prompt compares numeric premises with the evidence and states conditions, alternatives and a source's silence on a named case.
- Both fields are required in the provider schema. Stored replies without them still validate (default empty).
- The one-correction limit is unchanged (`test_uncorrected_premise_keeps_the_one_correction_limit`: 2 drafts, then failure).

## Measured before/after (offline)
- The new and extended regressions on base 7828f48 (chat.py swapped back temporarily): 12 failed (`part2-before-on-base.txt`). After the change: all pass.
- Full offline suite, tracing disabled, dedicated test DB: 724 passed (`part2-suite-run1.txt`). Before: 713 (`part1-suite-run4.txt`).
- Live effect on the three failures: unmeasured. A live run must show whether the checker lists the parts and premises.

## Calls
NVIDIA 0, gemini-3.5-flash-lite 0, gemini-4-hydrogen 0. No Codespace start.
