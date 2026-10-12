# Atlas: defensible scope and classroom acceptance

Atlas is a single-user prototype for reconciling operational asset records and answering questions with source evidence. It also supports document-only PDF questions: a general PDF need not contain assets and need not be forced into the asset graph. It is not an industrial digital twin, a safety decision system, or a replacement for Palantir, Cognite, IBM or SAP.

## Teacher demonstration

1. Start PostgreSQL, the backend on port 8001 and the frontend on port 5173 using the repository's setup instructions.
2. Open Workflows Ã¢â€ â€™ Documents and upload the PDF. Leave asset extraction unchecked for the fastest document question workflow.
3. Native text becomes searchable as soon as its durable save completes; image processing may still be running. Check the processing status and unreadable-page warning before treating coverage as complete. Click **Ask this PDF** to restrict retrieval to this document.
4. Ask a specific question, including the equipment identifier or terminology used in the PDF. Expand sources and open the original PDF at its cited page.
5. Ask a question whose answer is absent, and a question about conflicting values. Expect an explicit lack of evidence or both values, not a guessed reconciliation.
6. Enable asset extraction only for PDFs that actually describe assets and operational records. Inspect the review queue before treating proposed identities as confirmed.

Greetings and acknowledgments use a conversation reply rather than document search. Factual PDF responses show whether they are a model answer, source excerpts after an unavailable/unverified generation, or a no-matching-passages reply for which the model was not called. A no-source reply alone does not diagnose model connectivity.

## Why Docling is used selectively

Native PDFium extraction preserves selectable text quickly. Pages containing raster images are sent to a warmed, isolated Docling worker with RapidOCR/ONNX Runtime and layout/table parsing. Digital pages retain their original page numbers; OCR pages are mapped back to their original positions. The API saves the original PDF and native parse before OCR or asset enrichment. A worker failure returns a processing error and permits retry without losing that saved PDF.

The full `backend/requirements.txt` is required for OCR; `requirements-slim.txt` plus `DOCLING_ENABLED=false` supports selectable text only and rejects scans explicitly. Warm-up can download models on the first installation. The Documents page and `/api/health` now expose Docling worker readiness, busy/failed state and the CPU limits. API/database health remains separate from OCR readiness; configured NVIDIA credentials are not a live availability guarantee. English OCR is configured. Handwriting, poor scans, vector diagrams, equations and visual relationships are not reliably understood. A diagram's OCR labels do not establish its meaning. The default question path keeps digital tables as native text, which can lose column relationships. Selecting asset extraction also requests Docling layout/table parsing. This costs additional time.

## Functional requirements and evidence

| Requirement | Implemented behavior | Remaining limit |
|---|---|---|
| Answer from the uploaded PDF | Document scope, whole short-document context, dense/GIN passage search, RRF/reranking, locally validated streamed JSON, source handles and verbatim support checks | Up to 60,000 characters use whole-document context; larger PDFs retrieve 12 passages with dense and rare-term keyword ranking. Overview questions use opening/distributed passages with an explicit sampling warning; no exhaustive large-document completeness guarantee |
| Handle mixed text/scans | Native extraction plus isolated Docling OCR; original page mapping | No universal handwriting/diagram interpretation |
| Preserve source evidence | Original bytes, hash, parsed passages, original-PDF page links | Bytes are bounded base64 JSON in PostgreSQL; object storage is preferable at larger scale |
| Admit absent/conflicting evidence | Prompted abstention/conflict disclosure, exact handles and supporting quotes checked against cited passages | Citations prove source existence, not semantic entailment; an LLM can still misread a passage |
| Extract assets when appropriate | Optional enrichment, literal source validation; equipment models/component types and pinout tables are excluded from installed-asset identity | Narrative extraction samples at most 24 passages; completeness is not guaranteed |
| Prevent unsafe identity bridges | Cluster-wide cannot-link, entity-kind and explicit namespace guards; singleton records without validated anchors require review | Proposed matches still share provisional clusters; IDs change when membership changes |
| Diagnose failures | Negation handling, citation checks, dependency traversal | RCA is a hypothesis, not proven causation; topology can be incomplete |
| Check compliance | Completion must match a rule and applicable supplied period | Missing periods, expiry, rule versions and legal interpretations require human judgment |
| Report failures honestly | Failed uploads/extraction mark errors; fallback answer modes are explicit; failed extraction is retryable | Jobs are process-local and do not survive server restart |
| Preserve revisions | Changed JSON records archive the old payload and invalidate stale embeddings/operational caches; PDF mention IDs include the content hash | This is source history, not temporal identity, replacement tracking or a full identity decision ledger |

