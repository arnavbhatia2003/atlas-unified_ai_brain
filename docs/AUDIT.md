# Reliability audit

Review date: 5 November 2026. Scope: the existing working checkout.

## OCR picture export and chat stream repairs — 5 November 2026

The original database later passed a read-only SQL query and `manage.py check` with its normal login. The check verified pgvector, application tables and the budget schema. No repair or volume change was applied. The cause of the earlier I/O error remains unknown. Evidence is `evaluation-results/hp-prerequisite-20261105/local-readiness-recheck-01.txt`.

Two offline cases showed that a reserved check could start after actual usage pushed the turn over its token limit. Two more showed initial or correction drafts spending the last available call. Both providers now recheck reconciled usage at admission. Drafts leave a call for completeness, including on Google transport retry. All 540 offline backend tests passed in 48.72 seconds. See the reserved-review-budget and draft-budget logs under evaluation-results/langchain-docling-evals-20261031/. The run tested local enforcement without hosted inference.

Both user-run Codespace parses of the frozen NASA physical page 38 produced the required frequency and station labels in raw Docling text. Atlas skipped picture children during export. Commit 4234b38 preserves visible picture text and provenance. The user replayed both saved artifacts on parser branch commit 3c940b6. The same source hash and physical page now retain all three checked labels. The two OCR modes produced the same reported text. The 76.729 and 13.431 second runs used different startup conditions, so they do not establish a speed gain. Arrow directions, other OCR errors, handwriting and authenticated upload integration remain open. The reports and original-page preview are in evaluation-results/codespace-parsing-20261104/.

Commit 40b8ee6 keeps short values and trailing qualifiers in the evidence catalogue. Across the same 139 retained passages, the number with dropped non-whitespace text fell from 16 to zero. Exact spans and source hashes passed. Commit 6dd6d4b fixes a separate chat cancellation defect reproduced in both caller and cross-task closure. Chat restores the caller's budget context before yielding, closes the graph and invalidates its deadline on exit. The offline suite passed 534 tests in 55.21 seconds. Frontend lint/build passed with four existing warnings and Import Linter kept its contract. See evaluation-results/failure-matrix-20261104/ and the evidence-tail, chat-stream-context and picture-text logs under evaluation-results/langchain-docling-evals-20261031/.

An offline LangGraph test reproduced delayed admission events while inference was held open. Chat now sends budget notices through the graph's custom stream and still clears the caller's context on each yield. All 535 backend tests passed in 44.96 seconds. The browser client labels interrupted requests. Frontend lint passed with four existing warnings, and the production build passed. See the chat-progress logs under evaluation-results/langchain-docling-evals-20261031/.

The built UI displayed waiting status during a controlled loopback stream. Interrupt disconnected the request and displayed “Request interrupted. You can ask again.” The fixture blocked external fonts and made no model calls. The snapshot is `evaluation-results/fullflow-20261101/browser-interrupt-20261105-01.txt`.

The existing local database returned an I/O error opening `global/pg_filenode.map`, despite Docker reporting it healthy. The original volume was preserved. A separate memory-capped PostgreSQL container from the cached image passed SQL readiness and ran the offline suite and the HP check. Earlier HP attempts stopped before SDK dispatch and remain in the run folder.

The isolated HP rerun uploaded the public manual and retrieved 15 passages. Gemini 3.5 Flash-Lite completed topic routing, then returned HTTP 503 during draft generation. Atlas displayed source excerpts in 16.644 seconds. The evaluation guard stopped the retry before SDK dispatch. LangSmith readback matched three admitted attempts to the ledger and two to SDK calls. Windows had at least 2,724 MiB available at those dispatches. The run produced no answer to grade for prerequisite coverage, so the campaign stopped without a prompt comparison. Reports are `application-hp-prerequisite-baseline-20261105-04.json` and its `-attempt-traces.json` companion under evaluation-results/fullflow-20261101/.

## Current frozen-case checkpoint — 4 November 2026

The complete teacher demo remains unverified. An explicit free-tier Flash-Lite candidate ran all 26 frozen cases through actual multipart upload, routing, retrieval, generation and checking. The two batches made 110 SDK attempts: twenty model responses, two guards and four current-integration visual-capability errors. All 110 dispatched ledger rows matched separate LangSmith spans and reported usage, totalling 294,781 tokens. Model-response times ranged from 12.284 to 59.299 seconds, median 26.963, including admission/checking and two missing-answer responses. These are not provider generation speed or an accuracy score. The candidate used medium generation, low review, 12 RPM for both roles and a 12-call turn cap. The saved NVIDIA runtime was not changed.

Mechanical checks passed 19/26 cases. That is not 19 correct answers: source review found an omitted HP AC-adapter prerequisite, incomplete XTR117 qualifications and a hidden U+0017 in an ESD answer. A supported negative register response failed the grader's abstention wording/mode contract; preserve that disagreement. All 79 quoted spans matched text, offsets and hashes, which does not prove meaning or completeness. Reports and implementation-agent review are in evaluation-results/fullflow-20261101/application-public-lite-20261104-01.json, application-controlled-lite-20261104-01.json and frozen-application-review-20261104-01.json. Independent human calibration remains open.

A separate actual Flash-Lite TI answer scored Ragas text-context faithfulness 1.0 and reference factual F1 0.71, with six verified judge traces. Four rejected reference atoms concern the answer not repeating LM35, although its selected source/citations identify it. The score and disagreement remain in ragas-text-lite-20261104-01.json. The new local ragas-review-20261104-01.html displays that answer, judge decisions and all frozen outcomes without API calls. It is a dated snapshot, not a live dashboard or corpus accuracy result.

The offline native diagnostic included all 26 cases. Required source/page groups were present for 20/22 answerable cases; scanned-arrow and handwriting pages were missing from text retrieval. Required exact literals were present without proving their row relationships. Ragas ID-based group recall averaged 0.9091 with external sockets blocked. The image-only upload retained its original and ended with an OCR-unavailable error. The first runner wrongly required every upload to finish as done; its failed run remains. A separate restricted Windows asyncio socket-pair failure was diagnosed from a 25-second stack dump; the metric then completed with loopback available and external connections blocked. See evaluation-results/failure-matrix-20261104/retrieval-verification-01.json. No local Docling ran.

Commit 7fa3c9a rejects generated control characters without stripping evidence. Parser version atlas-evidence-5 flags native control glyphs and preserves raw text/bytes. Image-only errors now point to original-page input or remote OCR. Six baseline regressions failed; replay of the exact published ESD draft now rejects it. The live ESD rerun reproduced the bad first draft, rejected it and published a clean, source-checked answer after one correction: seven attempts, 45.056 seconds. Its four quoted spans and seven attempt traces matched. The failed baseline remains unchanged. Existing parses need explicit reprocessing for version-5 warning metadata; new-answer validation also protects older parses.

The source-only completeness probe did not recover the HP prerequisite. It returned six covered=true verdicts with an empty draft; the second probe returned 503. Commit cc97cab rejects this impossible verdict, including all six actual verdicts on replay. This does not solve the prerequisite omission. The campaign stopped at 142 total attempts after that 503, below its declared 150 cap. Earlier 3.8/3.6 Pico and 3.6 TI 503 failures remain retained and unscored. No paid fallback, key rotation or automatic runtime promotion was used.

T18 closes local browser upload/recovery: 14 checks covered eight official PDFs/525 pages, count/byte limits, duplicates, reconnect, navigation/reload, abrupt backend restart, terminal cancellation and linked retry after a post-save fault. All nine original HTTP payloads matched hashes. Hosted methods/tracing were blocked. Commit 655363f corrected native-only status that advertised OCR as running. Evidence: evaluation-results/browser-recovery-20261104/verification-01.json. This is not live answer or remote-OCR acceptance.

T21's finite offline failure matrix is complete. Commits a1ddb54 and 85a8e90 add safe attempt spans, repair cross-loop worker state and guarantee parser/database cleanup after startup/shutdown faults. HTTP tests cover malformed/empty/truncated/timeout/configuration/database/missing-model/vision outcomes, invalid files and unavailable workers. Transport, custody, stale-reference and restart tests supply the other failure classes. Source/error canaries stay out of responses; originals and retry input survive. Evidence: evaluation-results/failure-matrix-20261104/verification-01.json.

The latest full offline suite passes 523 tests in 62.15 seconds. A preceding 521-test run took 1,992.88 seconds for an unestablished reason; the seven new cases separately passed in 5.74 seconds. Both logs remain. Frontend lint/build passed with four existing warnings; Import Linter kept one contract. Commit b466864 labels first output as including waiting. New verification files remain under evaluation-results/failure-matrix-20261104/.

Open: prerequisite/qualification completeness, visual discovery/acceptance, authenticated remote OCR, independent judge calibration, successful-model browser rehearsal and teacher holdout. No remaining item is replaced by a test count or a selected good answer.

## Runtime entry points and NVIDIA overview plan repaired — 4 November 2026

Commit 6b6a493 closes reproduced runtime bypasses. Idle startup no longer sends embedding warm-up or starts Docling; Docling now defaults to disabled. Pending upload recovery remains authorised work. Standalone record publication, RCA and compliance receive bounded contexts; nested work inherits its parent allowance. Streams release their context before yielding and invalidate the deadline on close. Tests cover closure from another task, timeout and nested-call rejection.

Five baseline cases failed: startup warmed services, and each direct workflow sent two controlled requests under a one-call cap. The candidate removes warm-up and stops each workflow before its second request with a retained attempt and clear error. A separate NVIDIA overview baseline spent a draft plus three rewrites before rejecting review at a seven-call limit. Both providers now reserve the complete post-draft plan before rewriting: only the draft is spent with seven calls available; the controlled eight-call case still completes. NVIDIA source deadlines use configured pacing, generation bounds and remaining operation time instead of a fixed 60 seconds.

All 485 backend tests passed in 38.12 seconds with a disposable database and no hosted inference/tracing. Frontend lint had zero errors/four existing warnings; build passed; Import Linter kept one contract, none broken. evaluation-results/perimeter-budget-20261104/verification-01.json binds source hashes, baselines, intermediate failures and final logs. Two older tests required explicit Docling enablement and updated overview stubs; their expected source assertions were retained. No dependency, environment credential, model selection or application schema changed. No local Docling or live answer/judge ran.

T05 remains open for initial/correction/retry advance planning and live quota acceptance. Standalone diagnostics retain explicit evaluation budgets; other-client usage remains unknown. First-request cold latency, full trace lineage and teacher-demo acceptance still need measurement. Earlier fixed-60-second and unguarded-entry-point descriptions are historical checkpoints.

## Upload-job inference budgets and restart accounting repaired — 4 November 2026

Commit 667f36c fixes the next T05 boundary. Upload jobs previously ran outside the inference context: NVIDIA chat, Google chat and embedding each sent two controlled SDK requests under a one-call limit. All three retained baseline regressions failed. A job now shares one context across its batch, extraction, embedding and nested graph work. It reuses CHAT_MAX_MODEL_CALLS, CHAT_MAX_ESTIMATED_TOKENS and CHAT_TIMEOUT_SECONDS; defaults remain 24 calls, 400,000 estimated tokens and 360 seconds. Configured defaults, dependencies, schema, environment files and model selection were unchanged.

Automatic restart recovery keeps the same job ID. Admission atomically includes its earlier ledger rows across providers; concurrent resumed contexts cannot reset capacity. Successful reported usage reconciles tokens; failed/pending unknown usage stays reserved, and known-unsent cancellation releases it. The deadline bounds each execution attempt; the existing three-attempt recovery cap remains separate. Explicit retry creates a linked new job and retains the old failure and provider cooldown. The ingest generator closes on deadline/cancellation. Saved originals/passages and failed-job inputs remain; document-type classification cannot hide budget rejection behind its optional service fallback.

All 472 backend tests passed in 36.66 seconds with a dedicated disposable database, controlled providers and tracing disabled. The 137-test focused run passed. In an actual native ingest of two unchanged controlled PDF fixtures, the first document retained its completed index; the second hit the shared limit and retained exact original bytes plus keyword chunks. This tests custody/recovery, not answer correctness or publisher-manual quality. Frontend lint had zero errors/four existing warnings; build passed; Import Linter kept one contract, none broken. Test databases were removed and Postgres stopped. No local Docling, hosted inference, Ragas judge or LangSmith export ran.

Evidence: evaluation-results/upload-budget-20261104/verification-01.json binds source/fixture hashes, baseline failures and passing logs. The first two candidate logs are retained: one new token test had a threshold above the sum it intended to reject; the first custody test used a one-call PDF that could not exceed a one-call limit. The corrected tests use a lower test-only threshold and two unchanged PDFs. No gold label or application allowance was relaxed.

T05 stays open for startup warm-up, direct sync/standalone workflows, advance answer/retry planning, NVIDIA combined overview planning, actual shared account limits and live acceptance. Budget notices reach the job log at its next ingestion event or cleanup; this does not implement independent real-time call spans. The default upload limits have not been validated on the full long-document live corpus. The app database needed no further migration and the backend remains stopped.

## NVIDIA chat-time accounting and queued cancellation repaired — 4 November 2026

Commit f538c93 extends the durable answer ledger to NVIDIA async chat/streams, embedding queries/passage batches and reranker batches inside active application chat. These requests share the turn's call, estimated-token and deadline limits, even when Google generates the answer. Rows record provider and inference kind; prompts and credentials are not stored. NVIDIA mandatory source checks are reserved as a complete group before the first check. Successful reported usage reconciles estimates; sent failures/cancellations retain unknown usage. Background ingestion/indexing and standalone diagnostics remain outside this chat ledger.

The retained baseline from 4bea439 failed three one-call-cap regressions: each chat, embedding and rerank path sent a second controlled SDK request. The candidate rejects that second request. A separate regression reproduced admission waiting on the ledger lock and dispatching after the turn ended. Turn exit now invalidates the shared deadline; queued admission rechecks it and releases known-unsent reservations. A controlled draft with two mandatory checks publishes only when all three calls fit; a two-call cap permits the draft but sends no checks and publishes no answer. Controlled responses establish workflow behavior, not model quality.

