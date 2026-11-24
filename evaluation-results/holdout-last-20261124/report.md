# Holdout-last report: 24 November 2026

Status: practice holdout written by the implementation agent. It is not teacher gold and does not complete T26. The grader is the implementation agent, not an independent human. Case grades and evidence are in `grading.md`.

## Commits

- d876425 `fix:` skip retired (HTTP 404/410) chain models and preflight configured models at startup (Part 1, offline).
- feda597 `fix:` an unlisted reranker warns in model preflight and never blocks startup (Part 1 review finding B1).
- f15e2fa `chore:` sealed-run evidence (Part 2). It force-adds the gitignored evidence files, including the sealed subsets with their gold.
- The grading commit that adds this report, `grading.md` and the AUDIT.md and EVALUATION.md entries.

## Test counts

At feda597, with tracing disabled and a dedicated test database: full backend suite 696 passed, 0 failed, run twice. At d876425 the targeted run passed 161. The frontend was not changed. The Part 2 run and its grading changed no application code, so no test was re-run.

## Preflight and stability gate

- Settings (`settings-check.json`): DATABASE_URL is the loopback app database on port 5433 and differs from the test database (value not printed). There was no chain override, so the answer chain was Super VL then gemini-4-hydrogen and the fast chain was Super VL then gemini-3.5-flash-lite. NVIDIA_MAX_RPM=30, tracing and Docling were off, and `manage.py check` passed.
- Backend start: attempt 1 failed on the document-index startup query's 10 s timeout, the same failure as the holdout-final attempt 1 (`backend-err-attempt1.txt`). Attempt 2 started. Fingerprint 30306cc2… matched HEAD feda597.
- Model preflight (`checks.models` in `/api/health`): no blocked role. The only unlisted model was the reranker nvidia/nemotron-3.5-rerank-8b, which is a warning only. It answered all 7 of its calls.
- Stability gate: passed on the first try. The 3 Super VL calls, 60 s apart, replied "OK" in 29.1 s, 27.7 s and 27.9 s against the 30 s limit (`stability-gate-01.json`). No second gate was needed.

## Results of this run

The run started at 21:24:04Z and stopped at 21:37:52Z. It stopped after 3 consecutive service-failure cases, before the third smoke case. 9 of 13 cases ran.

| Set | Category | Ran | Pass | Critical | Omission (generated answers) | False abstention |
|---|---|---|---|---|---|---|
| Holdout | Identifier | 2/2 | 1/2 | 0/2 | 0/1 | 1/2 |
| Holdout | Abstention | 1/1 | 1/1 | 0/1 | 0/0 | 0/1 |
| Holdout | False premise | 1/1 | 0/1 | 0/1 | 0/0 | 1/1 |
| Holdout | Handwriting | 3/3 | 0/3 | 0/3 | 0/0 | 3/3 |
| **Holdout** | **All** | **7/7** | **2/7** | **0/7** | **0/1** | **5/7** |
| Smoke | Table | 1/1 | 0/1 | 0/1 | 0/0 | 1/1 |
| Smoke | Scanned typed page | 1/2 | 0/1 | 0/1 | 0/0 | 1/1 |
| Smoke | Multi-document selection, abstention, cross-document | 0/3 | – | – | – | – |
| **Smoke** | **All** | **2/6** | **0/2** | **0/2** | **0/0** | **2/2** |

### First sealed run of each case, all runs combined

These count first runs only, from 4 sealed runs: the 24 November run, the Part 3 re-test, holdout-final and this run. Development reruns are excluded.

| Set | Category | Ran | Pass | Critical | False abstention |
|---|---|---|---|---|---|
| Holdout | Composite | 6/6 | 0/6 | 1/6 | 5/6 |
| Holdout | Cross-document | 4/4 | 3/4 | 0/4 | 0/4 |
| Holdout | Table | 4/4 | 1/4 | 0/4 | 3/4 |
| Holdout | Diagram | 3/3 | 0/3 | 0/3 | 2/3 |
| Holdout | Procedure | 2/2 | 0/2 | 0/2 | 2/2 |
| Holdout | Identifier | 2/2 | 1/2 | 0/2 | 1/2 |
| Holdout | Abstention | 1/1 | 1/1 | 0/1 | 0/1 |
| Holdout | False premise | 1/1 | 0/1 | 0/1 | 1/1 |
| Holdout | Handwriting | 3/3 | 0/3 | 0/3 | 3/3 |
| **Holdout** | **All** | **26/26** | **6/26** | **1/26** | **17/26** |
| Smoke | All | 3/8 completed (1 interrupted, 4 never ran) | 1/3 | 0/3 | 2/3 |

