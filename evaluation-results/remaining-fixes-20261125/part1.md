# Part 1: provider reliability on the free tiers (25 November 2026)

Development evidence only. The practice-holdout and smoke cases are now development/regression cases; nothing here is holdout accuracy.

## (a) Transport retry
- Before: one attempt per model inside a chain; a 503 or timeout went straight to the next member.
- After: one delayed same-model retry after HTTP 503 or a timeout. Retry-After up to 30 s is honoured, otherwise 1-3 s jitter. Skipped when the pause plus one more attempt does not fit the operation deadline. Each retry is admitted and counted like any call. 4xx is never retried (429 cools, 404/410 retire). Streams retry only before the first chunk.
- Offline only; not measured live.

## (b) Latency (`latency-01.json`, `measure_latency.py`)
Successful Super VL replies, seconds (ledger finish minus dispatch):

| Role | n | p50 | p90 | p95 | max | over 15 s |
|---|---|---|---|---|---|---|
| Topic check | 25 | 8.5 | 23.3 | 26.2 | 26.3 | 8 |
| Draft (whole stream) | 27 | 14.3 | 23.9 | 25.8 | 27.1 | 12 |
| Claim/coverage check | 133 | 11.1 | 19.3 | 21.8 | 27.3 | 39 |
| Whole ledger | 478 | 2.7 | 17.1 | 20.9 | 27.3 | 68 (0 over 30 s) |

Settings: CHAT_FALLBACK_TIMEOUT_SECONDS 15 -> 30; CHAT_GENERATION_TIMEOUT_SECONDS (draft deadline) 90 -> 150 (2 x 30 s + 3 s backoff = 63 s, plus the slowest measured Hydrogen response, 71.7 s); text topic-check deadline 50 -> 146 s.
Limit: timed-out attempts have no finish time, so the latency of calls that never answered within the old timeout is censored.

## (c) Visual fallback (`vision-probe/`)
- hydrogen-png-01.json: HTTP 503 (18.7 s).
- hydrogen-pdf-01.json: image-only PDF page through visual_content, HTTP 503 (18.0 s). PDF-page reading unmeasured.
- hydrogen-png-02.json: completed, answer PUMP-13, exact_visual_identifier=True, 23.4 s, 1,317 input tokens. Prompt hash c662ff69... is the app's Gemini `file` block from provider_messages, so the image reached the model through the app's path.
- Result: gemini-4-hydrogen added to CHAT_VISUAL_MODELS.

## Calls (`calls-used.json`)
NVIDIA 0, gemini-3.5-flash-lite 0, gemini-4-hydrogen 3 (2 x 503, 1 pass). No 429, no 410. App ledger showed 5 Hydrogen calls since Pacific midnight before the probe (`usage-before-probe-01.json`).

## Tests
Full offline suite, tracing disabled, dedicated test DB: run 1 710 passed, run 2 710 passed (`part1-suite-run1.txt`, `part1-suite-run2.txt`). The first attempt failed 1 new test that used a PDF block NVIDIA cannot carry; the test was fixed (`part1-suite-run0-failed.txt`).
Review P1-R1 added (b) regressions: Settings defaults 30/150 and `.env.example` agree, and the text topic budget is 2(2t+3)+20 (146 s at t=30) while the visual one is min(120, draft deadline). Runs 3 and 4: 713 passed each (`part1-suite-run3.txt`, `part1-suite-run4.txt`).