## Non-functional requirements

| Requirement | Current bound | Evidence / gap |
|---|---|---|
| Upload resource control | 1–5 documents, 25 MB each, 50 MB total, at most 1000 pages per PDF; one active upload job | Explicit validation; OCR has a five-minute processing timeout |
| Interactive latency | Fast native text; warmed OCR; no mandatory asset extraction for questions | See `atlas-pdf-acceptance.json` and `atlas-ocr-acceptance.json`; no production SLA |
| Recovery | Save before OCR/enrichment; embedding outage has retry cooldown | No durable distributed queue, resumable upload or whole-pipeline transaction |
| Concurrency | Single-process ingestion lock and shared model request budget | Not a multi-replica lock or load-tested service |
| Network boundaries | Public HTTP(S) connector endpoints, peer IP validation, size/time limits; project-confined path ingestion | No tenant authentication/authorization; run as a local demo, not a public private-data service |
| Privacy | Local original PDFs; local LangSmith tracing enabled with explicit user consent; template remains disabled by default | Retrieved passages go to the configured NVIDIA model; no certified data-residency policy |
| Confidence | Conservative resolution strength and retrieval scores | Scores are heuristics, not calibrated probabilities |
| Portability | Full OCR dependencies pinned; smaller text-only deployment option | OCR needs substantially more memory than a 512 MB free tier |

## What was corrected from the baseline audit

The interactive `atlas-assessment.html` and `atlas-audit-results.json` preserve revision `5491b78`, before remediation. The separately updated `atlas-architecture.html` explains the implemented current paths and links committed source evidence. Their counterexample scripts deliberately capture that baseline and should not be treated as tests that the fixed version must reproduce.

Remediation includes PDF-only retrieval and original-file custody, explicit upload limits, image OCR isolation, failed-job propagation, recoverable embeddings, passage-mode bundle embeddings, retrying absent embeddings, removing stale vectors when content changes, per-batch model budgeting, cluster-wide separation constraints, stable IDs for unchanged membership and added evidence for one existing asset, preserving resolved review history, conservative mention resolution, operational negation, rule/period matching, exact RCA citations, connector network checks, and removal of unsupported landing-page accuracy claims. Regression tests cover these bounded behaviors. The earlier 42 findings are not all closed: the industrial design gaps in the tables above remain real.

## Evaluation without overstating accuracy

Run `backend/eval_document_qa.py` against the local API with valid NVIDIA credentials. It uploads fresh synthetic content, checks original-byte custody, retrieves facts near the beginning and end of a 150-page PDF, checks conflicting values and missing information, rejects a fake PDF, and tests an image-only middle page in a mixed PDF. The checked-in JSON records timings and pass/fail results. This is a small acceptance suite with known answers, repeated paragraphs and one local user, not an entity-resolution benchmark or a representative industrial PDF corpus.

For the teacher's actual document, label 15Ã¢â‚¬â€œ30 questions before testing: direct facts, tables, cross-page comparisons, absent information, contradictions and OCR-sensitive identifiers. Record answer correctness, source-page correctness, unsupported claims, abstention errors, unreadable pages, upload-to-ready time and answer latency. Keep retrieval misses separate from generation errors. Entity resolution requires a separate labeled same/different/ambiguous pair set and cluster-level evaluation; PDF Q&A cannot establish identity accuracy.


The earlier synthetic test was too narrow: answer words could appear in displayed fallback excerpts, so it did not establish model-generated answer quality. The new `backend/eval_manual_qa.py` requires `answer_mode=llm`, expected facts, actual used citations and expected physical PDF pages. Its report records failures before failing the run. It covers two official public PDFs: the 27-page Arduino UNO R3 manual and a 294-page Microchip ATmega328P datasheet. Cases include pinouts, capacities, voltage limits, conflicting clock specifications, late-page errata, missing values, document isolation and a conversational follow-up, plus four concurrent requests. Source excerpts never count as successful generated answers. See [the measured report](atlas-real-document-acceptance.json).

The wider evaluation exposed invalid model JSON and keyword ranking misses after unit tests passed. NVIDIA request parameters now disable Nemotron 3 hidden reasoning and constrain structured output. A subsequent correct summary used an unrelated citation; generation now supplies verbatim supporting quotes that are checked against the selected passages. These checks improve auditability but cannot prove semantic entailment or prevent every wrong conclusion.