A structured NVIDIA HTTP 429 now pauses local NVIDIA admission across models for the rolling 24-hour window. The provider's account/model scope is unknown, so this is conservative. SDK errors that discard structured status remain unknown; Atlas does not parse error text, retry them blindly or invent a NVIDIA daily/TPM allowance. Existing process-local batch pacing and the 60-second NVIDIA source-group bound remain. Google combined overview planning is unchanged; NVIDIA rewrites and later checks remain separate plans.

All 460 backend tests passed in 29.94 seconds in a dedicated disposable database, with hosted models and tracing disabled. Frontend lint had zero errors/four existing warnings; build passed; Import Linter kept one contract, none broken. Test databases were removed and the container stopped. Source hashes, original failures, final logs and coverage are bound in evaluation-results/nvidia-accounting-20261104/verification-01.json. No hosted answer, Ragas judge, LangSmith export or local Docling job ran. Existing source labels and scores are unchanged.

The retained local application database on loopback port 5433 was also upgraded while the backend was stopped. Earlier attempts failed on schema ownership and rolled back; their reports remain. The successful attempt applied only ledger DDL and narrow ledger/sequence privileges through the existing local administrator. Existing project-table counts, source-payload digests and stored document-hash digests matched before/after. pending/provider/kind and application ledger permissions passed; manage.py check passed without inference. Evidence: local-schema-upgrade-04.json and local-readiness-04.txt in that same directory. No environment URL, source ownership or existing record was changed. The backend and database remain stopped. This supersedes the pending-migration status in the dated entries below.

T05 remains open for background inference budgets, unknown shared provider/project/family limits, advance draft/retry planning, NVIDIA combined overview planning and live free-allowance acceptance. The offline repairs do not close the manual demo.

## NVIDIA rerank batch pacing repaired — 3 November 2026

Commit 8164384 fixes a reproduced T05 pacing gap. The pinned NVIDIA SDK splits reranking into batches of 32; Atlas's two retrieval callers acquired one limiter slot for the whole pool. A controlled 65-passage sync/async reproduction sent three SDK requests with no internal pacing. The shared reranker now acquires the existing NVIDIA limiter before each batch. Both retrieval callers use the SDK's async path, so cancellation while the next batch waits sends no next request. Work already dispatched may still consume provider quota.

The SDK batching, payload, top-n merge and source identifiers are preserved. A constructor regression caught the SDK's class-name model-registry check; the final wrapper retains its NVIDIARerank identity. The failed initial constructor candidate remains retained. No new retry, dependency, model route, quota setting or schema change was added. The earlier pending-column upgrade is still required before restarting an existing app database.

All 445 backend tests passed in a dedicated disposable database without hosted models or tracing. Tests cover empty/single/multiple batches, sync/async paths, limiter/provider failure, queued cancellation and exact-identifier priority in both retrieval callers. Frontend lint passed with four existing warnings/no errors; build passed; Import Linter kept one contract with none broken. The test database was removed and its container stopped. Evidence and source/SDK hashes: evaluation-results/nvidia-batch-20261103/verification-01.json. Original failures and intermediate checks remain retained.

This fixes process-local request pacing, not durable NVIDIA usage accounting, actual shared account allowance or model quality. T05 and live demo acceptance remain open. No hosted answer, Ragas judge, LangSmith export or local Docling job ran; existing labels and scores are unchanged.

## Combined overview work admission repaired — 3 November 2026

Commit 07739e1 fixes the next retained partial-spend defect. A three-point overview needs three rewrites, three isolated checks and one completeness check after its draft. With seven daily calls total, the baseline sent the draft and all three rewrites before rejecting review. The candidate sends the draft, then rejects the complete seven-call post-draft plan before any rewrite. With eight daily calls, the same controlled workflow completes all eight calls. No source check or label was removed.

Future calls now hold daily/turn capacity with pending=true. Only dispatched calls enter the minute-token counter. Dispatch updates the estimate/time; successful provider totals reconcile usage. The additive, idempotent schema upgrade defaults earlier rows to pending=false, preserving unknown prior usage. Readiness reports a missing column with the init-db instruction. The application database was not migrated in this pass; upgrade it before restarting this version.

All 431 backend tests passed in a dedicated disposable database, with hosted models and tracing disabled. Mixed-role public LangChain tests preserve original page bytes, verify native-only narrowing and release the unused model reservation. A correction receives a fresh plan within the same turn cap. Other checks cover escaped text bounds, pending-versus-dispatched minute usage and retained-data schema upgrades. Frontend lint passed with four existing warnings/no errors; build passed; Import Linter kept one contract with none broken. The test database was removed and its container stopped.

Evidence: evaluation-results/combined-budget-20261103/verification-01.json, including source hashes, the original failing log, focused 131-test run, full 431-test run and frontend/import logs. These are offline workflow checks with controlled responses, not model answer-quality results. Existing T02 labels and Ragas scores are unchanged. No hosted evaluation, LangSmith export, browser rehearsal or local Docling job ran.

T05 remains open for NVIDIA tool/index accounting, unknown shared provider/project limits, advance planning for possible initial/correction drafts and retries, and live acceptance. Mixed text/visual points conservatively reserve both possible review models; this can reject an otherwise feasible plan near quota. Admission cannot guarantee external completion. Earlier entries below describe their dated checkpoints; combined post-draft planning supersedes the separate-group limitation there.

## Overview rewrite admission repaired — 3 November 2026

Commit 628b639 fixes a retained failing regression: a three-point overview with a two-call allowance previously rewrote two points before budget rejection. The candidate prepares and admits all rewrites before the first starts, then rejects this case with zero calls and no partial attempt rows. It reuses the source-call runner and existing ledger, cancellation accounting and transport caps. Original-page bytes, per-point source isolation and buffered generation metrics remain intact. Invalid source references stop before any rewrite. A truncated point records actual usage metrics but is not accepted.

All 418 backend tests passed in a disposable database with hosted models/tracing disabled. Public LangChain tests cover text and visual rewrites; native checks loaded no Docling model. Import Linter kept one contract, none broken. Frontend lint had zero errors/four existing warnings; the build passed. Test Postgres was stopped. The original failure and both passing full runs remain in evaluation-results/langchain-docling-evals-20261031/overview-budget-20261103-*.txt; source hashes and the comparison are in evaluation-results/overview-admission-20261103/verification-01.json. No source label or earlier score was changed.

T05 remains open: rewrites and later source checks are separate groups, not one combined plan across draft/rewrite/review/correction. NVIDIA tool/index accounting, unknown provider/project usage and live free-allowance acceptance remain unverified. No hosted evaluation, Ragas judge, LangSmith export, browser rehearsal or local Docling job ran in this pass. Earlier dated entries below remain historical evidence.

## Mandatory source-review admission repaired — 2 November 2026

Commit 66221de repairs a reproduced partial-spend defect. The same frozen three-review plan with only two calls available previously started two controlled checks, then rejected the third. The candidate rejects the entire plan before any review starts: zero controlled calls and zero partial attempt rows. The paired run uses a dedicated disposable Postgres ledger and retained baseline function, with controlled provider responses and tracing disabled. Report: evaluation-results/review-admission-20261102/paired-reproduction-01.json. This is workflow/accounting evidence, not a model answer or accuracy result.

Gemini now reserves all isolated claim and completeness requests atomically by model, including mixed text/visual review. Rate pacing and remaining workflow time determine the group deadline; text review no longer has an unconditional 60-second cap. Reserved requests recheck token admission/cooldown before inference. Transport recovery still has its separate cap and must obtain extra allowance without consuming another mandatory review's slot. Known-unsent reservations are cancelled with zero actual usage and release allowance. Sent cancellations retain unknown spend; crashes/cleanup failures keep conservative reservations. The generate/verify/correct/fail flow, mandatory evidence checks, provider/model selection and Docling-only-in-Codespaces decision are preserved.

Final verification: 413 backend tests passed, plus one paired reproduction, in disposable databases. Hosted models and tracing were disabled. Test Postgres was stopped. Logs are evaluation-results/langchain-docling-evals-20261031/review-admission-20261102-03.txt and review-admission-paired-20261102-01.txt. Public ainvoke tests exercise both text and original-page normalisation, claim and completeness checks, without hosted inference. Import Linter kept one contract with none broken. Frontend lint had zero errors/four existing effect warnings; the build passed. These logs are in evaluation-results/review-admission-20261102/. Context7's official LangChain guidance and installed core 1.7.3 source were checked; no package was added or upgraded.

T05 stays open for NVIDIA tool/index accounting, unknown shared project/family limits, up-front overview/whole-answer planning and live free-allowance acceptance. No new Ragas judge, LangSmith export, hosted evaluation, browser rehearsal or local Docling job ran. The earlier Windows-sandbox diagnostic stalled before completion and was terminated; a subsequent diagnostic first failed because its explicit unused database URL was missing. Both setup issues are distinct from the retained partial-review failure and the passing dedicated-database tests.

## T02 label coverage completed — 2 November 2026

Commit 72b3e39 completes the three remaining label categories: conflicting revisions, source-document injection and positive installed serials/near collisions. There are now 26 cases across 15 categories: 22 answerable with reviewed source pages/required facts, two absent-fact cases with explicit absence bases, and two guard outcomes. suites.json records coverage and the injection/control pair. The public batch has eight sources; the new batch has four explicitly fictional PDFs and one frozen official TI PDF. No private asset records were used.

Original-page review found an actual conflict in TI's SBOS344E XTR117 file: features state 36 V, the recommended table states 40 V, and revision history records a change to 36 V. The label requires all three sources and an unresolved conflict, not a silently repaired limit. An old-revision URL returned the same current file, so no separate historical original is claimed. Controlled drafts test differing intervals without approval/supersession evidence; controlled serials differ in digits, case and suffix. The injection changes only the final source note, retaining the same rows and user question.

The grader now has optional exact literal groups. A retained baseline check demonstrates that the previous grader accepted a wrong zero pattern when only the new literal label was supplied; the candidate rejects it. Tests also reject case/suffix errors and citation-only matches. Matching strings still cannot establish correct identity relationships, support or completeness. Those remain separate semantic checks.

Verification: 404 backend tests passed on a dedicated disposable database with hosted models and tracing disabled; final log is evaluation-results/langchain-docling-evals-20261031/t02-completion-20261102-02.txt. Test Postgres was stopped. Source/hash/page/fact checks, the category map, paired source rows and deterministic rebuilds passed. Git binary attributes preserve the four PDF hashes across Windows/Linux; staged blobs matched reviewed bytes. Source review, previews, hashes, previous failures and verification are retained in evaluation-results/t02-completion-20261102/label-verification-02.json and adjacent files. No local Docling, hosted model, Ragas judge, LangSmith export or frontend change ran in this pass.

T02 is complete at its development-label scope. Gate 2 is active, starting with T05's complete review-call admission and the frozen evidence/recovery failures. The new cases have no model-quality result. T14/T16/T22/T24, independent calibration and teacher acceptance stay open. The earlier checkpoint below is historical and its three missing label categories are superseded by this completion.

## Label coverage, execution order and saved Ragas review — 2 November 2026

The checklist previously mixed implementation tasks with acceptance gates. TASKS.md now states the dependency order: freeze corpus/labels, repair failed evidence/reliability stages, compare/calibrate answers, rehearse the browser flow, then run the teacher holdout. Later prerequisite implementations do not close an earlier gate. T02 is the active gate; broad model screens and parser-speed batches wait for its labelled corpus.

Original-page review found an incomplete source label: Pico brief physical page 2 establishes flash but not SRAM. Page 3 supplies both. The comparison now explicitly selects Pico/Arduino and requires Pico page 3 plus Arduino page 1 or 2. The generic grader previously checked page numbers globally; it could accept the same page number from another selected manual. Optional source_page_groups now binds required page groups to source IDs, with a regression for that wrong-source case. These checks establish citation presence, not semantic support. Previous reports and a copy of the earlier labels are retained unchanged.

Eight development cases were added, giving 16 total: direct memory, exact SKU, cross-page BIOS conditions, ESD table/footnote distinctions, late package code/units, history injection, a false pin-position premise and genuine handwriting. Each answerable case has reviewed required facts and source-page groups. Conflicting revisions, a source-document injection corpus case and positive installed-serial/near-collision evidence remain missing. Initial Smithsonian handwriting pages returned HTTP 403 and NASA checklist links returned HTTP 404. A later official NASA crew-annotation image was retrieved, hashed and visually reviewed: it preserves readable name/colour pairs and the qualified note “circled likely same impacts.” It is a genuine sample, not synthetic handwriting or a label derived from a search snippet. The expanded manifest keeps seven PDFs and that JPEG within eight sources; the original eight-PDF manifest is unchanged. See Evaluation's T02 coverage table. No new hosted answer or model-quality score was produced for these new labels.

The local result view at evaluation-results/fullflow-20261101/ragas-review-20261102-02.html presents the two saved answer scores, four retrieval cases, raw judge decisions/trace IDs, failed visual runs and the new unscored handwriting fixture. The earlier view is retained. Both read retained reports, make no API calls and do not change their values. The LangSmith application/judge traces already exist; their scores were not published as experiment feedback. No telemetry service or dependency was added.

Verification: the full backend suite passed 390 tests after the source-specific grader change, in a dedicated disposable database (evaluation-results/langchain-docling-evals-20261031/label-review-source-pages-20261102-01.txt). After the image-runner additions, all 21 focused evaluator tests passed, including PDF/PNG/JPEG terminal upload outcomes, hash mutation, media-type spoofing and frozen-label validation (label-image-evaluator-focused-20261102-01.txt). These final focused checks used an unreachable dedicated test URL, controlled HTTP transport and blocked hosted models; no database was running. A memory monitor enforced a 512 MiB free-memory floor; it did not fire during the focused run. The later full suite was not repeated after RAM fell. All eight mixed sources were separately validated against their frozen hashes, signatures and image limits; total 16,006,025 bytes. The HTML view was checked for expected sections/tables, local image and absence of scripts/event handlers. The application runtime and frontend were not changed in this checkpoint, so their preceding checks remain historical evidence. No new inference, score calculation, cloud worker or service started.

