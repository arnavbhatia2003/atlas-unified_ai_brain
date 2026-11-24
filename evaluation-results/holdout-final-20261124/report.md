# Holdout-final report: 24 November 2026

Status: practice holdout written by the implementation agent. It is not teacher gold and does not complete T26. The grader is the implementation agent, not an independent human. Case grades and evidence are in `grading.md`.

## Commits

- 2f6f679 `fix:` bound each topic-check attempt so a slow Super VL falls back to Flash-Lite (Part 1, offline).
- 069cbf9 `chore:` sealed-run evidence (Part 2 run). It force-adds the gitignored evidence files, including copies of the sealed subsets with their gold.
- The grading commit that adds this report, `grading.md` and the AUDIT.md entry.

## Test counts

At 2f6f679, with tracing disabled and a dedicated test database: targeted 118 passed; full backend suite 689 passed, 0 failed, run twice. The frontend was not changed. Grading changed no code, so no test was re-run.

## Health check

Passed at 20:13Z. Super VL replied "OK" in 22.9 s and gemini-3.5-flash-lite replied "OK" in 7.0 s (`health-probe-01.json`). No 15-minute recheck was needed.

## Results of this run

The run started at 20:18:52Z and stopped at 20:21:17Z after 3 consecutive service-failure cases.

| Set | Category | Ran | Pass | Critical | Omission (generated answers) | False abstention |
|---|---|---|---|---|---|---|
| Holdout | Diagram | 1/1 | 0/1 | 0/1 | 0/0 | 1/1 |
| Holdout | Procedure | 2/2 | 0/2 | 0/2 | 0/0 | 2/2 |
| Holdout | Identifier | 0/2 | – | – | – | – |
| Holdout | Abstention | 0/1 | – | – | – | – |
| Holdout | False premise | 0/1 | – | – | – | – |
| Holdout | Handwriting | 0/3 | – | – | – | – |
| **Holdout** | **All** | **3/10** | **0/3** | **0/3** | **0/0** | **3/3** |
| Smoke | Table, scanned typed page, multi-document selection, abstention, cross-document | 0/6 | – | – | – | – |

### First sealed run of each case, all runs combined

These are the first runs only (24 November run, Part 3 re-test and this run). Development reruns are excluded.

| Set | Category | Ran | Pass | Critical | False abstention |
|---|---|---|---|---|---|
| Holdout | Composite | 6/6 | 0/6 | 1/6 | 5/6 |
| Holdout | Cross-document | 4/4 | 3/4 | 0/4 | 0/4 |
| Holdout | Table | 4/4 | 1/4 | 0/4 | 3/4 |
| Holdout | Diagram | 3/3 | 0/3 | 0/3 | 2/3 |
| Holdout | Procedure | 2/2 | 0/2 | 0/2 | 2/2 |
| Holdout | Identifier, abstention, false premise, handwriting | 0/7 | – | – | – |
| **Holdout** | **All** | **19/26** | **4/19** | **1/19** | **12/19** |
| Smoke | All | 1/8 completed (1 interrupted) | 1/1 | 0/1 | 0/1 |

## Answering model per case

| Case | Answering model |
|---|---|
| diagram-a5-stick-graduations | None shown. Super VL wrote an unchecked draft. Gemma and Hydrogen were skipped for page input. |
| procedure-snowfall-24h-max | None. Topic check by **Flash-Lite (fallback, route only)**. Super VL 503, then Gemma 410. |
| procedure-snow-depth-trace | None. Super VL timeout, then Gemma 410. |

Fallback-written answers: 0.

## Calls against the caps

| Provider | Used | Cap | 429 | 503 |
|---|---|---|---|---|
| NVIDIA | 14 (1 probe + 13 ledger) | 200 | 0 | 3 (Super VL 838, 840, 846) |
| gemini-3.5-flash-lite | 2 (1 probe + 1 topic check) | 40 | 0 | 0 |
| gemini-4-hydrogen | 0 | 10 | 0 | 0 |

Gemma 4 31B returned HTTP 410 on both of its calls (847, 850). Two Super VL attempts that timed out (844, 849) are still `reserved` and are counted.

## Remaining failure causes by first failed stage

From this run:
- **Service (3 of 3 terminal).** Super VL returned HTTP 503 or timed out. Gemma 4 31B now returns HTTP 410. The chain treats 410 as final, so gemini-4-hydrogen was never reached. Visual turns have no fallback by design, because only Super VL is verified for page images.
- **Retrieval (1).** The diagram case missed NWSM p12, which holds the one-to-ten explanation the answer needs.

Still open from earlier runs (AUDIT.md):
- **Parsing/OCR.** Codespace OCR loses the handwritten E-15 values and the X-mark dates.
- **Answer model's reading of page images.** Super VL misread the handwritten E-15 and the rotated B-91 figure. The claim check blocked those drafts.
- **Generation and completeness check.** The checks accepted answers that left out part of a required fact (xdoc-half-degree-rounding, diagram-b34-morning-row). One composite let a false handwritten premise pass.

## Verdict on demo readiness

Atlas is **not ready** for the teacher demo. The answer chain did not produce an answer in this run, so every question type would currently end in source excerpts when Super VL is busy.

- **Text facts and cross-document text questions:** closest to ready. 3 of 4 cross-document cases and 1 of 4 table cases passed in earlier sealed runs, with no critical error. They still need a working answer chain.
- **Procedure questions:** unmeasured. Both cases retrieved the right pages but got no answer from the service.
- **Diagrams and page images:** not ready. 0 of 3 passed. This run also showed a retrieval miss.
- **Handwriting:** not ready. Earlier composites failed on it, and the 3 standalone cases were not run.
- **Identifier, abstention and false-premise questions:** unmeasured. None of these cases ran.

Restoring the answer chain is a product decision for the user. One option is to replace or remove Gemma 4 31B, or to treat HTTP 410 as an availability failure, and then re-check with the 13 unrun cases.
