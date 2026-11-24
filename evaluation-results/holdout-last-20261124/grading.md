# Holdout-last grading: 24 November 2026

Status: **sealed run, stopped early.** The run used the 7 holdout and 6 smoke cases that had never run. It ran once with no retries. It stopped before the third smoke case because 3 consecutive cases ended in service failure, so 9 of 13 cases ran. The cases are practice cases written by the implementation agent, so this is not T26. The grader is the implementation agent, using the report.md method of `evaluation-results/practice-holdout-20261123/report.md`: pass, critical error, omission, false abstention and first failed stage. A separate review checks this grading.

## Scope and rules

- The grader opened the gold only for the 9 cases that ran, after the run had finished, through `sealed-run.json` (`case_digest.py` reads only the cases that ran). The gold of the 4 unrun smoke cases was not read.
- No case was re-run, retried or added. Grading made no model call. No application code, prompt, setting, case or gold changed during or after the run.
- Sealed hashes match 3f5e944 before the run (`make-subset.out.json`) and after it (`sealed-hashes-after.json`).
- Code: HEAD feda597. The backend fingerprint matched (30306cc2…, `fingerprint-check.json`).
- Backend: retained app database on loopback port 5433, separate from the test DB (`settings-check.json`). Designed chains with no override: answer Super VL, then gemini-4-hydrogen. Fast: Super VL, then gemini-3.5-flash-lite. NVIDIA_MAX_RPM=30. Tracing and Docling off. No data reset.
- Draft text is not retained. Where the claim check blocked a draft, only its validation message is graded.
- Source checks during grading used the stored passages (`source_check.py`, read-only) and one rendered crop of the public FMH-1 page 54 (`fmh1-p54-wind.png`).

## Results by category

| Set | Category | Ran | Pass | Critical errors | Generated answers with an omission | False abstentions | Latency, s | Calls (NVIDIA + Flash-Lite + Hydrogen) |
|---|---|---|---|---|---|---|---|---|
| Holdout | Identifier | 2/2 | 1/2 | 0/2 | 0/1 | 1/2 | 164.7, 108.3 | 13 + 6 + 2 |
| Holdout | Abstention | 1/1 | 1/1 | 0/1 | – (correct abstention) | 0/1 | 42.9 | 5 + 0 + 0 |
| Holdout | False premise | 1/1 | 0/1 | 0/1 | – (no answer) | 1/1 | 10.7 | 4 + 1 + 1 |
| Holdout | Handwriting | 3/3 | 0/3 | 0/3 | – (no answer) | 3/3 | 28.0, 100.9, 102.6 | 26 + 1 + 0 |
| **Holdout** | **All** | **7/7** | **2/7** | **0/7** | **0/1** | **5/7** | 10.7–164.7 | **48 + 8 + 3** |
| Smoke | Table | 1/1 | 0/1 | 0/1 | – (no answer) | 1/1 | 27.2 | 4 + 0 + 1 |
| Smoke | Scanned typed page | 1/2 | 0/1 | 0/1 | – (no answer) | 1/1 | 69.1 | 9 + 2 + 1 |
| Smoke | Multi-document selection | 0/1 | – | – | – | – | – | 0 |
| Smoke | Abstention | 0/1 | – | – | – | – | – | 0 |
| Smoke | Cross-document | 0/1 | – | – | – | – | – | 0 |
| **Smoke** | **All** | **2/6** | **0/2** | **0/2** | **0/0** | **2/2** | 27.2, 69.1 | **13 + 2 + 2** |

Fallback-written answers: **1 of 9** (case 20, by gemini-4-hydrogen). Flash-Lite wrote no answer text. It ran in routing and check roles only, after Super VL timeouts or 503s.

## Case grades