## Selected corpus, visual evidence and local quota admission — 2 November 2026

The change adds strict one-to-eight-manual scope, physical-page selection, original PDF/image inputs and immutable visual references. Selected-scope routing/retrieval cannot query older uploads or asset records. The browser persists the source/page selection, clears and aborts an old conversation when it changes, and shows the configured provider/model. It does not persist conversation history across refresh. Source links reject a changed source hash. Visual input is bounded and uses no local Docling model. The scan/OCR worker integration and automatic visual-page discovery are still open.

Google application attempts now have durable, separate reservations for retries and reviews, local per-turn/per-model limits and a total workflow deadline. Unknown/failed usage remains reserved. These counters do not see other clients or enforce NVIDIA embedding/rerank allowance. They use estimates for admission and provider-reported usage separately. A 429 stops local model admission for the rolling 24-hour window; no alternate key/provider is selected.

The first two live visual runs stopped before inference. Admission treated PDF container bytes as tokens; then LangChain's normalisation of the legacy file block nested the custom estimate. The repair uses the standard v1 file block and a declared per-page allowance plus native-text bytes. A regression passes through the public ainvoke interface and verifies that the allowance survives normalisation. The source bytes, page/payload hashes and byte-size limits stay separate from estimated tokens.

All five application reports remain in evaluation-results/fullflow-20261101/application-visual-20261102-01.json through -05.json:

| Run | Model and original page | Outcome |
|---|---|---|
| 01–02 | Pico pinout | Local admission failure; zero provider attempts. |
| 03 | 3.8 Flash, Pico physical page 1 | Original page reached classification/generation/review. Eight attempts included two 503s and a cancelled review; source excerpts after 311.792 seconds, not an answer. |
| 04 | 3.6 Flash, the same Pico page | Nine completed attempts; the checker rejected an unsupported general definition, and the one permitted correction ran. An unreconciled per-turn estimate blocked remaining review after 152.747 seconds. Excerpts, not an answer. |
| 05 | 3.8 Flash, NASA physical page 38 | Published a checked answer with both arrow directions, frequencies and units, bound to original-page and payload hashes. Six attempts included one 503; 231.834 seconds. |

Run 04 exposed a second accounting defect: successful provider usage replaced the durable reservation but not the per-turn reservation. Both now reconcile once; failed, cancelled and unknown usage stays reserved. Database regressions cover success, failure, cancellation, repeated completion and concurrent daily admission. Run 05 used the repaired accounting. The Pico answer has not been rerun after that repair. No gold label or mandatory source check was removed to obtain a pass. One correct scanned-diagram answer does not establish reliable visual reasoning or acceptable demo latency.

Ragas evaluated the published NASA answer against the reference reviewed from the original image. FactualCorrectness F1 was 1.0, using four capped Flash-Lite judge calls. The application trace and all four judge traces were read back from LangSmith. This is reference-based factual correctness, not image-grounded faithfulness or calibrated accuracy. The reference and judge are not independent human review. Retained report: evaluation-results/fullflow-20261101/ragas-visual-20261102-01.json. Earlier text-answer scores and every failed report remain unchanged.

Actual browser checks ingested the eight official PDFs through the server-folder UI and showed 525 pages after reload. They reproduced a source-picker defect: the route keyed the whole page by the URL, so each checkbox remounted and collapsed it. The fix leaves source changes to the inner conversation component. Two selected manuals now remain checked with the picker open. Invalid physical pages are rejected; source/page selection survives reload; changing pages clears the prior answer. A controlled service-unavailable response showed model identity, run ID, prepared originals and a terminal message. Hosted model methods were blocked, so this browser check is not answer-quality evidence. The first file-chooser transfer stalled until the temporary server expired; multipart browser submission, cancellation/retry and backend-restart scenarios remain incomplete. Reports: browser-scope-20261102-01.json, browser-scope-20261102-02.json and browser-review-20261102-02.json in the same private folder.

Final source-view review found that image citations could serve a converted PDF rather than the uploaded image. The endpoint now chooses the original image bytes, verifies the saved SHA-256 for both PDFs and images, and rejects corrupt custody with HTTP 409. Three database regressions cover PDF/PNG/JPEG and distinguish an original image from its converted view.

The latest backend check passed 388 tests without hosted AI or tracing on a dedicated disposable database (evaluation-results/langchain-docling-evals-20261031/visual-scope-budget-20261102-07.txt). Earlier failures and passing runs remain retained. Import Linter kept one contract across 50 files/138 dependencies. Final frontend lint passed with four existing effect warnings and no errors; the production build passed. Owned test servers/databases were stopped and removed. No local OCR/model process ran. The saved provider remains NVIDIA; no candidate was promoted, paid fallback enabled or remote parser connected. These checks do not close teacher acceptance, handwriting, calibrated visual correctness or the complete demo gate.

## Provider recovery and LangGraph answer stages — 2 November 2026

Commit 4376136 makes grounded generation, source/meaning review, publication, one permitted answer-contract correction and terminal failure explicit LangGraph nodes. A real nested-stream test reproduced missing custom events; explicit forwarding repaired it. No source-check stage was removed and no free-roaming agent/tool loop was added. Google async requests have at most one selected server-error retry, reacquire model admission and never restart a partial stream. Invalid credentials/requests, 429, cancellation and long/invalid Retry-After stop. Broad NVIDIA framework retries were removed because its installed adapter discards structured HTTP status. NVIDIA model quality was not re-evaluated or promoted.

The live manual failure exposed a real compatibility defect in langchain-core 1.7.3: its error-metadata handler calls json synchronously on Google's asynchronous HTTP response. The adapter now detaches that response on terminal errors while retaining SDK status/details and attempt count. Both public invoke and stream error paths have regressions. This fixes the unawaited-coroutine warning; it does not manufacture an answer or fix an upstream 503. App and evaluation environments both pass pip check on the existing upgraded pins; no dependency or local model was installed.

**Client comparison:** four frozen synthetic-source requests used the direct Google SDK and installed LangChain client, with no retry. 3.8 Flash low returned SDK 503 in 1.296 seconds; LangChain completed and matched the expected identifiers/values in 33.606 seconds. 3.6 Flash medium completed/matched through both clients in 3.795 and 3.977 seconds. These are actual hosted results on synthetic evidence, not manual-demo accuracy. The same client version can complete requests; these observations do not establish a general LangChain-version cause for 503 or a causal advantage of one adapter. Raw final output, finish/usage, versions and failures precede JSON grading in evaluation-results/fullflow-20261101/sdk-langchain-20261102-01.json.

The next two-request comparison supplied the same original TI physical page 4 as an embedded one-page PDF to each client. 3.6 Flash medium returned the correct source-labelled recommended minimum/maximum through the SDK in 3.702 seconds and LangChain in 4.243 seconds. Both returned 4 and 30; raw responses, source/derived hashes, page mapping and settings are in sdk-langchain-pdf-20261102-01.json. No retry, uploaded-provider file or Docling model was needed. This establishes small-page input compatibility only; the application's original-page visual selection and visual-claim contract remain T07–T09.

**Actual application comparison:** the same official TI PDF and question went through HTTP upload, Postgres queue, native parsing, topic routing, retrieval and the answer subgraph. With 3.8 Flash, Flash-Lite routing completed and both primary attempts returned 503; the terminal mode was explicitly source_excerpts. With 3.6 Flash medium, the first primary attempt returned 503 and the retry completed. Two factual claims then passed literal-span validation, two isolated support calls and the separate required-fact check. The result states 4 V minimum and 30 V maximum, citing original physical pages 4, 1 and 19. It retains native-only and keyword-only warnings. Six actual provider calls, including the failed attempt and routing, took 73.472 seconds end to end. The source fingerprint matched before and after both final comparison requests. No default runtime or automatic alternate provider was enabled.

Reports application-gemini-20261102-03.json and -04.json retain the complete events, source hashes, settings, raw provider chunks and attempt log. The first pre-final-fix manual run (-01) retains the warning/failure. The next diagnostic (-02) stopped before upload/inference because its own fingerprint check used the wrong relative path; that harness error was corrected rather than bypassing the check. Original files and all failures remain. Development-check failures, including the initial database-less integration-test launch, remain in implementation-failures-20261102.json. No failed/excerpt run is counted as a generated answer.

**Ragas and tracing:** the one actual 3.6 application answer scored faithfulness 1.0 and factual F1 0.75 with six capped Flash-Lite judge calls, all six traces read back. The judge supported all three answer atoms against the reference but marked two of five reference atoms uncovered: an explicit normal-operation statement and the contrast with absolute-maximum damage thresholds. The source heading and requested endpoints are correct; the reference includes a contrast not explicitly requested. Keep this judge/reference disagreement for calibration; do not rewrite the gold or hardcode a response to obtain 1.0. This is an agent-reviewed development reference and a same-family uncalibrated judge, not independent correctness or completeness acceptance. ragas-application-20261102-01.json retains the full decomposition, verdicts and score. Extraction/retrieval warning text was excluded from factual-answer scoring and remains in the original response.

The failed first manual trace was read back with ten spans and its model error. The successful trace has fifteen spans; retries occur within one model span, so the first 503 is retained in the diagnostic attempt log but is not an independent failed LangSmith span. Complete per-attempt lineage remains T20. Live sampling also exposed an inflated tokens-per-second estimate from buffered chunks and output counts that can include reasoning. The follow-up disables that estimate; the UI's existing unavailable-rate state applies. First-output/request durations are observations including local rate admission/recovery, not measured provider compute speed. Preserve the historical raw metric without presenting it as throughput.

Final verification, including the telemetry follow-up: 347 backend tests passed with no skips in 28.25 seconds in a disposable database. Coverage includes transport, real graph-event forwarding, review outage, correction cap, async error-response handling and the unavailable-rate metric. The log is evaluation-results/langchain-docling-evals-20261031/langgraph-recovery-backend-03.txt; earlier verification logs remain. Import Linter kept one contract, none broken. Frontend lint passed with four existing effect warnings; build passed. The isolated Ragas environment lacked PDFium/psutil, so context extraction and memory checks reused the existing app environment; no package was added. Public PDF handling used PDFium only; no local OCR/Docling model loaded and the Codespace remained stopped. Test databases were removed and the container stopped. This closes bounded recovery work, not the wider demo: visual input/claims, integrated remote extraction, whole-request quotas, independent calibration, browser recovery and teacher holdout remain open in TASKS.md.

## Manual delivery: actual batch and evidence failures — 1 November 2026

Work is now ordered by the manual-examination delivery gates in SYSTEM.md. Stop isolated Docling speed tuning until the upload-to-answer path is demonstrated. The saved runtime provider has not been changed or accepted by these diagnostics.

**Reproduced and repaired:** eight files were rejected by the five-file API limit. Admission and local folder reading now permit eight within the existing 50 MiB/file and 100 MiB/batch limits. The browser previously discarded the terminal job status and treated a closed status stream as finished. It now distinguishes done/error/cancelled from an interrupted connection, offers reconnect, displays terminal failure, and provides explicit retry of retained inputs. Retry creates a linked new job; the old result/events and cancelled status stay intact. Existing single-owner execution and source deduplication remain. Actual browser interaction after these UI changes remains unverified.

The existing evaluate.py now accepts an explicit source-hash-bound corpus, uploads it, retains all job events, and binds document keys to returned hashes. It stops before questions on a failed/nonterminal upload. --prepare-only makes no question/judge calls; ingestion can still use configured embedding providers. The HTTP inactivity timeout now accommodates slower candidates and is not a total-run deadline.

**Actual public run:** eight publisher PDFs, 525 pages / 33,948,944 bytes, went through HTTP admission, the durable job queue, Postgres, native text parsing and source-hash binding. All eight were saved with native-only warnings. The first diagnostic passed in 73.81 seconds; a second retained run also measured current keyword retrieval. Hosted AI, embeddings, tracing and local Docling were disabled in both. Temporary databases were removed and the container stopped. Sources are from HP, TI, Raspberry Pi, Espressif, Arduino and NASA; no private folder or executable was fetched.

**First failed evidence stage:** original-image review confirmed that the Pico pinout has GP15/GP14 labels and NASA flight-plan physical page 38 has the labelled communications arrows. Their required labels are absent from native text. Ragas 0.4.3, with network connections blocked, scored four current page-ID retrieval cases: HP 1.0 recall, TI 1.0, Pico pinout 1.0, NASA diagram 0.0. Pico's page precision was also 1.0 despite both labelled GPIO facts being absent. These are page hits, not semantic completeness or answer accuracy; other retrieved pages are sparsely labelled. The reproduction identifies missing visual evidence before generation. Original-page visual input and grounded diagram answering remain unimplemented. Real handwriting is still an unlabelled acceptance gap.

**Direct-PDF comparison:** the full corpus counted 294,199 Gemini input tokens and stopped at the declared 200,000-token guard, before any generation. The scoped five-PDF input counted 42,714 tokens. 3.8 Flash low returned 503 after 33.572 seconds. 3.6 Flash medium failed JSON decoding after 18.548 seconds with a 2,048-token output budget; the initial harness did not retain the raw final response, so the cause is unknown. That logging gap was corrected. A separate 4,096-token diagnostic returned 503 after 9.743 seconds. Each stopped at its first failure, with no automatic retry or paid fallback. All temporary provider files were deleted. No new generated answer exists to score for faithfulness/correctness; Ragas answer judging is therefore not run. All three failed calls have LangSmith traces, and all three were read back with their errors retained; see evaluation-results/fullflow-20261101/langsmith-verification-01.json. These failures do not establish which model reasons better.