The final recorded run passed all 18 checks. Selectable text became searchable in 0.444 seconds for the 27-page manual and 5.821 seconds for the 294-page datasheet. Full processing, including image-page OCR, took 55.673 and 22.989 seconds respectively. Sequential answer latency had a median of 2.290 seconds; four concurrent requests completed in 3.533 seconds. These are measurements on this laptop with the configured hosted provider, not guarantees for arbitrary scans or production traffic. Both stored originals matched the uploaded bytes.

Backend regression: 97 passed locally, plus the new forged-RCA-citation regression, including PostgreSQL revision and retrieval contracts. Frontend build passed; lint reports four existing warnings and no errors. CI now provisions a pgvector database instead of silently avoiding database contracts. Hosted-model and full OCR acceptance remain local checks because they need credentials and the full runtime.

## Document policy and source counts

| Input | Default treatment | Optional graph behavior |
|---|---|---|
| Manual, datasheet, reference paper | Preserve PDF and answer from its passages | Product models, component types, pin numbers and specifications are knowledge, not automatically installed units |
| Installed equipment register | Preserve PDF and enable asset extraction when requested | Identifier-bearing tables and sampled narrative mentions become source records; resolve validated identifiers, flag ambiguity |
| Incident, inspection or rule document | Preserve PDF; questions do not require a graph | Explicit asset/event mentions can create operational evidence; an event or mention does not itself prove identity |
| Mixed document | Use the same source-first question path | Narrative enrichment samples at most 24 eligible passages; unsampled sections remain searchable but may have no graph representation |
| Blank, protected or unreadable content | Surface processing errors or coverage warnings | Retain the original after durable save; reprocess when possible, do not manufacture facts |

PDF connectors show stored versions, searchable passages and separate asset mention counts. Zero asset mentions is valid for a reference manual or when extraction was not requested. Older caches report unknown extraction coverage. PDF connectors cannot perform JSON sync; reprocessing uses the stored original. Legacy uploads are backfilled into the passage index and PDF source list without changing their underlying records.

The entity-resolution research informs the distinctions above; it does not certify the implementation. Physical instances, functional positions, equipment models, measurements, observations and document revisions have different identity semantics. Explicit kinds and namespaces prevent contradictory merges when supplied. Unknown scope, replacements over time, aliases without strong evidence and provisional review clusters remain limitations. PDF answer tests are separate from a labeled same/different/ambiguous pair and cluster benchmark; no industrial accuracy percentage is justified here.

## Setup checked and what still needs evidence

Local PostgreSQL and real NVIDIA chat/embedding/reranking requests were exercised. Retired embedding/reranking endpoints were replaced, and ONNX Runtime was installed for OCR. Local secrets remain in ignored `.env` files. Other optional credentials were not rotated or certified; the app's required path is the direct PostgreSQL connection and NVIDIA key, with local Docling for OCR. LangSmith tracing is optional and disabled.

A six-month engineering project is defensible as a reproducible prototype with transparent limits, source-backed demonstrations and measured failure cases. Industrial deployment additionally requires authentication and tenant isolation, durable queues, temporal/versioned identity decisions, semantic retrieval for long documents, larger representative evaluation sets, load testing, observability, backup/restore validation and sector-specific review. Those requirements cannot be honestly satisfied by a small passing synthetic demonstration.

## Asset workflows and OKF: separately tested

`backend/eval_asset_workflows.py` runs the real ingestion, matching, graph projection, operational extraction, OKF materialization, dense retrieval/reranking, RCA and compliance workflows against PostgreSQL and the configured NVIDIA endpoints. Its outer database transaction rolls back all labeled evaluation records, including derived graphs and dossiers. [The report](atlas-asset-workflow-acceptance.json) records 14 passing checks and unchanged persistent table counts. This is a small synthetic scenario with known identity labels and a real model, not an industrial entity-resolution accuracy benchmark.

Five records for one installed pump resolve together; another serial stays separate. The healthy pump gets no failure edge. Cited Markdown OKF dossiers are stored and embedded. RCA constrains citation IDs with a per-request JSON enum and validates them locally; it produces uncertain, source-cited model hypotheses; no observed failure means no invented diagnosis. An old-period completion and a different-rule completion cannot discharge the current obligation. Revising the completion to the correct rule and period updates the graph, retains the unchanged canonical ID and archives the old source payload. No rules means unknown. Compliance checks recorded obligations; a green record check is not legal certification.