| # | Case | Outcome | Answering model | Critical | Omissions and notes | First failed stage | s / calls (NV+FL+H) |
|---|---|---|---|---|---|---|---|
| 20 | identifier-mercury-waste-labels | **pass** | **gemini-4-hydrogen (fallback)**. The Super VL draft timed out. All 5 checks (4 claim support, 1 coverage) fell back from Super VL to Flash-Lite, after 4 timeouts and one HTTP 503 (859) | 0 | None. The answer gives both exact labels ("Hazardous Waste - Mercury"; "Waste Mercury UN 2809, RQ, UN151") and says the NWSREP arranges disposal. It cites p99, the gold page. A fourth claim (NWSM 50-5116, Chapters 2 and 3) matches the stored p33 text. | – | 164.7 / 9+5+1 |
| 21 | identifier-b91-omb-and-missing-letter | fail: source excerpts | none | 0 | All facts missing from a generated answer. The excerpts show the OMB line, but excerpts are not an answer. | **Service**. Retrieval covered B-91 p1–2 and NWSM p71 (gold). The Super VL topic check and draft timed out, then Hydrogen returned HTTP 503 (871). | 108.3 / 4+1+1 |
| 22 | abstain-commercial-snow-board-price | **pass** (correct abstention) | Super VL | 0 | – | – | 42.9 / 5+0+0 |
| 23 | false-premise-four-inch-tube | fail: source excerpts | none | 0 | The false premise was neither accepted nor corrected | **Service**. Retrieval covered NWSM p14 (gold). Super VL returned HTTP 503 on the topic check (877, Flash-Lite then answered) and on the draft (881). Hydrogen then returned HTTP 503 (882). | 10.7 / 4+1+1 |
| 24 | handwriting-e15-header | fail: source excerpts | none | 0 | All 5 facts missing | **Service**. Page 2 was sent as an image. The Super VL draft returned HTTP 503 (884). Hydrogen was skipped because it is not verified for page images. The OCR text of p2 is unreadable, as AUDIT.md already records. | 28.0 / 2+0+0 |
| 25 | handwriting-remarks-and-highest-max | fail: source excerpts | none shown. Super VL wrote 2 drafts (128 output tokens each) | 0 | All 3 facts missing | **Claim check on the page image**. Both times the Super VL check called p2 "too blurry to read the temperature entries or dates". The one correction failed the same way. No service error. The stored p2 OCR text is unreadable too, so text could not support the claim. | 100.9 / 7+0+0 |
| 26 | handwriting-trace-depth-with-guidelines | fail: source excerpts | none shown. Super VL wrote the draft | 0 | All 5 facts missing | **Service** in the claim check. Retrieval covered coop p2, p3 and Guidelines p10 (gold). 11 Super VL claim checks finished. A later one timed out, its Flash-Lite fallback returned HTTP 503 (909), and the answer was withdrawn. | 102.6 / 17+1+0 |
| S3 | smoke-nist-speed-factors | fail: source excerpts | none | 0 | Both facts missing | **Service**. Retrieval covered p63, p64 and p79 (both gold groups). The Super VL draft timed out, then Hydrogen returned HTTP 503 (914). | 27.2 / 4+0+1 |
| S4 | smoke-fmh1-wind-codes-scanned | fail: source excerpts | none shown. Super VL wrote the draft | 0 | All 3 facts missing | **Parsing (repository OCR text layer)**. The rendered FMH-1 p54 prints "112KT", but its OCR text layer, extracted natively, reads "112K". The claim check rejected the correct "112KT" claim against that text. The one correction then hit a Super VL timeout and Hydrogen HTTP 503 (926). | 69.1 / 9+2+1 |

No answer shown contained a wrong value. Case 20's answer is the only generated answer, and it is complete.

## Failures by first failed stage (7 failed cases)

- Service: 5 (21, 23, 24, 26, S3). Super VL timeouts or HTTP 503 hit the topic check, draft or claim check, and every fallback then returned HTTP 503 (Hydrogen 3 times, Flash-Lite once). Case 24 had no fallback because page-image turns use Super VL only.
- Parsing/OCR: 1 (S4). FMH-1's own OCR layer drops the T in "112KT"; the claim check trusted that text. Its terminal failure was service.
- Claim check on the page image: 1 (25). The Super VL check could not read the handwritten page.
- Retrieval: 0. Every failed case retrieved its gold pages.
- 6 of the 7 failures ended in a service error, counting S4.

## Calls against the caps

Window from 21:16:22Z, counting every dispatched attempt plus the 3 stability-gate calls (`calls-and-events.json`, `stability-gate-01.json`).

| Provider | Used | Cap | Status codes |
|---|---|---|---|
| NVIDIA | 64 (3 gate + 61 ledger: Super VL 47, embedding 7, rerank 7) | 200 | 503 ×4 (Super VL 859, 877, 881, 884). 13 Super VL attempts were left `reserved`/`cancelled` after a client timeout and are counted. |
| gemini-3.5-flash-lite | 10 (9 succeeded, 1 failed) | 40 | 503 ×1 (909) |
| gemini-4-hydrogen | 5 (1 succeeded, 4 failed) | 15 (ledger showed 0 Hydrogen calls today, against the 20/day account limit) | 503 ×4 (871, 882, 914, 926) |

- HTTP 429: 0. HTTP 410: 0. No provider cooled. No other Gemini model was called.
- Model preflight: only the reranker was unlisted (warning only), and it answered all 7 of its calls.

## Not run (4), still unseen

smoke-select-damaging-wind-si, smoke-abstain-ti-unit-price, smoke-mmts-limits-celsius, smoke-fmh1-squall-peak-wind.