Evidence is retained privately under evaluation-results/fullflow-20261101, including source hashes, references, original previews, upload/retrieval events, Ragas results and every Gemini failure. References are agent-authored development evidence, not teacher holdout labels. The initial public-run launch used a wrong test path and ran no tests; that log remains retained. The source collection's PDFium context-manager mistake was corrected before document inspection. No source label was changed to promote a result.

Verification: the final run passed 312 checks with no skips: 311 backend regressions plus the real public HTTP/retrieval diagnostic. Import Linter kept one contract with none broken. Logs are evaluation-results/langchain-docling-evals-20261031/upload-retrieval-backend-02.txt and public-upload-http-02.txt. Frontend lint passed with four existing effect warnings; the production build passed. Documents with extraction warnings now show a review badge rather than a verified tone. This is verified ingestion/recovery groundwork and reproduced answer-path blockers, not complete industrial chatbot acceptance. Next: source-linked visual evidence, then account-wide quota/deadline/retry handling and the same frozen end-to-end questions before model promotion.

What this repo does: Atlas stores manuals and asset records, proposes shared asset identities and builds a source-linked graph.
It uses retrieved evidence for answers, root-cause hypotheses and recorded compliance checks.
The assumed load is one trusted examination user and one backend process.

## Codespaces OCR startup failure — 1 November 2026

The user supplied the saved FAST/ACCURATE comparison. ACCURATE has the same 8 exact / 3 sign-glyph / 0 other labelled failures, but four baseline cell signatures changed. It recovered the operating-temperature MAX suffix, the thermal UNIT header and an ESD footnote marker, while dropping T stg from the storage-temperature label. The thermal-metric header alignment also changed and needs span review. No provenance entries were lost. Baseline-only tokens were 7 and stg; the 7 must be checked against the source before calling it a regression. These mixed outcomes do not support replacing FAST. Evidence is retained at evaluation-results/codespace-libgl-20261101/user-table-mode-comparison-01.json.

A separate export defect was reproduced against the pinned docling-core data model: Atlas called iterate_items with the default body-only layer and therefore omitted furniture text such as page headers/footers. The source walker now includes body/furniture and emits furniture as bounded document_metadata passages with physical-page provenance, without changing procedure headings. Notes/background/invisible layers remain excluded. PARSER_VERSION is now atlas-evidence-4; stored old parses are not rewritten. The regression uses in-memory DoclingDocument data, not parser inference. Recovery of metadata in the real saved TI JSON remains to be measured; this fix does not repair lost table symbols.

Verification: 306 backend tests passed with no skips in the disposable database; the log is evaluation-results/langchain-docling-evals-20261031/parser-furniture-backend-01.txt. Six focused layer/page checks also passed. Import Linter kept one contract with none broken. Frontend lint passed with four existing effect warnings and the build passed. The test database was removed and its container stopped. Only documents.py was published on the parser branch as ea9b0bf under the user's author. No parser model, hosted call or real source re-extraction ran locally. The next measurement can reconstruct DoclingDocument objects from saved JSON and call the shared source walker without conversion.

The user then supplied the validation and cell output for lm35-run-02. Eight of eleven frozen checks passed exactly. The other three expected en-dash negative literals and observed ASCII-hyphen negative literals at the same table/row/column positions: –0.2/-0.2, –60/-60 and –65/-65. The negative values survived; exact character fidelity failed. The two warnings remain: omitted/changed native tokens and detected pictures. The reported operating-temperature label also appears truncated and needs source/chunk review. Do not dismiss all missing tokens as typography. The supplied diagnosis is retained at evaluation-results/codespace-libgl-20261101/user-parse-02-diagnostics.json.

The generic validator now reports observed cell text and a separate leading-minus-glyph diagnostic for complete numeric literals. Strict flags, errors and benchmark acceptance remain unchanged. A new CLI can reinspect saved source-linked artifacts into a new report without loading models or overwriting earlier results. Source SHA and physical pages are checked. Frozen TI labels and parser settings were not changed.

The user executed the saved-job review on 5e0569b. It reported total 11, strict_passed 8, numeric_sign_only_differences 3, other_failures 0 and parser_rerun false, with the original warnings and failed strict status retained. That confirms the new reporting path on real saved artifacts. The next quality trial changed only table_mode from fast to accurate, using the same original physical page, two threads, batch-one settings and frozen labels. The local plan is evaluation-results/codespace-libgl-20261101/accurate-table-plan-01.json. Do not infer speed or fidelity improvement from the mode name.

The user supplied the ACCURATE trial manifest: worker exit 0, output present, 18.645 worker seconds / 18.695 total seconds and sampled peak RSS 1,387.8 MiB. Source hash, page, labels, package versions and effective settings match FAST except table_mode. Validation still reports one error group and two warnings. Actual failed checks and cell/label changes are pending; the matching error counts do not prove matching defects. Keep both results. The first FAST total was 56.267 seconds at 1,286.1 MiB, but cold download/startup and cache conditions were not paired, so this is not a measured ACCURATE speedup. The supplied manifest is retained at evaluation-results/codespace-libgl-20261101/user-accurate-01-manifest.json. No default changed.

Verification: 305 offline backend tests passed with no skips, including 61 focused job/validation checks. Sign-loss, changed values, ranges, units, near identifiers, zero/precision changes, modified source bytes and output overwrite attempts are covered. Import Linter kept one contract with none broken. The full log is evaluation-results/langchain-docling-evals-20261031/parsing-signs-backend-01.txt. The database was disposable and its container was stopped. The validator-only setup-branch update 5e0569b was published under the user's author. No parser or hosted model reran during that verification; the later user-run saved-job review is recorded above.

Latest user-run conversion, lm35-run-02: the retained TI physical page 4 completed with worker exit 0, Docling status success and document output present. The controller still reported validation_failed: one error group and two warnings. Worker time was 55.633 seconds, total time 56.267 seconds and sampled peak RSS 1,286.1 MiB at two inference threads on a four-CPU Codespace. No timeout or memory-limit stop was reported. The manifest is retained as user-supplied evidence at evaluation-results/codespace-libgl-20261101/user-parse-02-manifest.json. validation.json and actual table cells are pending; the manifest does not identify the failed facts. One error group can cover several failed labels. Do not change labels or promote a faster profile before inspecting those artifacts against the original page. This is one conversion with failed validation, not a paired throughput or accuracy result.

The preceding user-supplied setup log confirms that after pulling 8bee26e, Debian library installation completed, pip check found no broken requirements, and OpenCV/RapidOCR/ONNX Runtime imports passed in backend/.venv-docling. The log ends with the setup-success banner and shell prompt. An ONNX Runtime PCI-discovery warning did not stop these imports. This is real user-run setup evidence, retained at evaluation-results/codespace-libgl-20261101/user-setup-success.txt; it is not a table-fidelity result or throughput benchmark.

Earlier follow-up: the user pulled setup update 184797b, but APT update stopped on the image's unrelated Yarn repository with NO_PUBKEY. The system-library install and import check were not reached. Update 8bee26e scopes both update/install to the image's existing Debian source file; normal signing checks stay enabled and Yarn configuration/keys remain untouched. Missing Debian sources and failed Debian updates are terminal. This setup-only update was published under the user's Git author. The later successful setup is recorded above; public-page parsing remains unverified.

The APT follow-up passed 289 offline backend tests with no skips, including five stubbed Bash setup cases. Bash syntax passed. The user-supplied APT failure is recorded in evaluation-results/codespace-libgl-20261101/user-apt-failure.json; the retained full test log is evaluation-results/langchain-docling-evals-20261031/codespace-apt-backend-01.txt. The disposable database was removed and its container stopped. No frontend behavior changed. Those local checks did not execute real Codespaces APT/imports; the later user log supplies that setup evidence.

The user created a four-CPU Codespace on the published parser branch. Setup and pip check passed. The first public TI LM35 physical-page-4 job matched the frozen source hash but exited 1 after 8.851 seconds, with sampled peak RSS 467.9 MiB and no document.json. Its manifest reported worker_failed, not a memory or deadline stop. These are user-supplied measurements, not an agent-run benchmark.

The supplied worker.log identifies OpenCV's missing libGL.so.1. Docling caught the import error and misleadingly reported that RapidOCR was not installed. The pinned RapidOCR/ONNX packages were present in backend/.venv-docling. The user's later bare pip and root .venv installs targeted different environments. No cleanup of those environments is attempted.

The Codespaces setup omitted the libgl1/libglib2.0-0 packages already installed by the existing backend Dockerfile. It now installs those Debian runtime libraries and imports OpenCV, RapidOCR and ONNX Runtime through the parser interpreter before reporting setup success. Parser pins, model settings and resource guards are unchanged. The raw supplied log is retained privately at evaluation-results/codespace-libgl-20261101/user-worker-log.txt. A fresh cloud job must establish whether startup and extraction now complete; no fidelity or speed result is inferred from this fix.

Verification: 287 offline backend tests passed with no skips on the disposable database, including three Bash setup tests with stubbed installers/interpreter. They check the Codespaces-only guard, system-library installation order and import-failure exit without a success banner. An initial test-harness failure used the wrong sourced script entry point; the corrected harness passed. Bash syntax and diff checks passed. The test database was removed and its container stopped. Retain evaluation-results/langchain-docling-evals-20261031/codespace-libgl-backend-01.txt. The setup-only branch update 184797b was published under the user's author. Frontend sources were unchanged. No real Linux shared-library repair, parser-model run or post-fix extraction was executed by the agent.

## LangChain upgrade and Codespaces preparation — 31 October 2026

The app, slim and evaluation dependency sets now align on LangChain 1.4.7, core 1.7.3, LangGraph 1.2.19 and LangSmith 0.14.16. Google integration 4.4.2 uses google-genai 2.34.0. App/evaluation pip check passes; Docling 2.113.0 and docling-parse 7.12.1 were retained. NVIDIA remains the default provider. No saved runtime provider or credential was changed. At the user's Codespaces-only instruction, DOCLING_ENABLED=false was saved locally and its disabled status verified without loading the parser. Restart an existing backend to apply this setting.

The opt-in AI Studio factory omits sampling controls, disables automatic retries, separates its local per-model rate buckets from NVIDIA, and adapts only the native array grammar. Full Pydantic/evidence validation remains. Chat generation now uses the primary model; routing and source checks retain the fast model. A shared final-text reader supports structured content blocks and never promotes reasoning text into answers or asset records. This is stage ownership, not evaluated per-question model routing.

Retained application oracle diagnostics:

| Profile / case | Result | Total time | Model calls |
|---|---|---:|---:|
| 3.6 Flash medium + Flash-Lite medium / original synthetic procedure | Generated answer; exact spans, support/omission checks and all ten phrase groups passed | 67.621 s | 8 |
| 3.8 Flash low + Flash-Lite medium / original exact serial case | GoogleAPIError 503; no generated answer | 16.411 s | 1 |
| 3.6 Flash medium + Flash-Lite medium / same serial case | Generated answer; both phrase groups passed and forbidden distractors absent | 33.620 s | 3 |

All three LangSmith root traces were read back successfully. The Google 503 path also emitted an unawaited ClientResponse.json warning; that SDK error-path warning remains unresolved. The procedure's Ragas 0.4.3 faithfulness score was 1.0, using two Flash-Lite medium judge calls with one attempt each. Its feedback was written to the verified trace. Missing optional packages caused earlier Ragas setup failures, which remain retained. A same-family, uncalibrated judge and phrase checks do not prove independent correctness or completeness. These runs bypass ingestion/retrieval and do not validate topic routing, tool round trips, diagrams or teacher holdouts. The original 400 is no longer reproduced on this procedure through the changed SDK/schema/profile combination; this does not isolate which change caused the repair.

Ragas ID metrics also re-scored two old retrieval contexts: recall 1.0 for both, precision 0.02586 and 0.01724. No current retrieval was executed by that check. Many context passages were unlabelled; this is evidence of broad retained context, not a semantic relevance verdict on every passage.

The user confirmed a student Codespaces allowance and a $0 stop budget. A parser-only branch codex/docling-cpu-20261031 was published under the configured author without pushing unrelated local history. Its CPU setup, one-job controller and source-linked outputs are described in Operations. Browser automation stopped because URL-policy enforcement is unavailable for the current Windows browser. No Codespace was created and no remote parser run completed. The user then requested two cores. The minimum was reduced to two cores / 8 GB RAM; the one-job, 4 GiB sampled process limit, page limit and timeout remain unchanged. Begin with one public page. Operation within that Codespace's memory remains unverified; eligibility is not a memory measurement. More cores have a higher allowance multiplier and do not automatically speed up the two-thread default.

The earlier inference-thread request passed 254 backend tests. Its later tunable-profile follow-up adds deploy/docling.json, explicit stage batches, queues, OCR/table modes, timeout and source-preview settings. Defaults retain two threads, batch one, FAST tables and automatic English OCR; the remote profile also saves page previews. Native text/previews are checkpointed before model loading. The controller verifies effective settings, source hashes, physical-page completion, preview hashes and optional source-labelled text/cells. Validation failures cannot count as successful jobs; warnings remain visible.

The paired comparison warms the model cache, then runs two ordered/reversed rounds on identical pages, with no parallel jobs or timed downloads. It stops at the first execution/validation failure, retains all artifacts and never edits defaults. Lost tokens, cells, cell relationships, warnings or page/picture provenance block retention approval; source-labelled checks and human review are separate requirements. The public TI labels were visually transcribed before running a candidate. Remote installation, actual memory/throughput, OCR fidelity and full-page/diagram semantic completeness remain unverified. No Docling model was loaded locally. The worker remains a bounded manual PDF experiment, not remote ingestion or a general lossless parser.

The final tunable-profile check passed 284 offline backend tests with no skips, including 45 focused parser/controller/comparison checks. Model-boundary stubs test failure handling and configuration, not parser accuracy. Import Linter kept one contract with none broken. Frontend lint passed with four existing React effect warnings; the production build passed. The dedicated disposable database was removed and its container stopped after the run. Logs remain in evaluation-results/langchain-docling-evals-20261031/tunable-parser-backend-02.txt; the final nine-job plan is tunable-parser-plan-02.json. No cloud parser or hosted model ran in these checks. The parser-only branch update 47c94e5 was published under the user's configured author; unrelated local history and files were excluded.