Both workflow narratives now declare `llm`, `manual_evidence` or `no_evidence`; outage, invalid JSON and truncation cannot be displayed as successful model analysis. RCA strength scores are heuristic and the UI no longer marks a hypothesis verified. Operational fallback extraction remains retryable and produces an ingestion warning. Asset retrieval reports embedding/reranker degradation instead of silently claiming the full stack succeeded. Its actual algorithm fuses source-record dense and full-text rankings, reranks candidates, then appends the best matching OKF dossier; it does not fuse all three stores in one RRF list. PDF retrieval now has its own dense/full-text fusion and reranking path; the former lexical-only limitation is recorded in earlier evaluations.

After this evaluation the live database retains fifteen documents (ten preserved originals plus five public/rasterized test inputs) and has no asset records/dossiers after cleanup. Manuals uploaded without installed-asset extraction remain usable for questions and do not manufacture asset inventory. The evaluation deliberately leaves no pump fixtures behind. OKF here means the project's Markdown/frontmatter asset dossier convention; no external interoperability certification is claimed.

## Docling on this laptop

Measured hardware: AMD Ryzen 5 7530U, six cores/twelve logical processors, 11.84 GiB physical RAM and integrated Radeon graphics. At inspection, free RAM was only 1.54 GiB and the existing Docling worker had about 1.61 GiB private memory allocated. Windows working-set residency was much lower because pages can be paged out; it must not be confused with total model memory. This is a CPU deployment, not local inference of the hosted 120B-parameter NVIDIA chat model.

The installed Docling 2.113.0 / docling-ibm-models 3.13.3 stack uses local Heron layout, TableFormer FAST and RapidOCR ONNX models. It now explicitly uses two CPU threads, one-page OCR/layout/table batches and bounded queues of two, with one warmed isolated worker and ten-page PDF subsets. The former `perf.page_batch_size` assignment did not bound the installed threaded pipeline's defaults. No extra model family was downloaded. Worker readiness appears only after its pipeline initialized. [Runtime acceptance](atlas-docling-runtime-acceptance.json) reprocessed the existing three-page mixed PDF in 5.118 seconds and required a real model answer citing the image-only second page.

[Weight verification](atlas-docling-weight-verification.json) compares local layout and both cached TableFormer safetensors SHA-256 digests with official Hugging Face metadata at pinned repository revisions. The three local RapidOCR ONNX files match the hashes in the installed version's model catalog. The accurate TableFormer file is cached but the application selects FAST. The inspected TableFormer loader uses safetensors; its legacy checkpoint loader requests `weights_only=True`. The layout path uses local pretrained files without enabling remote custom code. These checks establish file provenance and a conservative loading path, not a malware certification or a guarantee against every runtime vulnerability.

Docling's [official model catalog](https://github.com/docling-project/docling/blob/main/docs/usage/model_catalog.md) describes the separate layout/table/OCR stages; its [advanced options](https://docling-project.github.io/docling/usage/advanced_options/) describe prefetching and offline artifact configuration. Native extraction stays available independently of OCR. The worker can still exceed memory/time limits on extreme page geometry or extensive scans. A sustained 150-page all-scan load, handwriting and complex engineering-diagram interpretation have not been validated. Do not infer production throughput from the fast selectable-text timings above.

## Architecture delivery

The interactive architecture is pinned to implementation revision `1b7ce184b55bb2486de0b50edf4e2332b0a09663`. [Finalize receipt](images/atlas-architecture.finalize-summary.json) records passing showcase validation, strict provenance checks and automated browser checks with zero diagnostics. [Capture evidence](images/atlas-architecture.visual-check.json) records successful light/dark captures at 1440×900 and 2048×1320. Those four current captures were also inspected visually: labels and routes are legible, with no route crossings. The optional PDF mention-to-NVIDIA route intentionally follows the outer edge. The generated capture receipt retains `visualReview=pending`; manual inspection is recorded here separately rather than rewriting tool evidence.


## 12 October 2026: broader document and chat acceptance

All 16 present Markdown files under `docs/architecture` were read, including the combined report. Historical design claims are now distinguished from current contracts in the existing numbered notes. The bounded LangGraph router remains: this is not an unrestricted commanding agent that can write to industrial systems.

The baseline user's three failures are preserved in [actual before responses](atlas-chat-failures-before.json). Capability questions had bypassed scope routing; “explain the PDF” searched for the word “explain”; a recent-incidents request could describe a 2009 reference report as recent. Capability replies now describe actual read permissions, long-document summaries retrieve representative sections, and logged incidents query operational graph links. General reference questions can use document knowledge without pretending to be site RCA or a compliance verdict.