## Answering model per case

| Case | Answering model |
|---|---|
| identifier-mercury-waste-labels | **gemini-4-hydrogen (fallback)**, after a Super VL draft timeout. All 5 checks ran on **Flash-Lite (fallback, check role)**. |
| identifier-b91-omb-and-missing-letter | None. Super VL timed out on the draft, then Hydrogen returned HTTP 503. |
| abstain-commercial-snow-board-price | Super VL (correct abstention). |
| false-premise-four-inch-tube | None. Super VL HTTP 503, then Hydrogen HTTP 503. Topic check by Flash-Lite (fallback, route only). |
| handwriting-e15-header | None. Super VL HTTP 503. Hydrogen was skipped because the turn needs the page image. |
| handwriting-remarks-and-highest-max | None shown. The claim check blocked both Super VL drafts because it could not read the page image. |
| handwriting-trace-depth-with-guidelines | None shown. The Super VL draft was withdrawn when a claim check timed out and its Flash-Lite fallback returned HTTP 503. |
| smoke-nist-speed-factors | None. Super VL timed out on the draft, then Hydrogen returned HTTP 503. |
| smoke-fmh1-wind-codes-scanned | None shown. The claim check rejected the Super VL draft; the correction got a Super VL timeout, then Hydrogen HTTP 503. |

Fallback-written answers: 1 of 9 (mercury labels, Hydrogen). It passed.

## Calls against the caps

| Provider | Used | Cap | 429 | 503 | 410 |
|---|---|---|---|---|---|
| NVIDIA | 64 (3 gate + 61 ledger) | 200 | 0 | 4 (Super VL 859, 877, 881, 884) | 0 |
| gemini-3.5-flash-lite | 10 | 40 | 0 | 1 (909) | 0 |
| gemini-4-hydrogen | 5 | 15 | 0 | 4 (871, 882, 914, 926) | 0 |

The ledger showed no Hydrogen use since Pacific midnight, so the cap stayed at 15 under the 20/day account limit. Usage outside this app's ledger is unknown. 13 Super VL attempts timed out on the client and stay `reserved` or `cancelled`. They are counted. No provider cooled and no other Gemini model was called.

## Remaining failure causes by first failed stage

From this run (7 failed cases):
- **Service (5).** Super VL timed out or returned HTTP 503 on the topic check, draft or claim check. Every fallback that followed also returned HTTP 503 (Hydrogen 4 of 5 calls, Flash-Lite 1 of 10). The 410 fix worked: no case ended on a retired model. Page-image turns have no fallback by design.
- **Parsing/OCR (1).** FMH-1 p54's repository OCR layer reads "112K" where the page prints "112KT". The claim check rejected a correct claim against that text.
- **Claim check on a page image (1).** Super VL could not read the handwritten E-15 page, so it blocked both drafts.
- **Retrieval (0).** Every failed case retrieved its gold pages.

Still open from earlier runs (AUDIT.md):
- **Parsing/OCR.** Codespace OCR loses the handwritten E-15 values and the X-mark dates.
- **Retrieval.** diagram-a5-stick-graduations missed NWSM p12.
- **Generation and completeness check.** The checks accepted answers that left out part of a required fact (xdoc-half-degree-rounding, diagram-b34-morning-row). One composite let a false handwritten premise pass.

## Verdict on demo readiness

Atlas is **not ready** for the teacher demo. Over all sealed runs, 6 of 26 holdout cases passed. In this run, 6 of the 9 cases that ran ended in a service error.

- **Exact identifiers and text facts:** close when the service responds. The mercury labels passed through the Hydrogen fallback. The B-91 case retrieved the right pages but got no answer from the service.
- **Abstention:** works. 1 of 1 holdout passed; the smoke abstention did not run.
- **Cross-document text:** closest to ready. 3 of 4 passed in earlier runs, with no critical error.
- **False premise:** unmeasured. The one case got no answer from the service.
- **Tables:** not ready. 1 of 4 holdout passed and the smoke table case got no answer.
- **Scanned typed pages:** not ready. An OCR-layer error made the check reject a correct answer.
- **Procedures and diagrams:** not ready. 0 of 2 and 0 of 3 passed.
- **Handwriting:** not ready. 0 of 3 passed. OCR loses the values, and the visual check cannot read the page.

The main blocker is provider availability: Super VL timeouts and 503s, and Hydrogen 503s. The 30 s stability gate passed and did not predict the run.