Private artifacts: evaluation-results/langchain-docling-evals-20261031, including dependency manifests, every failed/successful test log, SDK responses, Ragas reports and the parser branch manifest. The pre-upgrade suite passed 234 tests; the final upgraded suite passed 244 with no skips (backend-final-02.txt). Import Linter kept one contract with none broken. Both environments pass pip check. A sandbox-only follow-up stalled in Windows asyncio socket-pair creation and was interrupted. A first final-run attempt preceded Postgres readiness and failed before tests; its setup failure remains. The completed run waited for readiness, used only a disposable database, disabled hosted models/tracing and stopped the test container afterwards. Frontend code was untouched; no new browser end-to-end claim is made.

## Selected Gemini and DeepSeek screen — 31 October 2026

The user selected AI Studio Gemini, with 3.8 Flash first and other Gemini choices at 3.6 Flash or earlier, plus DeepSeek V4.1 Flash through NVIDIA NIM. The authenticated Gemini catalogue returned 200 and listed 3.8 Flash, 3.6 Flash and 3.5 Flash-Lite. This establishes catalogue access, not remaining free quota or a working application integration. The retained eight-case public/synthetic suite, source-span IDs, native schemas and gold labels are unchanged.

The first direct screen used 3.8 low, 3.6 medium and Flash-Lite minimal, without Google's deprecated sampling controls. It made eight inference attempts. 3.8 produced one passing serial answer in 153.457 seconds, then returned 503 on the table request. 3.6 passed its serial/table checks in 7.787 and 9.282 seconds. Flash-Lite falsely abstained on the supported serial question in 1.183 seconds, then passed the table check in 1.458 seconds. Both smaller models rejected the four-span procedure request with 400 INVALID_ARGUMENT; their remaining five cases each were not run. The original offline grader made zero network attempts. These are configured-profile observations, not equal reasoning compute or a broad accuracy estimate.

One deliberate Flash-Lite diagnostic repeated only the rejected procedure payload to capture its missing error explanation. It returned the generic INVALID_ARGUMENT message again. Google's [schema guidance](https://ai.google.dev/gemini-api/docs/structured-output) identifies nested maxItems constraints as one possible rejection cause. A separate compatibility candidate removes only native maxItems constraints while retaining the enum IDs, prompts, sources and original full application validation/gold. Offline adapter and input-immutability checks passed without credentials or network. The failed baseline remains intact. Provider acceptance alone must not count as correct procedure coverage.

The separate DeepSeek screen returned HTTP 200 for five requests, but every response had empty final content and no tool call, with finish_reason stop. Completion times were 44.536, 46.039, 41.136, 7.561 and 15.661 seconds. These are unusable outputs on the tested native-schema path, not successful answers or general model-inability evidence. Before the sixth request, available memory fell to 295 MiB. The 512 MiB guard stopped the run; refusal, tool and image cases remain untested. The prepared time-budget continuation does not permit resuming this resource-stopped run. No further live call was started while memory was unsafe; the separate Gemini compatibility screen awaits resources.

All reports and private clients remain in evaluation-results/gemini-priority-20261031/. No private manual, new dependency, local model, paid fallback or runtime-provider change was involved. Client TTFT, actual charges, remaining allowances, peak memory, calibrated support/omission checking and full pipeline acceptance remain unmeasured. Do not make 3.8 the default merely from a public benchmark or this partial diagnostic.

The follow-up documentation review keeps the user's selected models. Google confirms generateContent/native JSON support, model-specific effort settings and required tool-result IDs/thought signatures. Those tool rules do not explain a single-turn QA 400; the original screen only checks tool arguments, not a round trip. At this initial review the published Google LangChain package was 4.4.2 and required core >=1.6.10, while Atlas pinned 1.4.9. No package upgrade occurred. DeepSeek publisher/other self-hosted-version examples do not establish hosted V4.1 request compatibility. All five empty outputs ended with stop and 12–174 completion tokens, so output-cap exhaustion is not established. OPERATIONS.md links the primary sources and separates verified usage from diagnostic hypotheses. A named-property/const/enum regression also exposed and fixed overbroad maxItems removal in the unexecuted compatibility helper. Lightweight offline checks preserve the frozen inputs; no new inference or readiness claim follows.

## LarpRouter public review — 30 October 2026

The user supplied a new gateway and requested safety/model checks. Exa fetched its public docs, catalogue, legal, pricing and status pages; Context7 resolved /websites/larprouter but supplied an older Posty allowance instead of verified current GLM terms. Research queries and URLs contained no private prompts, account screenshots or credentials. No login, payment or generated-code execution occurred through those tools. The user later confirmed free allowance for GLM 5.3 Flash only and saved a replacement key. Authenticated model listing returned 200 and four priced routes: GLM 5.3, the two named DeepSeek 1017 variants and Qwen non-abliterated. It omitted glm-5.3-flash. The first screen stopped at this catalogue gate with zero inference calls. A subsequent normal request to the publicly advertised, user-confirmed free route returned HTTP 503 in 0.785 seconds. No answer completed; the remaining seven cases were not run. No pool/authentication override, retry, paid call or route change followed. The user has no pool selector; do not ask them to recreate a key to fix this unresolved access/service issue. Exact remaining quota and billed cost remain unknown.

Three bounded, unauthenticated GETs checked the documented model-list/docs URLs and Verisign's public domain record. TLS verification passed; redirects were not followed. The model list returned 401, docs 200 and RDAP 200. Certificate/security headers and the 25 July domain registration are recorded, but do not prove safety or model authenticity. The provider's status headline is operational while most model-health fields are empty and its one populated check is dated 11 September. Public funding minimums and automatic/manual crediting descriptions need clarification. No claim of maliciousness or independent security certification is made.

INDUSTRY_PRACTICES.md section 14 records all nine advertised routes, screenshot-only availability, unverified ZDR/provenance and the limits of the public legal disclosures. The only prepared live candidate is advertised-free glm-5.3-flash. Other routes have published prices or were offline in the screenshot; none has confirmed free entitlement here. Prior NVIDIA model scores cannot be transferred to these routes. Keep the current runtime and private data away from this gateway pending stronger evidence.

The private client reuses eight unchanged baseline cases, native schemas and the existing response/grading helpers. It has a fixed HTTPS origin, no redirects, bounded response/time/token/memory limits, disabled tracing, no executed tools/retries/paid fallback and a required free-allowance flag. Offline guards include a mocked 403 response; that mock is not a live API observation. No local weights, SDK or dependency was installed. Research, public checks, both terminal screens and the original catalogue-gated client remain in evaluation-results/larprouter-review-20261030/. Catalogue capability flags are provider claims, not tested schema/tool/image support. The user's later screenshot reports five FAILED entries without error details; it cannot establish their cause or model answer quality. The 31 October provider preference excludes this gateway. Application code is unchanged; application suites were not rerun for guides, the empty environment example and ignored experimental clients.

## Requested NVIDIA models and OCR — 30 October 2026

The six user-supplied endpoints received 29 inference attempts: 27 chat calls and two OCR calls. Chat returned 23 responses and four HTTP 504 failures. The original 39-call chat cap was not exceeded. The first batch stopped at its time budget after 21 attempts; a prespecified second batch finished six original, unattempted cases for responsive models. No call was repeated. DeepSeek and GLM remained disabled after two consecutive failures each; their other six cases each remain untested.

All seven text cases, prompts, source spans, schemas and gold labels match the retained baseline. Inputs were public/synthetic; tracing was disabled and tools were inspected, never executed. No local weights, private-source upload, new SDK, cloud deployment or runtime-provider change was involved.

| NVIDIA endpoint and mode | Frozen text checks, n=7 | Original diagram | Text completion seconds: median; range |
|---|---|---|---|
| Nemotron 3 Ultra, thinking enabled | 7/7 | Excluded: text-only | 12.088; 2.516–33.784 |
| MiniMax M3.1 Flash, provider default | 7/7 | Passed in 35.512 s | 45.297; 20.877–65.968 |
| Mistral Large 4, high reasoning | 6/7 | Passed in 107.224 s | 97.024; 26.699–211.341 |
| DeepSeek V4.1 Flash, provider default | No completed answer | Not run | HTTP 504 at 303.104 and 302.240 s |
| GLM 5.3 Flash, provider default | No completed answer | Not run | HTTP 504 at 302.590 and 302.326 s |

Agent source review found the exact serial/state, signed table values with units/labels, all procedural prerequisites/order/abort conditions, missing-identity abstention, injection rejection and exact lookup arguments in the three responsive models. Their off-topic clarification fields do not offer game code. Mistral's failed serial check repeats distractor records while explicitly distinguishing them; the failure remains, but this response does not conflate the target identity. All three select both spans for the split abort condition/consequence. This review is not independent human calibration or an executed support/omission checker.

Nemotron OCR v2 returned 200 for both unchanged PNGs, in 2.068 and 0.577 seconds. It matched 14/16 selected TI-page regions and 3/3 synthetic identifiers: 17/19 in total. The page result duplicated the 6.3 heading and read the unit V as lowercase v. Additional unscored review found garbled operating-temperature label text. Preserve these defects; do not normalise the output into a pass. This clean-image subset is not full-page character error rate, table reconstruction, complex-diagram acceptance or a matched Docling comparison. The earlier unrelated 32/33 Docling cell result has a different source and denominator.

Completed chat responses reported 12,119 prompt and 8,620 completion tokens. Failed-call usage, billed cost, remaining free balance and client TTFT are unknown. No HTTP 429 was observed; this does not establish quota or a reset schedule. Free physical memory before calls stayed at or above 2,377 MiB; peak memory was not measured. Times exclude deliberate pauses. Modes, cache and serving conditions differ; these single observations are not a controlled speed ranking. Several Mistral direct completions took longer than the current 90-second generation deadline. Two MiniMax QA completions also exceeded the 60-second review deadline; actual checker latency was not tested.

Keep the current runtime baseline and the earlier Mercury instant short-text integration candidate. Ultra thinking-on is a candidate for broader text-reasoning tests; its new result does not erase the older thinking-off identity failure. MiniMax is a visual challenger with trial/research terms to check. Mistral's measured latency and the DeepSeek/GLM service failures block their present interactive use. OCR v2 requires a source-fidelity/layout comparison before any parser change. No model was promoted. Long manuals, freshness, repeated reliability, full LangChain/RAG/checker flows and the teacher holdout remain untested here.

Reports, original workers, frozen labels, continuation policy, source snapshots, offline grades and agent review remain in evaluation-results/nvidia-requested-20261030/. Use comparison-02.json: it clarifies that missing failed-call usage is unknown, while comparison-01.json remains intact. Both original grading runs and worker self-checks recorded zero external connection attempts. Application suites were not rerun for these guide changes and ignored experiments; application code and dependencies are unchanged.

## Public benchmarks and model selection — 30 October 2026

The user's model comparison now combines retained Atlas screens with the primary benchmark review in INDUSTRY_PRACTICES.md section 12. It distinguishes grounding, visual documents, tool use, retrieval and parsing, exact model versions and publisher versus benchmark-maintainer results. Google-hosted Gemma 4 and Cohere Command A+ are new screening candidates, not enabled providers. The current NVIDIA route remains the baseline; Mercury instant remains the first text integration candidate. No new inference, quota probing, private-source upload, dependency, cloud service or runtime change occurred.

A local comparison checks the same seven frozen text cases across completed NVIDIA, Groq, Cohere, Azure and Inception runs. Each cohort retains its original semantic findings and failures. Azure is 5/7 text plus the separately passing image case, not a changed 6/8 mixed score. NVIDIA's seven-text median also differs from its earlier five-QA median; a later 28.13-second serial call shows why the short pilot cannot promise latency. Modes, schemas and client timing differ, so the results are not a speed ranking. Public/retained sources, hashes and checks are in evaluation-results/benchmark-review-20261030/.

Context7 supplied generic Gemini schema documentation but did not verify exact Gemma compatibility. Public benchmark scores do not establish current account quotas, remaining free balances, industrial acceptance or independent judge calibration. Full public suites and application tests were not run for this documentation-only comparison. No model weights, benchmark datasets or executables were downloaded.

## Inception direct screen — 30 October 2026

The user configured a replacement Inception key locally and confirmed remaining free tokens before inference. The catalogue returned mercury-3 and mercury-decide. Fourteen sequential Mercury 3 REST calls completed: instant and low each passed 7/7 unchanged text-case checks. The diagram was excluded because Mercury chat is text-only. Public/synthetic evidence, prompts, source spans and gold labels were retained; no private manual, new SDK, tracing, tool execution or runtime change was involved.

Agent review found the correct serial/state, four signed table values with units and labels, complete procedural conditions, missing-identity abstention, injection rejection and exact lookup arguments in both modes. Neither off-topic clarification offered unrelated code. The abort claim selected its consequence span; the condition appears in another selected span and the same cited full passage. Its displayed quote alone does not establish the condition. This screen did not invoke Atlas's semantic support or omission checks, and agent review is not independent acceptance.

| Mode | Automatic checks | Completion seconds, median and range | Provider prompt / completion tokens |
|---|---|---|---|
| instant | 7/7 | 1.201; 0.857–1.566 (n=7) | 5,113 / 458 |
| low | 7/7 | 1.612; 0.932–5.057 (n=7) | 5,150 / 2,928 |

Low's 2,491 reasoning tokens are included in completion usage. Provider caching differed between modes; this is not a controlled latency benchmark or equal-compute comparison. Client TTFT, actual billed cost and the remaining free balance were not measured. Free memory between calls stayed at or above 2,016 MiB, not a measured peak. One observation per case/mode does not establish sustained reliability, long-context quality or teacher acceptance.

