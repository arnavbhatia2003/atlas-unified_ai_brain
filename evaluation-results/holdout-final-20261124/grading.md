# Holdout-final Part 2 grading: 24 November 2026

Status: **sealed run, stopped early.** The run used the 10 holdout and 6 smoke cases that had never run. It ran once with no retries. It stopped after 3 holdout cases because 3 consecutive cases ended in service failure. No smoke case ran. The cases are practice cases written by the implementation agent, so this is not T26. The grader is the implementation agent, using the report.md method of `evaluation-results/practice-holdout-20261123/report.md`: pass, critical error, omission, false abstention and first failed stage. A separate review checks this grading.

## Scope and rules

- The grader opened the gold only for the 3 cases that ran, after the run had finished (`unrun-cases.json`, filtered by id). The gold of the 13 unrun cases was not read.
- No case was re-run, retried or added. No model was called. No application code, prompt, setting, case or gold changed during grading.
- Sealed hashes before and after the run match 3f5e944 (`sealed-hashes-before.json`, `sealed-hashes-after.json`).
- Code: HEAD 2f6f679. The backend fingerprint matched (8b5c1125…, `fingerprint-check.json`).
- Backend: retained app database on loopback port 5433, separate from the test DB. Designed chains with no override: answer Super VL, Gemma 4 31B, gemini-4-hydrogen; fast Super VL, gemini-3.5-flash-lite. NVIDIA_MAX_RPM=30 (`backend-env-overrides.json`, `settings-check.json`). Tracing and Docling off. No data reset.
- Note: `ledger-final.json` shows nvidia_max_rpm 28 because a separate snapshot process read settings without the backend's process override. The backend itself ran at 30.
- Draft text is not retained. Case 1's draft was never checked, so its content is ungraded.

## Results by category (holdout)

| Category | Ran | Pass | Critical errors | Generated answers with an omission | False abstentions | Wrong draft blocked | Latency, s | Calls (NVIDIA + Flash-Lite) |
|---|---|---|---|---|---|---|---|---|
| Diagram | 1/1 | 0/1 | 0/1 | – (no answer) | 1/1 | 0 | 54.7 | 7 + 0 |
| Procedure | 2/2 | 0/2 | 0/2 | – (no answer) | 2/2 | 0 | 25.8, 16.1 | 6 + 1 |
| Identifier | 0/2 | – | – | – | – | – | – | 0 |
| Abstention | 0/1 | – | – | – | – | – | – | 0 |
| False premise | 0/1 | – | – | – | – | – | – | 0 |
| Handwriting | 0/3 | – | – | – | – | – | – | 0 |
| **All holdout** | **3/10** | **0/3** | **0/3** | **0/0** | **3/3** | **0** | 16.1–54.7 | **13 + 1** |
| Smoke (all categories) | 0/6 | – | – | – | – | – | – | 0 |

Fallback answers (answer text written by a later chain member): **0 of 3**. One fallback ran in a routing role only: case 2's topic check moved from Super VL (timeout) to Flash-Lite, which returned in scope. Flash-Lite wrote no answer text.

## Case grades

| # | Case | Outcome | Answering model | Critical | Omissions and notes | First failed stage | s / calls |
|---|---|---|---|---|---|---|---|
| 17 | diagram-a5-stick-graduations | fail: source excerpts | none shown. Super VL wrote a draft (attempt 837, 13,706 tokens), which was never checked | 0 | all 4 facts missing | **Retrieval**, then **service**. The 13 retrieved passages and the p13 visual source cover gold group p13 but not p12. Fact 4 (8-inch funnel to 2.53-inch tube, one-to-ten multiplication, one-tenth linear inch spacing) is stated only on NWSM p12 (checked in the source PDF's native text). The claim-check calls then failed: Super VL attempts 838 and 840 returned HTTP 503 and 839 was cancelled. Gemma and Hydrogen were skipped because they are not verified for page images. | 54.7 / 7 |
| 18 | procedure-snowfall-24h-max | fail: source excerpts | none. Topic check by **Flash-Lite (fallback, route only)** | 0 | all 4 facts missing | **Service**. Whole-document retrieval returned all 14 pages, including gold p6–7. The Super VL draft returned HTTP 503 (846). Gemma 4 31B then returned HTTP 410 (847). The chain moves on only after 404, 429, 503, a timeout or a connection error, so gemini-4-hydrogen was never tried. Super VL topic attempt 844 is still `reserved` after its timeout. | 25.8 / 3 + 1 Flash-Lite |
| 19 | procedure-snow-depth-trace | fail: source excerpts | none | 0 | all 5 facts missing | **Service**. Whole-document retrieval returned all 14 pages, including gold p10 and p11. The topic check succeeded on Super VL (848). The Super VL draft timed out (849, still `reserved`). Gemma 4 31B then returned HTTP 410 (850), which ended the chain before Hydrogen. | 16.1 / 3 |

No answer was shown, so no wrong value reached the user. The forbidden phrases of case 18 do not appear.

## Failures by first failed stage

- Retrieval: 1 of 3 (case 17, missed NWSM p12). The terminal failure was still service.
- Service: 2 of 3 as first stage, 3 of 3 as the terminal failure. Causes: Super VL HTTP 503 (3 attempts), Super VL timeouts (2 attempts, left `reserved`), and Gemma 4 31B HTTP 410 (2 of 2 calls). HTTP 410 is not a fallback trigger, so the chain never reached gemini-4-hydrogen.
- Parsing/OCR, generation and claim check: 0 measured. No draft reached a completed claim check.

## Calls against the caps

Window from 20:17:47Z, counting every dispatched attempt plus the 2 health probes (`calls-and-events.json`).

| Provider | Used | Cap | Notes |
|---|---|---|---|
| NVIDIA | 14 | 200 | 1 probe + 13 ledger attempts. Per case 7, 3, 3. |
| gemini-3.5-flash-lite | 2 | 40 | 1 probe + 1 topic check (845) |
| gemini-4-hydrogen | 0 | 10 | No Hydrogen use since Pacific midnight in the ledger |

- HTTP 503: 3 (838, 840, 846), all Super VL. HTTP 429: 0. No provider cooled.
- HTTP 410: 2 (847, 850), both Gemma 4 31B. The response body was not retained, so the reason (for example, end of life) is unconfirmed.
- 3 pending rows (841–843) were never dispatched and are not counted.

## Not run (13), still unseen

identifier-mercury-waste-labels, identifier-b91-omb-and-missing-letter, abstain-commercial-snow-board-price, false-premise-four-inch-tube, handwriting-e15-header, handwriting-remarks-and-highest-max, handwriting-trace-depth-with-guidelines; smoke-nist-speed-factors, smoke-fmh1-wind-codes-scanned, smoke-select-damaging-wind-si, smoke-abstain-ti-unit-price, smoke-mmts-limits-celsius, smoke-fmh1-squall-peak-wind.
