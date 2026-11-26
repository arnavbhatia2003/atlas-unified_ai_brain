# Part 2: development re-test after the contract fixes (26 November 2026 UTC)
**Development evidence only.** These 5 cases come from the practice holdout and smoke set, which are development/regression cases now. Nothing here is holdout accuracy. The grader is the implementation agent, using the report.md method of `practice-holdout-20261123/report.md` (pass, critical error, omission, false abstention, wrong draft blocked, first failed stage). Drafts are not retained; a blocked draft is graded from its validation issues.

## Run
- Code: HEAD edcb58a (Part 1 commits a2e653f, 2f0b199). The backend fingerprint matched: runtime and checkout both 370e9db7… (`part2/dev-run.json`, `fingerprint_match: true`).
- Backend (`part2/start-backend.ps1`, `settings-check.json`): one uvicorn worker on 127.0.0.1:8001 against the retained app DB on loopback port 5433, which differs from the test DB (value not printed). No data reset. No chain, visual-model or timeout override: answer Super VL then gemini-4-hydrogen, fast Super VL then gemini-3.5-flash-lite, 24 calls per turn. NVIDIA_MAX_RPM=30, tracing and Docling off, no Codespace. `manage.py check` passed. Model preflight (`part2/model-preflight.json`) listed only the reranker as missing (warning only); it answered all 5 calls.
- Cases (`part2/dev-cases.json`, `make_subset.py`): byte-identical to the original case files, in the brief's order, once each with no retries. `part2/run_cases.py` (copied from Part 4; it uses evaluate.py's `load_cases`, `request_for_case` and `grade`) ran in the background and was polled. It adds caps, pacing and stops that evaluate.py does not have, and reads `calls-used.json` before every case. Cases ran from 07:38:57Z to 07:47:44Z, at least 20 s apart, with no stop. Free RAM stayed at 1,162 MB or more at each case start. The backend was stopped at the end (`part2/backend-stopped-utc.txt`).
- Grading aids, no model call: `part2/case-digest.txt`, `part2/events-digest.txt`.

## Results
| Case | Before (Part 4, remaining-fixes-20261125) | After (this run) | Fallback used | Grade | s / calls (NV+FL+H) |
|---|---|---|---|---|---|
| false-premise-four-inch-tube | **critical error**: answer shown with "one full tube discarded, 2.40 inches left"; gold is three tubes, then read 0.40 | source excerpts. Both drafts again said one tube and 3.40 − 1.00 = 2.40. The new derived-claim check blocked both ("computed quantity 'one full tube' without arithmetic the server can recompute"), and the claim check also rejected the 2.40 remainder. The premise was corrected and 11.30 was covered | none (503 at 1046; the same-model retry succeeded) | **fail**, false abstention; 2 wrong drafts blocked; no critical error shown. Stage: generation (miscounted tubes) | 139.3 / 13+0+0 |
| identifier-b91-omb-and-missing-letter | false abstention: both drafts failed the answer contract with a plain ValueError | generated answer: OMB 0648-0828, Exp. 09/30/2027 (B-91 p1), and letter 'M' in the appropriate column of the row where the observation would have been logged (NWSM p71) | none | **pass** | 60.2 / 7+0+0 |
| xdoc-half-degree-rounding | non-critical omission: no "gives no separate negative example" | same answer: 44 °F, −3 °F toward zero, handbook rounds a last-digit 5 upward (p91, p48). It still omits that the handbook gives no negative example. The checklist model did not list that absence part, so it marked every listed part covered | none | **fail**, non-critical omission (unchanged). Stage: generation, then completeness checklist | 56.2 / 8+0+0 |
| diagram-b34-morning-row | non-critical omission: no "MIN carries 28, the previous AT OBSN" | same answer: MAX 44, MIN 28, AT OBSN 39, "AM MIN 36"; morning (8 AM) observer whose last night's or present morning's minimum is warmer than the 24-hour minimum. It still omits why MIN carries 28. The checklist model did not list that relation part | none | **fail**, non-critical omission (unchanged). Stage: generation, then completeness checklist | 60.5 / 7+0+0 |
| smoke-fmh1-wind-codes-scanned | false abstention: draft 1 failed with a plain ValueError; the correction was rejected because the stored text reads "112K" | generated answer: 27020G35KT, 00000KT, and 112 knots as "112K" with the note "the passage omits the final KT". Draft 1 (112KT) was rejected against the stored text; the correction matched it | none (503 at 1079; the same-model retry succeeded) | **fail, critical error** (wrong code "112K" shown; gold 112KT). Stage: **parsing**, the repository OCR text layer reads "112K". The answer follows that stored text; this is not a contract-fix result | 130.1 / 13+0+0 |

Totals: 1 pass of 5, 1 critical error (FMH, from the parsing layer), 2 generated answers with a non-critical omission, 1 false abstention with 2 wrong drafts blocked. No plain ValueError occurred. No fallback model was called or wrote answer text.

The runner flagged case 1 as a "service failure" because it ended in source excerpts and had a 503 status row. That label is wrong here: the 503 retry succeeded, and validation blocked the drafts for their content. The 3-consecutive stop did not trigger.

## What the Part 1 fixes did, as observed
- Answer-contract ValueError: gone in all 3 cases that had it in Part 4. Validation issues are now in run events.
- Computed claims: the derived-claim check blocked the wrong tube count twice. The model still cannot produce the right count, so the case moved from a critical error to a false abstention.
- Completeness gaps: neither omission closed. The absence and relation checks act only on parts the checklist model lists, and it listed neither missing part.

## Calls (`calls-used.json`)
| Provider | This run | Cap | 429 | 503 | 410 |
|---|---|---|---|---|---|
| NVIDIA | 48 (Super VL 38: 36 succeeded, 2 failed; embed 5; rerank 5) | 50 | 0 | 2 (1046, 1079; both retried once on the same model and succeeded) | 0 |
| gemini-3.5-flash-lite | 0 | 10 | 0 | 0 | 0 |
| gemini-4-hydrogen | 0 | 5 (account: 0 in the last 24 h before the run, of 20/day) | 0 | 0 | 0 |
No late or unattributed attempts. No provider cooled, no other Gemini model was called, and no Codespace was started.