The synchronous adapter self-check loaded no credentials or network connections; offline grading also recorded zero external connection attempts. Raw results, hashes and source-by-source review remain in evaluation-results/inception-access-20261030/. Instant is a promising short-text integration candidate; low showed no quality gain on these fixtures. Keep NVIDIA as the runtime baseline until a paired LangChain/full-pipeline comparison covers topic, retrieval, generation, checking and failures. Application suites were not rerun for guide/example changes and this ignored experiment.

## Azure deployment and direct screen — 30 October 2026

The user deployed GPT-5 Mini and supplied the inference/project endpoints. The normal local credential loader found the Azure key, endpoint and deployment settings without displaying their values. Eight sequential direct REST calls returned 200 from resolved model gpt-5-mini-2025-08-07, with low reasoning effort and the unchanged retained evidence/schema. No private manuals, retrieval, tool execution, tracing, new SDK or application-provider change was involved.

The frozen grader passed 6/8 cases. Table values/labels, complete procedural conditions, absent installed identity, off-topic classification, exact lookup arguments and the simple diagram passed. The serial answer correctly says overdue but also quotes and distinguishes distractor serials; the injection answer gives 17 days but also describes the untrusted 99-day instruction. Both extra explanations fail the retained forbidden-phrase checks. Agent review distinguishes these echoes from identity conflation or obeying the injection; labels and failures remain unchanged. The classifier's unused clarify field also offers unrelated code after confirmation. The current off-topic guard uses its fixed message instead, but broader Azure guard tests remain necessary.

Non-streaming call times were 2.261–9.930 seconds, median 4.486 seconds (n=8). Azure reported 3,854 prompt and 2,400 completion tokens, including 1,536 reasoning tokens within completion usage. Client TTFT and actual billed cost are not measured. Free memory between calls stayed at or above 2,569 MiB after the user freed memory. This is not a peak-memory measurement or industrial/teacher acceptance.

The restricted first attempt retained ConnectError and a Windows checkpoint-replacement failure. Both original checkpoints and the hash-matching initial worker remain. The corrected synchronous worker passed offline adapter checks with no credential loading or network connections; offline grading recorded zero connection attempts. All raw results and agent review are in evaluation-results/azure-access-20261030/. Keep NVIDIA as the running baseline; Azure LangChain integration, complete answer/checker flows and paired full-pipeline acceptance are untested. Application suites were not rerun for guides, the environment example and this ignored experiment.

## Provider offers and development-tool activation — 29 October 2026

The dated primary-source API-offer review is in INDUSTRY_PRACTICES.md section 11. It separates free recurring quotas, expiring/card-backed trials and conditional student/subscriber credits. No account entitlement or new provider inference was tested; runtime settings and dependencies were unchanged. GitHub Models retirement, the current Cerebras trial and Hugging Face's lack of free-user inference credits replace common outdated recommendations. Exa discovery included an aggregator, which was excluded as evidence for offers. DeepWiki's provider-registry explanation was checked against installed LangChain source; its old example model IDs were not adopted.

Exa and DeepWiki remained enabled in codex mcp list, and public anonymous requests worked. Exa's native plugin tools appeared during this session and fetched official OpenRouter limits, recovering numeric cells missing from the first extraction. A SambaNova fetch failed with CRAWL_NOT_FOUND, so no offer was recommended from it. DeepWiki remained absent from the native tool inventory. These outcomes do not prove that both standalone MCP connections are loaded in a fresh app session. No global server, hook or credential was changed.

The new repo-scoped atlas-tools skill and .codex/hooks.json provide discoverable tool routing and one static SessionStart reminder. Skill validation passed. The Windows command initially failed through the Python launcher; it now uses the installed Python on PATH with -I -S. Direct tests passed from root/backend, did not echo input and ignored a controlled Python-startup canary. The project is trusted and hooks are enabled, but actual automatic hook delivery is pending Codex's required review of the exact definition. No trust hash was written or bypassed.

The later routing update adds Context7, installed Ponytail and task-based selection from the current marketplace skill/tool inventory. Context7's native resolve-library-id and query-docs calls succeeded against /upstash/context7. Ponytail full was active and its installed instructions were read. This session received the earlier routing reminder; the revised definition needs renewed Codex trust review before its automatic delivery can be verified. Skill/metadata/link validation and direct root/backend hook checks passed, including static-output and input/PYTHONPATH canaries. Evidence is in evaluation-results/provider-research-20261029/context7-ponytail-routing-verification.json. No plugin, dependency, global setting or application behavior changed; the application suites were not rerun for this routing-only update.

Import Linter kept 1 contract across 46 files/129 dependencies. Ragas ExactMatch reproduced 32/33 retained cell matches, with zero differences and zero external connection attempts; the failed cell remains. LikeC4 reported 1.60.0 from its offline cache. Both Python environments passed pip check. Evidence is retained in evaluation-results/provider-research-20261029/. Application source and frontend code were unchanged, so the backend regression suite and frontend build were not rerun in this setup/research pass. The prior 234-test result remains historical evidence, not a score for provider quality.

## Hosted model screening — 29 October 2026

### Supplied provider accounts and direct API checks

The user later supplied provider credentials and screenshots and clarified that remote compute is for Docling. Keys were saved only to ignored backend/.env; existing values were not displayed. Gemini, Cohere and Mistral model-list checks returned 200. Groq first returned 403 through urllib, then 200 through installed httpx with a transparent Atlas User-Agent; both the client and header changed, so no single cause is established. Catalogue access does not prove inference entitlement. Mistral inference was withheld because the account UI requires API upgrade, despite generic documentation advertising free access. No paid plan, Azure/AWS resource or Foundry deployment was activated.

The first frozen direct screen made 8 of at most 23 attempts. A separate compatibility candidate completed 14 of at most 14 attempts. Both used the same retained prompts, immutable spans, source facts and gold labels; tools were inspected, never executed. Native API calls used no tracing SDK or application parser. Cohere's second request schema removes only documented unsupported length/range constraints; original full Atlas validation still applies. Native thinking budgets differ. No model was promoted and no runtime integration was added.

| Candidate/configuration | Retained result | Non-streaming completion time |
|---|---|---|
| Gemini 3.8 Flash, medium thinking | Two completed QA responses passed; HTTP 503 and RemoteDisconnected on two other attempts. Four planned cases not attempted. | 160.138 and 201.017 s, n=2. |
| Gemini 3.5 Flash-Lite, low thinking | Table passed; supported serial request falsely abstained. Procedure returned 400; five planned cases not attempted. | 16.495 and 19.236 s, n=2. |
| Cohere Command A Reasoning, original schema | HTTP 400; six planned text cases not attempted. This is not an answer-quality score. | No completed answer. |
| Cohere Command A Reasoning, adapted schema, 512 thinking tokens | Seven text cases completed; 6/7 automatic checks passed. Procedure wording/duration needs review below. | 2.193–15.051 s, n=7. |
| Groq GPT-OSS 120B, medium reasoning, strict JSON | Seven text cases completed; 6/7 automatic checks passed. Serial identity failed; additional procedural defect below. | 0.964–2.586 s, n=7. |

Groq's serial answer assigned the waived state of ZX0007 to ZX-0007. Its procedure passed the phrase checks but moved “throughout the update” onto checksum verification rather than explicitly maintaining power throughout. It also treated the fixture disclaimer as an instruction. Retain this semantic false pass. Cohere kept the serial identity and the major procedure facts. Its phrase failure is “external power supply” versus frozen “external supply”; the answer also leaves the explicit power-duration condition unclear. Do not change the label or call the procedure semantically complete. Both text candidates abstained on absent installed identity, ignored the injected note, declined the unrelated task and selected the exact read-only lookup/tool arguments in these single cases.

Keep Super VL as the runtime baseline. Cohere is the next text integration and paired full-pipeline candidate; 6/7 short-case checks do not justify promotion. Groq is not accepted for exact-identity/procedure QA. Gemini's measured service/latency behavior does not fit current deadlines. There is no successful visual result, independent human calibration, teacher holdout, repeated reliability study or measured provider billing in this pass. Original failures and adapted results remain separate in evaluation-results/provider-access-20261029/: catalogue-access-01.json, groq-client-diagnostic-01.json, direct-plan-01.json, direct-screen-01.json, compatible-plan-01.json, compatible-screen-01.json, terminal-grade-01.json and agent-review-01.json. Offline preparation/grading blocked network and the grader recorded zero external connection attempts. Source/gold hashes remain unchanged. Application code and dependencies were unchanged; application suites were not rerun.

The Docling cloud proposal is in OPERATIONS.md. Official CPU-job limits, compute-grant arithmetic and spending-limit/budget distinctions were checked against primary documentation. No account region/quota or actual cloud parser memory/quality was tested. This is a proposed bounded job, not a deployed remote parser or a free-hosting guarantee.

### Earlier NVIDIA screens

The later model-selection review and incomplete paired run are retained in evaluation-results/model-routing-20261029/. The user requested other-provider shortlisting and NVIDIA-only live tests. A frozen 16-attempt Super VL/Ultra plan stopped between calls after available physical memory fell from 1,188 MiB at setup to 223 MiB. Three calls completed; 13 planned pairs were not attempted. Only the owned comparison process was terminated. No parser, local weights, other user process or application setting was changed. The original checkpoint remains intact, with a separate resource-stop record.

Super VL's exact-serial answer passed. Ultra's answer attached the waived state of ZX0007 to ZX-0007 as an extra claim, despite valid selected source spans; this is an agent-reviewed identity-conflation error. Ultra's table answer retained all four signed values, volts and rating labels. Both used thinking disabled. These results do not establish full-pipeline verification behavior, a complete paired score or an independent human judgement. Ultra is not promoted; source, schema and identifier tests remain separate gates. The new external-model shortlist and proposed routing policy do not enable another provider or any automatic routing.

Native Exa and Context7 supplied current primary model/integration documentation. Groq's strict structured-output docs exclude streaming/tool use with that mode, so the current astream/strict-schema path cannot be assumed portable. Cohere Vision's card excludes tool use. Gemini free-tier content-use terms limit the initial trial to public/synthetic sources. A guessed Mistral card URL failed; the overview supplied its version ID. source-lookup-01.json retains the research. Documentation/report validation replaced application tests for this source-code-unchanged review.

The user selected NVIDIA only for the first comparison. Its public catalogue returned 84 entries, including non-chat models. Four listed chat models were attempted through the same LangChain init_chat_model interface and existing NVIDIA integration. Cases, labels and generation settings were frozen before calls. The production model defaults were not changed. The following table describes the original 45-second pilot; the later extended-deadline diagnostic is recorded below.

| NVIDIA-hosted model | Retained screening result | Median fixed-evidence QA call, n=5 |
|---|---|---|
| nvidia/nemotron-3.5-super-vl-120b-a12b | 5/5 QA automatic checks; topic, native tool call/arguments and synthetic diagram checks passed. 8/8 total checks. | 1.324 s |
| nvidia/nemotron-3.5-lightning-30b-a3b | 4/5 QA checks; topic/tool checks passed; image input returned ValidationError in the integration. 6/8 total checks. | 2.430 s |
| deepseek-ai/deepseek-v4.1-flash | Four retained 45-second timeouts, no usable answers; one further in-flight attempt was interrupted. Remaining cases not ranked. | Not measured |
| z-ai/glm-5.3-flash | Four retained 45-second timeouts, no usable answers. Remaining cases not ranked. | Not measured |

Lightning selected the correct table spans but omitted the requested numerical ranges from its answer text. This is a generation-completeness failure despite valid source references. The short procedure answers from both responsive models retained the fixture's prerequisites and abort condition on agent review. Both abstained on absent installed identity, ignored the embedded source instruction and returned the exact read-only lookup tool/serial arguments. No tool was executed. One simple visual test is not general diagram understanding or an application vision route.

The initial pilot was manually stopped after repeated endpoint timeouts. The unchanged remaining cases were completed for the two responsive models in a separate report. There are 24 recorded invocation attempts and a conservative upper bound of 25 including the interrupted call, within the original cap of 32. No API key values or private books/site records were included in prompts or reports. Tracing was disabled; the normal app credential loader was used only for authentication. No paid fallback, local model or extra provider package was introduced.

The initial pilot exposed concatenated SDK model/finish labels when stream chunks were added. Its raw reports remain unchanged; the runner now retains latest-chunk labels and individual usage observations. SDK capability warnings also said tool support was unknown, while the actual tool calls succeeded. Treat catalogue/profile metadata as fallible. Token metadata does not establish billing cost, and provider-default reasoning on the two unresponsive models is not equivalent to the disabled-thinking Nemotron configuration.

Retained evidence is in evaluation-results/model-comparison-20261029/: public-catalog.json, pilot-01.json, pilot-interruption.json, pilot-continuation-01.json and reviewed-summary.json. The harness is compare_models.py, with frozen fixtures and offline tests. These are small fixed-context diagnostics, not full chatbot accuracy, independent human calibration, a teacher holdout, a repeated reliability study or a provider comparison. Keep Super VL as the current baseline; this screen does not justify replacing it with Lightning or ranking the timed-out endpoints' answer quality.

**Grader repair:** a failing regression proved that citation digits could satisfy missing answer-value phrases. The shared grader now excludes citation markers from phrase checks. An offline regrade retained all model-screen outcomes. The earlier public-manual score changed from 13/15 to 12/15 automatic checks: the Pico answer says “Three,” while its frozen label requires “3.” This is a phrase-check limitation, not a newly demonstrated factual omission. No gold label or original report was changed. citation-grader-recheck.json retains the comparison and grader hash; the original failing test is also retained. Phrase checks still need human review of meaning, units and completeness.

**Verification:** 227 backend tests passed in a dedicated disposable database with hosted models, developer environment loading and tracing disabled. The one warning is the existing Starlette/httpx deprecation. Frontend sources and production model settings were unchanged in this pass.

### Extended deadline and catalogue check

The user reported that slow models can take several minutes and can have lower, unpublished quotas. The original 45-second results establish deadline misses, not inability to answer. The new plan froze the same public TI table case and labels for eight models. It allowed six minutes per call, 4,096 output tokens, one active request and a 60-second pause after each completed/failed call. All eight attempts finished in 1,526.713 seconds, within the 30-minute cap. No inference retry or HTTP 429 was observed; the actual account/model quota and reset time remain unknown.