[The frozen gold set](atlas-unseen-gold.json) was prepared before upload from three official sources new to this Atlas corpus: the HSE five-page pressure guide, HSE 69-page L122 code, and NI 29-page sensor guide. A PNG and two-page PDF are faithful rasterizations of HSE pages, testing OCR without selectable text. These are not genuine historical scans or handwriting, and public documents cannot be claimed unseen by the hosted model's training. Since the failures were used to repair code, this set is now a regression set, not an independent blind benchmark.

[The final report](atlas-unseen-acceptance.json) records **22/22 strict checks**, with no source-excerpt fallbacks, and 22 persisted LangSmith root runs with real model children. It retains four failed attempts, actual failed generated answers, source/trace IDs and quote/schema warnings. Long fallback excerpts are clipped with their full-text hashes retained; model outputs remain in the original LangSmith runs. The first attempt's TTFT/rate arithmetic was invalid for buffered output and is explicitly marked unusable. Earlier small passing tests alone did not establish these behaviors.

The final medians were **0.628 seconds to first provider content**, **146.135 provider completion tokens/second**, and **3.468 seconds to the validated answer** (3.471 seconds total). Token rate includes JSON and support text, not just prose. A constrained JSON-mode probe yielded one completed chunk despite requesting streaming; ordinary completion produced multiple chunks. The app streams ordinary completion JSON internally and enforces Pydantic types, bounded source handles and verbatim quotes before displaying an answer. One corrective attempt may use short strings copied from the actual source; this does not prove semantic entailment. A missing key, outage, bad JSON, unsupported quote, invented citation or truncation cannot be marked a successful generated answer.

Initial upload-to-complete measurements, including OCR and embeddings: HSE guide **11.554 s**, L122 **16.933 s**, NI guide **50.762 s**, PNG **16.969 s**, two-page scan **22.243 s**. Selectable text became searchable in **0.722 s**, **0.948 s**, and **0.484 s** respectively. Subsequent runs explicitly reused uploads and do not count their sub-second lookup timings as ingestion throughput.

[Existing index verification](atlas-existing-index-acceptance.json) covers all ten preserved PDFs. [Custody/state verification](atlas-custody-and-state.json) confirms all **2,103 passages** are embedded, the PNG's exact source bytes/hash survive, and there are **zero persisted source records or assets** after test-fixture rollback. Raster uploads preserve their original source and create a PDF view for page citations. PNG/JPEG validation bounds images to 20 megapixels; phone EXIF orientation and transparent backgrounds are normalized before OCR. Handwriting and engineering diagram meaning remain unvalidated.

The expanded [asset workflow report](atlas-asset-workflow-acceptance.json) records **20 passing checks**, including chat-to-RCA, chat-to-compliance, graph lookup and incident-ledger listing, plus matching, OKF, actual model extraction, benign-noise rejection, rule/period completion, revisions and rollback. Fixtures are labeled synthetic; this is not evidence of industry-wide entity-resolution accuracy. The complete local backend suite passed **105 tests**; frontend lint/build passed with four existing hook warnings.

LangSmith was disabled locally (`LANGCHAIN_TRACING_V2=false`). The user explicitly approved exporting prompts, retrieved passages, responses and workflow metadata to the existing `atlas` project; the local setting was enabled and actual persisted runs were read back. Chat shows its root run ID, real processing activity and generation metrics. Private model reasoning is not exposed. Health still reports API/database/OCR status and must not be read as proof of factual correctness or future provider availability.

New PDF content hashes coexist with prior uploads; a later upload is not automatically an authoritative replacement. Structured records with the same source ID archive the prior payload and invalidate stale embeddings/enrichment. Effective dates, document supersession authority, temporal identity and a complete semantic conflict ledger remain design gaps. Sector deployment also requires authentication/tenant isolation, durable jobs, backup/restore tests, representative labeled data and sustained load testing. These remain limits of a defensible local prototype, not claims solved by this acceptance run.


Final incremental checks: [four concurrent requests](atlas-final-live-checks.json) passed in **5.075 seconds**, alongside a conversation follow-up and invalid-image rejection. This is four-request acceptance, not a sustained-load SLA. The browser file-picker/upload flow was exercised with the actual HSE guide: identical bytes were recognized, the job reported zero failures and the document count remained 15. The initial list now shows loading/errors instead of falsely displaying an empty corpus while a request is pending.

Canonical continuity was separately repaired: adding new source evidence to one existing asset now retains its identifier. The expanded live scenario verifies growth from five to six records and preserves the ID. Merges/splits are not assigned an old identity by this rule; complete lineage and alias redirects remain gaps. Source-less canonical lookups are computed from the index without invoking a model. The unused uncited generation path was removed.