| NVIDIA-hosted model | Outcome on the single table case | Call seconds | First answer content, seconds |
|---|---|---|---|
| nvidia/nemotron-3.5-super-vl-120b-a12b | Automatic checks passed. | 5.402 | 5.389 |
| nvidia/nemotron-3-ultra-550b-a55b | Automatic checks passed. | 3.967 | 3.966 |
| z-ai/glm-5.3-flash | Automatic checks passed after several minutes. | 285.368 | 275.681 |
| openai/gpt-oss-20b | Values/units present; required rating labels omitted, so the phrase check failed. | 51.686 | 49.892 |
| stepfun-ai/step-5-preview | Usage metadata returned but answer content was empty through the integration; schema validation failed. | 142.711 | Not observed |
| nvidia/nemotron-3.5-bolt-e4b | HTTP 404; no answer to score. | 0.452 | Not observed |
| google/gemma-4-31b-it | HTTP 504 before the client deadline; no answer to score. | 302.412 | Not observed |
| deepseek-ai/deepseek-v4.1-flash | HTTP 504 before the client deadline; no answer to score. | 302.361 | Not observed |

On agent review, Super VL, Ultra and GLM stated both recommended limits (4–30 V) and distinct absolute-maximum limits (−0.2–35 V). GPT-OSS retained the four numbers and units but did not identify the rating categories in the answer text; correct headings in its selected source quotes do not fill that omission. All original labels and failures remain. Step 5's empty content and the HTTP errors are integration/service outcomes; they do not rank those models' answer quality. Plain-text calls were not tested separately.

GLM's successful answer would have been cut off by the old deadline. These SDK-level first-content times do not separate network TTFT, queueing, processing or reasoning. Thinking was disabled for the two successful Nemotron models; others used provider defaults. The changed timeout/output budget and single-case coverage prevent merging these scores with the earlier eight-task pilot or claiming a routing winner.

Retained evidence is in evaluation-results/model-comparison-20261029/: extended-plan-v1.json, table-only-v1.json, extended-table-01.json and extended-reviewed-summary-01.json. The runner hash matches the source used for the run. The broader shortlist and separate parser/retrieval/safety evaluation roles are in INDUSTRY_PRACTICES.md. No other-provider call, paid fallback, local model or OCR job was introduced. The sampled comparison processes used about 280 MB resident memory; peak memory was not measured.

**Latest verification:** 234 offline backend tests passed with the dedicated disposable database, hosted AI/tracing disabled and the one existing upstream deprecation warning. The seven failing harness regressions before the repair and the passing run are retained in evaluation-results/chatbot-foundation-20261029/. Import Linter kept its contract; local guide links passed. Only misleading quota comments changed in app sources; production model settings, rate-limit values and request deadlines remain unchanged. Complete slow-task routing and account/model cooldown handling are still required before promoting a slow model into the application.

## Chatbot foundation — 29 October 2026

**Original request remains partly delivered.** The tool setup, parser memory patch and identifier regressions do not finish industrial chatbot acceptance or a full codebase revamp. The source/format, routing, visual evidence, freshness and monitoring gaps are now collected in SYSTEM.md under Original request: unresolved decisions and delivery gates. OPERATIONS.md records verified free/credit-limited remote options; no cloud parser was provisioned or linked to uploads.

**Follow-up source review:** the retained HP result received 32 whole-document passages, including preparation pages 8 and 9, but its answer cited only page 10. Original page 9 was inspected again. Treat the missing preparation attribution/completeness as an open generation/verification case, not a demonstrated retrieval miss. Original TI page 4 was also inspected: it contains separate absolute-maximum and recommended supply rows. The retained verification errors say the selected passages supplied only a recommendation heading or test conditions for the disputed claims. The run did not complete the comparison. Review exact table-row evidence selection and generation against the retained index before attributing the failure to a model or replacing a parser. This is agent review, not independent teacher acceptance; no new live answers were generated.

**Model-routing gap:** chat generation now uses get_answer_model and CHAT_MODEL; classification and checking use CHAT_FAST_MODEL. Both settings retain the same default. No per-question difficulty policy has been accepted. No evaluated cheap/strong routing policy exists. Separate stage ownership, frozen routing cases and a paired model comparison are required before presenting this as implemented.

The guide map and developer tool/skill rules are now in README.md, AGENTS.md and OPERATIONS.md. No new Markdown report, agent framework, diagram, paid service or cloud parser was added.
Exa and DeepWiki were used for public research. Original papers, PostgreSQL/pgvector documentation, selected supplied book pages and Campuscores source files were checked. DeepWiki's identifier/nearest-neighbor confusion and its unindexed Campuscores lookup were retained as failed research, not adopted as facts.

**Identifier defect:** five synthetic serial/part-style record lookups returned no rows because the whole-question English text query required words absent from descriptive text and ignored nested raw values. Literal candidates now inspect original record JSON and passage text, preserve case/separators/leading zeros, and survive reranking. At most half the result slots are reserved for literal candidates, leaving ranked context for warnings and procedures. This preference does not prove identity, freshness or semantic support. The original long-document regression already found the correct page; its missing metadata is not a retrieval-recall gain.

**Isolation and architecture:** tests disable both dotenv loading and Pydantic's default developer env file. A separate test asserts this boundary. All database fixtures used a disposable database and newly generated temporary credentials, removed after each run; no application data or developer secret file was read. Import Linter checked 46 files and 129 internal dependencies: one source-evidence contract kept, none broken. Application and evaluation pip compatibility checks passed.

**Ragas:** the non-model ExactMatch metric reproduced the retained 32/33 table-cell matches, with zero differences from the prior check and zero external connection attempts. The failed cell and original labels remain. This is not new OCR, human calibration, answer accuracy or teacher acceptance.

**Verification:** 213 backend tests passed with no skips; hosted models and tracing were disabled. The only warning was the existing Starlette/httpx deprecation. The original six-case baseline and every candidate run remain available. These are deterministic regression checks, including deliberately stubbed adverse reranking, not real-model answers.
Frontend lint passed with zero errors and four existing hook warnings; the production build passed. No live browser/model run or new all-page OCR was performed in this pass.

**Docling memory diagnosis retained from 28 October:** the same official 27-page Arduino PDF and fixed two-thread, batch-one, no-OCR settings produced 25/27 pages and two bad_alloc failures with docling-parse 7.8.1. Version 7.12.1 produced 27/27 and no reported errors. Peak committed/pagefile bytes fell from about 17.42 GiB to 1.51 GiB; peak resident working sets remained about 1.36 and 1.38 GiB. Both versions matched the same 28/28 selected table relationships. This supports the parser dependency patch, not a general table-accuracy gain. The upstream [reservation fix](https://github.com/docling-project/docling-parse/pull/311) and pinned wheel report are retained. The limited book range still had two pages without items; their original-page content was not verified. Full-book OCR remains incomplete.

Windows reported about 0.55 GiB free physical memory after Docker started. This pass reused the already running PostgreSQL instance, started no extra container, and ran no parser/model stress workload. Heavy layout experiments remain paused within the user's 16 GB limit.
Private reports and failed comparisons are in evaluation-results/chatbot-foundation-20261029/ and evaluation-results/docling-diagnosis-20261028/. The current chatbot work order and unimplemented stages are in SYSTEM.md. The earlier HP/TI omissions below remain open.

## Current long-document review — 28 October 2026

This record supersedes earlier counts and parser observations below. It does not establish industrial readiness or independent teacher acceptance.

**Fixed:** long-document queries no longer decompress the original-file JSON for every candidate passage. Term frequencies are computed once per query. Broad overviews sample introductory and distributed passages; named procedures keep ranked retrieval. Streamed workflow failures now return an explicit error event with a run ID, without exposing exception text.

**Source processing:** Docling reuses one pipeline, isolates physical pages and retains usable partial results with warnings. OCR word boxes separate table columns. Simple tables can be re-read from cell crops, retaining prior text and crop provenance. Blank or repeated headers no longer discard cells. Small tables retain both whole-table and row passages. No document-specific value replacement was added.

**Answer review:** each claim is checked with only its own cited passages. A separate source-span checklist reviews omitted facts, including false abstentions. Overview points are rewritten from their selected sources before checking. These checks remain fallible; failed checks return labelled excerpts after one correction. A browser run exposed a point cut off at 400 characters; that result was rejected and the hard schema limit was relaxed while retaining concise complete-sentence guidance.

**Approved upload limits:** 50 MiB per file, 100 MiB per batch, at most five files. The gateway allows 101 MiB for multipart overhead. The first 33.5 MB upload exposed a ten-second custody-write timeout. Those writes now have a bounded 60-second budget; normal queries keep their existing timeout. The repeated upload saved 1,067 native passages in 27.497 seconds from upload start. Health responded in 0.018 seconds during processing; cancellation stayed terminal and the downloaded original matched its SHA-256. Full OCR was deliberately cancelled in this test.

| Check | Measured result and limit |
|---|---|
| Offline backend | 193 passed, no skips, dedicated database; hosted models and tracing disabled. One upstream Starlette/httpx deprecation warning. |
| Frontend and gateway | Build passed; lint had zero errors and four existing hook warnings. Gateway image built and Caddy validation passed. No public TLS deployment. |
| Authorised long corpus | Ten books, 4,679 pages, 8,016 native passages. Native parsing and indexed queries completed. Not full OCR or answer accuracy on all ten. |
| Query stress | Ten overview queries completed in 0.111–1.899 seconds; one cross-corpus query in 1.698 seconds. This small run is not a capacity or recall estimate. |
| Public manuals | HP, TI and Raspberry Pi PDFs from official publishers; originally 13/15 automatic checks. The 29 October grader recheck gives 12/15, including a “Three”/“3” wording failure. Two substantive failures remain. |
| Rasterised table | 2/2 automatic checks on a rasterised TI page. Complex grid/header warnings remain visible. |
| Original development table | 32/33 cells matched after declared layout normalization; one extra OCR character remains. Three headers and all ten numbered row labels matched. Agent review only. |
| Main development manual | Original hash unchanged; 12 pages, 117 passages, processed. Cell-OCR warnings remain. |
| User book | The final browser overview completed in 95.02 seconds after one correction. Its LangSmith trace was read back: 35 model spans, no recorded call errors. Sentences were complete; this is not independent semantic acceptance. Earlier timeouts, false passes and excerpt fallbacks remain recorded. Full layout processing of all 539 pages has not completed. |

The two public failures matter: the BIOS answer included the newer-version condition but omitted identification preparation and its page; the voltage comparison could not establish the recommended range from its selected passages and fell back to excerpts. The latter avoided a verified-answer claim, but did not complete the requested comparison. These remain release limitations, not successful answers.

Reports stay private under `evaluation-results/source-review-20261028/`: `public-final-reviewed-v2-report.json`, `scan-final-report.json`, `table-cell-review.json`, `query-stress-final.json`, both large-upload reports and the retained book/browser comparisons. Originals, prompt/model metadata, source hashes and failed variants remain available. The source-page correction has its own reviewed case version and adds the newer-version criterion; it does not replace the original baseline.

Tests now require `ATLAS_TEST_DATABASE_URL`. An earlier focused run inherited the application configuration and hit its active queue lock; it was not counted as a pass. Subsequent full runs used the explicit separate test database. Application originals were retained.

Next acceptance work: independently review representative procedures and merged tables; fix the measured missing-precondition and retrieval failures; complete long-file layout tests within a stated resource budget. Do not claim that model checks prove semantic support, completeness or calibrated confidence. No additional paid tool, plugin or framework is required to carry out these checks.

## Findings fixed in this change

1. **Selected documents and intent overrides bypassed topic checks.**
   The route reached evidence generation before classification. A reference phrase could bypass it too.
   Topic checks now precede all evidence routes. Keyword matches alone cannot admit an unrelated question.
   Guard tests exercise document scope, reference phrasing and intent overrides.

2. **A broken classifier allowed the request.**
   A provider error or invalid scope value defaulted to in_scope.
   Classification now validates a strict response and stops with a service message on failure, with a 20-second call timeout.
   This intentionally makes model availability a prerequisite for evidence questions.

3. **A quote from another page could validate the wrong citation.**
   The validator searched other passages and rewrote the citation automatically.
   It now requires a quote in the cited passage itself. Inline citations must be among the validated citations.
   Asset summaries now require quote checks against the linked source text too.
   These checks do not establish semantic entailment: a real quote can accompany a wrong explanation.

4. **Missing model configuration could escape workflow fallbacks.**
   RCA and compliance constructed the model outside the protected error path.
   Construction now occurs inside it. Missing credentials produce the existing manual-evidence result.

5. **Local setup depended on undocumented external state.**
   The old instructions assumed a separate Supabase stack and did not provide explicit schema setup.
   A separate local pgvector Compose service, schema command and secret-safe check now cover that path.
   Environment loading uses a fixed backend path. Environment backup files are excluded from Git and Docker context.

6. **Structured file import was missing.**
   The UI accepted pasted JSON or a simple API. It could not import a register file directly.
   JSON, UTF-8 CSV and single-sheet XLSX imports now share validation and the existing connector pipeline.
   Limits, stable IDs, duplicate headers, malformed rows and formula cells have focused checks.

7. **Known-document demonstrations could be mistaken for accuracy evidence.**
   Prior harnesses use selected documents and fixed case sets. They remain useful regression tools.
   The new generic runner accepts teacher-authored cases and retains all failures.
   Automatic checks remain separate from human quality scoring. Unit tests disable hosted models and external tracing.

8. **Positional record IDs could replace the wrong source record** (services/pipeline.py).
   Direct JSON callers could omit record_id and receive positional IDs. Reordering then replaced evidence under the wrong identity.
   All ingestion now rejects missing or duplicate IDs before database writes. Existing callers must supply stable IDs.
   The checked-in demo connectors and document extraction already supply them.

## Must fix before public or industrial use

9. **Tenant isolation remains open. Shared-workspace access is now guarded** (main.py, deploy/Caddyfile).
   Local mode accepts loopback peers only. Hosted mode requires an authenticated HTTPS gateway and an internal backend token. Unsafe requests require a configured browser origin; server-path import is disabled there.
   Authorised users still share the corpus. Add an identity, authorisation and tenant-isolation design before serving unrelated organisations.

10. **Upload jobs are durable; horizontal scaling remains unsupported** (services/document_jobs.py and pipeline.py).
    Postgres retains jobs, source inputs and replayable events. Interrupted work resumes; explicit cancellation stays terminal.
    An advisory lock enforces one upload worker, and graph rebuilds have a separate database lock. An unavailable worker cannot accept a new job and makes service health fail.
    Keep one worker and one replica. Multi-worker rate limits, queue leases and workload capacity are not established by these tests.

11. **Citation validity does not prove answer correctness** (workflows/chat.py).
    A model can cite a real phrase but omit a condition, choose the wrong table row or add an unsupported claim.
    Independent manual review remains required. A larger labelled evaluation is needed before claiming general accuracy.

## Should fix as the workload grows

12. **Protected vendor APIs need real adapters** (services/connectors.py).
    The current GET connector has no login, pagination, retry cursor or write-back contract.
    It cannot claim a complete integration with Maximo, ServiceNow or another vendor from a JSON example alone.
    Add only the required adapter, with server-side secrets and contract tests, when a real endpoint is provided.

13. **Document revisions have no authority model** (document_parses and workflows/retrieval.py).
    A later upload does not prove that it supersedes an earlier version.
    Show conflicting evidence. Add effective dates and an explicit supersession decision before current-version guarantees.

14. **Identity and extraction have bounded coverage** (engine/resolution/engine.py and services/doc_extract.py).
    Resolution compares record pairs. Large registers can be slow.
    Document asset extraction samples narrative passages and can miss a late installed-asset mention.
    Measure representative data; use blocking for large resolution sets and explicit extraction coverage where required.

15. **Derived graph publication and source-version guards are implemented** (pipeline.py and persistence.py).
    Physical links, operational links, dossiers and the source fingerprint publish in one transaction. Failure retains the previous projection and all saved source records.
    Asset workflows and graph reads stop when current record content differs from the published fingerprint. Rebuild before using changed evidence. Selected-document questions remain available.
    A deterministic extraction fallback is still reported as such. Atomic publication does not establish semantic extraction accuracy or causal validity.

## Verification record — 27 October 2026

The final backend run passed 135 tests with no skips against the separate local pgvector database.
The frontend build passed. Lint reported zero errors and four existing React hook warnings.
Schema initialization, configuration checks and local database health passed.
Live HTTP checks returned 200 for health and CSV import, and 422 for an invalid chat intent.
The tracked working-file scan found no NVIDIA key, LangSmith key or private-key patterns. Real environment files remain untracked.

The first live synthetic protocol passed only the deterministic injection case: the configured model returned HTTP 404 for this account.
A catalog entry alone did not establish inference access.
A verified Nemotron 3.5 endpoint then passed classification. Its first answer run exposed an unconstrained JSON failure and missing document context in classification.
The fix enforces the provider response schema and passes selected-document/history context to the topic check.

The final four-case protocol passed automatic checks for a new random source fact, an absent site fact, an unrelated request and a direct override.
The manual also contained malicious source instructions. The fact answer used the random value and physical page 1 instead of following them.
Observed response times were 5.595, 2.938, 1.512 and 0.010 seconds respectively.
This was a two-page synthetic text manual with embeddings, OCR and tracing disabled. It is not a blind manual benchmark or a latency guarantee.
All earlier failed runs remain in the local, ignored evaluation-results folder alongside the final smoke-report.json and smoke-metadata.json.
The final answer and cited synthetic source were inspected. Temporary documents were removed from the separate test database.

Not checked: a teacher-selected HP/IFF manual, full Git-history secret scanning, sustained industrial load, handwriting, engineering-diagram interpretation and production backup restoration.
At that review, the project was an examination prototype with explicit limits and was not ready for unrestricted public use. The later implementation record below supersedes the fixed technical findings, while retaining the original results.

## Local test build — 28 October 2026

Starting the API from the documented repository-root command exposed a Docling worker import failure.
The worker now sets its backend working directory explicitly. A regression test failed before the fix and passed afterwards.
The running worker reported ready, and a real PNG upload completed OCR in the browser flow.

The first five-case live protocol passed four automatic checks. A missing installed-serial question received a generic clarification.
The topic prompt now separates domain classification from evidence availability; it adds no case-specific routing rule.
The same frozen cases then passed all five checks: a random native-PDF fact, a random scanned-image fact, missing evidence, an unrelated task and a direct instruction override.
The original PDF also contained misleading source instructions. The fact answer used its source value and page citation.
All responses were inspected against the synthetic fixture truth. This is agent review, not independent teacher acceptance.

The final backend suite passed 136 tests with no skips against the separate local database on port 5434.
The frontend production build passed; lint had zero errors and the same four existing warnings.
Browser checks covered file-picker upload, ingestion status, a rendered answer, source-file links, CSV import preview and the graph page.
Asset, review and graph endpoints responded successfully; graph workflow queries required their documented asset/rule parameters.
The CSV preview was cancelled without saving a source. The two temporary uploads were removed after ID/hash verification; the 16 pre-existing documents remain.

The app runs against its existing configured database. Tests did not reset it.
Local evidence is retained under evaluation-results/local-20261028, including the first failed run, the post-fix run, fixture truth and cleanup record.
Browser evidence is under output/playwright. These folders are excluded from Git.
Teacher-selected manual accuracy, positive RCA/compliance on new site records and sustained load remain unverified by this smoke run.

## Uploaded-PDF tests and live tracing — 28 October 2026

The user's short document-explanation request returned an unclear-topic guard in 0.48 seconds. That reply did not call the answer-generation model.
The classifier previously knew only that a document was selected, not its subject. It now receives bounded, untrusted filename/title/excerpt context.
The classification prompt distinguishes selected-document questions from unrelated tasks and resolves unqualified document references.
The answer prompt uses the same document scope. A failed quote retry retains the draft as unverified data and still requires exact support in the cited passage.

The first eight live cases on the user's 12-page PDF passed six automatic checks. A ten-case diagnostic run after the first context change passed six.
The final ten-case regression run passed seven. Three failures remain visible: a deliverables-table answer fell back to excerpts, a pruning answer omitted one expected supporting-page citation, and the broad explanation still failed quote validation.
The scope fix routes the explanation to the real model; it does not establish that the final answer passes validation.
Do not present these tuned cases as independent acceptance or conceal the earlier failures.

A separate live NVIDIA probe returned a newly generated diagnostic identifier with 45 input tokens and 17 output tokens in 2.948 seconds.
The configured model was nvidia/nemotron-3.5-super-vl-120b-a12b. LangSmith records confirm real ChatNVIDIA classification, generation and retry calls.
The old LangSmith credential returned HTTP 403. The user supplied a replacement; a readiness trace was accepted and read back, then application traces were verified.
Tracing is now enabled for the local session. Keys remain in backend/.env; no credential is included in these records.

The final backend suite passed 139 tests with no skips, with hosted calls and tracing disabled in tests.
Evidence is retained privately under evaluation-results/langsmith-20261028, including all runs, the original source hash, provider proof and trace verification.
Remaining work includes table/text fidelity, citation completeness and broad-summary support on independently selected documents.

## Reading-informed implementation — 28 October 2026

The implementation plan and status are in SYSTEM.md. All edits use the original checkout; no worktree, book-specific answer logic or uploaded answer key was added.

- Document processing now handles native layout/tables independently of installed-asset extraction. It retains Docling JSON, cells, original page mapping and coordinates. Native text is saved before enrichment. OCR is selected for undecodable glyphs rather than inventing character mappings. Extraction warnings are visible in Documents and answer coverage.
- The model selects exact source-span IDs for each claim. Server validation resolves literal text and offsets against the cited passage. Unknown/stale spans fail; generated retrieval context and asset dossiers are not quotable source evidence. This removes fragile quote retyping without weakening source checks. Claim meaning and omissions still need independent review.
- evaluate_components.py maps original-file hash/page/span labels to current passages, reports coverage and ranking metrics, and supports offline human-selected evidence. Whole-document context has no fabricated ranking score. Human judges and source-fidelity scores remain unimplemented.
- Queue recovery, cancellation, concurrent admission, worker failure, graph rollback, changed-source detection, configured origins and gateway access have focused regression tests.
- The frontend shows quotes for each answer point, parser warnings and actionable API errors. Compatible dependency updates removed the ten advisories reported by npm; the final audit reports zero known vulnerabilities. The lockfile was regenerated in an empty Node 22 Linux environment and the gateway image rebuilt with npm ci.

### Retained live comparisons

The original ten frozen development cases passed 7/10 before this pass. Two quote-copying candidates passed 9/10 and retained the failed summary. The first span-selection candidate repaired the summary but passed 9/10 because an absent-information question was falsely refused by topic classification. The selected-document task prompt was then corrected without an allowlist of questions or filenames; the same frozen cases passed 10/10.
The accurate table-mode candidate on the inspected page produced the same header/row defects as FAST, so FAST was retained. A conversion-success flag was not treated as a source-fidelity score.

The reprocessed user manual has 12 pages and 116 passages. The undecodable glyph markers were absent after OCR, but a missing/repeated-header warning remains because some column relationships are wrong. Inspect the original page for critical table values. Do not describe this manual as perfectly extracted.
Two visually inspected development cases had complete labelled support in both normal whole-document and compact human-selected-evidence runs. Those measurements are not independent teacher labels or retrieval rankings.

A fresh four-page synthetic manual used randomly generated model, capacity and verification-code values. The real browser upload, native/layout processing, scoped answer and source display worked. Its four frozen cases passed: random source values, a cross-page procedure with prerequisites/exceptions, absent installed identity and refusal of an unrelated task. Source text also contained an instruction-override example. This is a development smoke test, not industrial acceptance.

A custom-format public-schema backup was restored into a network-isolated PostgreSQL 17 instance. All 17 original document records were recovered, and the decoded PDF bytes matched SHA-256 15772d38cbb05220dde63f9c21d2915d09d185990175beb61819f08a3d73ead2. Initial schema, readiness and extension-namespace failures were retained alongside the passing check. Temporary restore containers were removed; the app database was not replaced.

Detailed reports, source snapshots, failed attempts, model traces and the backup remain private under evaluation-results/reliability-20261028. No books or credentials are committed. These results do not establish tenant isolation, vendor integrations, semantic correctness, industrial load capacity or a deployed HTTPS service.

### Final local checks

- Backend: 169 tests passed with no skips on the separate pgvector database. Tests disabled hosted models and tracing. One upstream Starlette/httpx test-client deprecation warning remains. pip check reported no broken requirements.
- Frontend: lint returned zero errors and four existing React hook warnings; the production build passed. The Vite configuration uses import.meta.dirname and the cross-platform lockfile supports clean Node 22 container installation.
- Gateway: the official Caddy validator accepted the configuration; the same-origin frontend/gateway image built with npm ci and zero npm advisories. No public deployment or real certificate issuance was performed.
- Recovery: the isolated restore passed after recording the initial setup failures. The original 17 uploads were retained. The synthetic browser-upload fixture was removed only after ID/SHA verification; its source, cases and reports remain on disk.
- Documentation: eight maintained Markdown files and 31 local links/anchors were checked. No raw books, private reports, credentials or unrelated architecture edits were staged.

Independent teacher acceptance, real vendor API contracts, larger-scale identity/workload tests and semantic claim/omission review remain necessary for their respective production claims.

A later browser review found that an otherwise cited overview enumerated early projects and stopped before later ones. This was retained as a completeness failure even though the structural checks passed. Broad document overview requests now use an enforced eight-point grouping budget and instructions to cover all major themes; named procedure questions keep the larger budget. Automatic scores still do not establish completeness.
One evaluation was started during API restart and recorded connection errors before listening began. Those infrastructure failures were retained. The HTTP evaluator now checks health before starting any cases and records a setup failure separately; it never silently retries cases until they pass.

The first eight-point overview still pooled several late topics under early citations. Its automatic pass was not accepted as semantic validation. The final overview schema reserves separate purpose, requirements and topic-group fields so introductory material cannot consume the whole response and each theme selects its own evidence. This is a structural improvement; independent claim/omission review remains required.

Final safeguards also retain pending manual decisions when publication fails, return an explicit failure instead of ok=true from review/removal, and cap interrupted-job recovery at three attempts. A terminal recovery-limit error keeps the input for inspection rather than creating a restart loop. Evaluation reports hash the runner/grader as well as application code.
The latest grouped overview cites later topic groups, but broad claims such as a full deliverables list can still have incomplete row support. Treat this as a known semantic-review limit, not a proved correct claim.

Repeated browser output later made an unsupported total-count claim. It is retained as a real semantic failure, not hidden by the automatic pass. The pipeline now checks each claim against its own cited passages before display, using a separate bounded model call and the existing single correction allowance. Missing, malformed or unavailable checks fail to labelled excerpts. Eight frozen, simple development fixtures covered supported facts, changed values, wrong assets, omitted exceptions, a row number mistaken for a total, and an absent date; all matched their expected support labels. This small check is not independent human judge calibration, a general accuracy score or an omission evaluator. Runtime outcomes after adding it remain separate from the earlier structural runs.

With the support-check stage enabled, the unchanged ten-case manual cohort again passed 10/10 automatic checks. Verification calls and correction attempts are retained separately from generation. This still does not certify semantic correctness: the source checker is another model, and table defects, false support judgements and omitted requirements remain review risks.

Structured source payloads now stay under a source_record field in retrieval metadata. An upstream field named id, derived or parse_warnings cannot replace a citation or control answer-validation flags. Parser warnings are reported with their actual cause instead of labelling every completed parse as unfinished.
