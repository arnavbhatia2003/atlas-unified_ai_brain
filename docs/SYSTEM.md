# System design and architecture

Status: shared-workspace development build; industrial chatbot acceptance incomplete. Reviewed: 4 November 2026.

## Read this first: the manual examination path

The next delivery is one workflow: upload up to eight unfamiliar manuals, see processing status, ask questions, inspect the cited originals, and recover visibly from failures. Asset matching, graphs, RCA and compliance are separate workflows. They are not prerequisites for this examination path.

The existing path is: **original files → durable upload job → native text / optional Docling → stored passages → retrieval → hosted answer → source and meaning checks → cited response**. LangGraph coordinates these steps. It does not make the sources complete or the answer correct. The topic classifier guards scope; it is not an answer-quality evaluator.

Gemini can read original PDFs visually without Docling. This is the direct-PDF baseline, and it must be compared before choosing more parsing work. Docling is a document processor: OCR, layout and reusable table cells can help retrieval or a text-only provider. It is not mandatory before a multimodal model. Installing its weights is not training it on the user's manuals. Its present Codespaces CLI is not connected to app uploads.

The user's 2 November direction keeps Docling available where extraction is needed, including for text-only models. It still runs only in Codespaces. Choose the evidence path by the question and measured source coverage:

| Available evidence | Required path | Failure boundary |
|---|---|---|
| Native passages preserve the requested facts and qualifications. | Retrieve literal text and table evidence. | Missing table associations or warnings are extraction failures, even if the answer sounds plausible. |
| Facts require an original diagram, scan or image. | Send explicitly selected original pages through the bounded Gemini input route. | Page delivery and figure location are implemented. Visual-answer acceptance remains T09. |
| Reusable OCR/layout/table cells are needed for retrieval or a text-only model. | Run remote Docling, retain original pages and validate extracted values/structure. | Uploads send scanned pages to the configured Codespace (below). Live OCR quality and the direct-PDF comparison remain T10. |
| Neither available visual input nor validated extraction establishes the facts. | Return incomplete evidence or an unavailable-processing outcome. | Do not silently substitute text-only inference, invent OCR repairs or infer arrow direction from isolated labels. |

The grounded-answer implementation now uses a LangGraph subgraph: **generate → verify → publish**, with **verify → correct → generate** allowed once for a rejected answer contract. A generation/service failure, failed review service or second rejected draft goes to **failed** and labelled source excerpts. Source support and required-fact checks remain mandatory. Nested custom events are explicitly forwarded to the outer chat stream. This is a controlled workflow; it adds no autonomous browsing or tool loop.

Claim checks, 24 November 2026: each claim still has an isolated check. A claim may state a result derived by explicit arithmetic or comparison. The server recomputes plain `a + b × c = d` expressions and `≤`/`≥`/less-than comparisons and rejects a wrong result or an operand absent from the claim's cited spans, even when the model check accepts it. Unitless counts of 1-12 are left to the model check because a source may list items rather than print the count. The model check is told to verify each operand, unit and condition and to recompute. Visual direction and unit rules (c99ffda) are unchanged. Each check receives `recorded_document_metadata` (upload filename and physical page) for its own citations; it can support a document name, not an unstated edition, year or author. Generated section headers are not metadata. Within one answer a correction resends only claims whose text or evidence changed; an unchanged claim keeps its earlier verdict, including a rejection. The completeness check always reruns.

Google async transport recovery is separate from that correction edge. A selected 500/502/503/504 can receive one retry before any streamed chunk, within the caller's deadline. The client honours a valid Retry-After up to 30 seconds, adds jitter and reacquires its model limiter. Longer/invalid waits, 429, authentication/invalid-request errors, cancellation and partial streams do not trigger automatic recovery. SDK retries remain disabled and graph nodes have no blanket replay policy. The LangChain RetryPolicy default is intentionally not added around an entire answer/review node because that would repeat completed calls and checks. Blanket NVIDIA RunnableRetry was removed: some installed SDK paths discard structured HTTP status, so Atlas cannot safely classify their failures. Available structured status is retained; error text is not parsed to guess it. Whole-request quota admission remains T05.

The first eight-document development corpus has 525 pages / 32.38 MiB. The actual HTTP/queue/native-text upload completed in a disposable database, retaining all eight source hashes and extraction warnings. This is ingestion evidence, not answer acceptance. The complete corpus counted 294,199 Gemini input tokens, above the comparison's 200,000-token guard and the user's previously supplied 250,000 TPM allowance. No generation was started for that complete input. A 1M context window does not override project rate limits. Sources, frozen questions and failures are under evaluation-results/fullflow-20261101.

The target comparison is **text retrieval plus selected original visual pages**, against direct PDF reading on the same questions. Keep source bytes and physical pages in either path. Retrieval reduces repeated input; visual pages preserve facts absent from text, such as a scanned arrow label. A model-generated image description is derived context, not an original quote. The explicit-page path produced one checked NASA answer; the Pico question still failed before publication. Full visual-answer acceptance remains open.

| Order | Delivery gate | Evidence required before the next stage |
|---|---|---|
| 1 | Upload and recovery | Eight-file admission within 50 MiB/file and 100 MiB/batch; originals survive failure; disconnect/restart/cancel/explicit retry keep truthful status. The 4 November browser experiment passed local multipart upload, limits, duplicates, reconnect, cancel/retry and abrupt backend restart with retained original hashes; hosted methods were blocked. See T18 evidence. |
| 2 | Source coverage | Page-labelled text, tables with headers/units/footnotes, scanned diagrams and real handwriting. Identify missing evidence before answering. Current native-only warnings and bounded Docling comparisons do not satisfy all these categories. |
| 3 | Complete retrieval | Same frozen multi-document questions and source labels; measure missing required support, identifier collisions and conflicting revisions. Compare text and visual evidence separately. |
| 4 | Answer and provider handling | Correctness, required facts, false abstentions, unrelated requests and injected instructions; retain 429/503/timeouts, malformed output and empty responses. No error is scored as a generated answer. |
| 5 | Quota and routing | Both providers' chat and upload-job inference has durable operation caps. Both providers reserve known post-draft overview work together. Direct record publication, RCA and compliance also have operation guards. Possible drafts/retries, live role acceptance and actual account-wide allowance remain incomplete. Verify free-project limits before enabling an alternate route. |
| 6 | Teacher holdout | One retained end-to-end run on unseen teacher-selected files, with human review and no subsequent tuning presented as holdout performance. |

Model roles remain candidates: 3.8 Flash for visual or demanding multi-source questions; 3.6 Flash for a measured alternative; Flash-Lite only for cohorts where its routing/review quality is checked. DeepSeek NIM is a text alternative that still needs a successful final-answer and tool/schema comparison. Do not send visual-only evidence to a text-only fallback, evade quota with another key, or silently remove source checks. A failure may require waiting, narrowing the request or an explicit incomplete-evidence response. Automatic provider fallback is not implemented. NVIDIA remains the saved runtime default until an end-to-end candidate is accepted.

For each defect: retain the failing file hash, page, question, settings and trace; reproduce it at the first failed stage; repair that stage; rerun the original case and related regressions; report both outcomes. Ragas supplies fallible retrieval/answer metrics. LangSmith supplies call traces, errors, usage and timing. Neither replaces independent source review. Do not run more parser speed batches while source/answer delivery gates are unresolved.

The current API contracts are Google's [PDF document guide](https://ai.google.dev/gemini-api/docs/document-processing), [3.8 Flash capability table](https://ai.google.dev/gemini-api/docs/models/gemini-3.8-flash) and [project-level rate limits](https://ai.google.dev/gemini-api/docs/rate-limits). Its multimodal input support does not itself wire page images, audio or files into Atlas. Audio generation and Live API are not capabilities of this model's listed text-output endpoint.

### Selected manuals and original pages — implementation update, 2 November

The API accepts one document ID or an explicit list of one to eight distinct document IDs. Retrieval and topic context use that same selection; asset workflows cannot widen it. Missing documents fail before a model request. The browser retains the selection in its URL. All sources now requires an explicit choice.

An empty search over selected manuals checks processing status and unreadable pages in that scope. When processing is incomplete, chat reports incomplete evidence and skips generation. The evaluator records that outcome separately from a supported absence. The browser directs the user to document status or original-page input.

For visual questions, the browser can select up to four physical pages from those manuals. The server checks original hashes and extracts PDF pages in an isolated, bounded PDFium process, without OCR or a local model. Original PNG/JPEG inputs keep their bytes and have a 16-million-pixel limit. Prepared inputs have an 8 MiB total limit. Each visual reference binds the document hash, physical page and derived payload hash. Generation and isolated visual review receive those same bytes. Text claims still use literal source spans; visual claims carry page references and no invented quote. Citation links reject a changed source hash.

This is an explicit-page route. The figure picker suggests locations from indexed captions and reviewed Codespace exports. The user checks and selects the original page. Only the selected Gemini 3.6/3.8 profiles have an enabled original-page contract. Another provider fails visibly rather than dropping images. Remote Docling is still unconnected. General handwriting and diagram acceptance remain open.

Both providers' inference inside active application chat reserves a durable Postgres ledger entry before dispatch. Google chat/retries and NVIDIA async chat/streams, embedding queries/passage batches and reranker batches share the turn's 24-attempt and 400,000-estimated-token defaults. NVIDIA tools count even when Google generates the answer. Rows separate provider and inference kind; they contain no prompts or keys. Worker-thread embedding admission returns to the owning event loop. Ending the operation invalidates its shared deadline, so queued work cannot admit a later batch. Upload jobs and standalone record/RCA/compliance workflows use this guard too; standalone diagnostics own explicit evaluation budgets.

One upload job shares the existing CHAT_MAX_MODEL_CALLS, CHAT_MAX_ESTIMATED_TOKENS and CHAT_TIMEOUT_SECONDS limits across all its files and nested inference. Its stable job ID binds ledger usage across automatic restart recovery. Under the same admission lock, earlier sent/pending attempts count against the remaining call/token capacity. Successful reported tokens reconcile; unknown usage stays reserved. A deadline closes the ingest generator and marks the job failed with inputs retained. Native originals/passages already saved remain available. The 360-second default applies per execution attempt; the existing three-attempt recovery cap remains. An explicit retry creates a linked new job with fresh operation capacity, without clearing provider cooldowns. Direct record publication (including connector sync/removal), RCA and compliance create guards when standalone and retain parent limits when nested. A stream restores its ContextVar before yielding, so closure from another task cannot leak its allowance. Standalone diagnostics own explicit evaluation budgets. Idle startup makes no hosted or parser warm-up call, and Docling defaults to disabled. Startup may still recover a previously queued upload; first-request cold latency remains unmeasured.

Google additionally uses 200,000 estimated tokens per minute and 20 primary / 500 fast attempts per rolling 24 hours by default. One model used in both roles uses the stricter allowance. No NVIDIA daily/TPM limit is invented. Optional NVIDIA_MAX_RPD (default 0, off) is a local rolling 24-hour allowance across all NVIDIA models and kinds. Admission counts sent and pending attempts plus the planned group and its mandatory checks, and refuses before dispatch. It is a local cap, not a measured provider quota. Actual reported total tokens replace a successful reservation; failed/unknown usage remains reserved. A structured HTTP 429 pauses Google's model or all NVIDIA models locally for the rolling 24-hour window; NVIDIA's unknown account/model scope requires the broader guard. Errors without structured status remain unknown. These guards cannot see other clients or establish remaining account quota. No model/key fallback is automatic.

Before claim/completeness review, either provider prepares every required request and admits the whole group in one ledger transaction. Google includes both model roles when visuals require them and checks its daily allowance. Both providers derive group deadlines from configured pacing, generation bounds and remaining operation time. No check starts when the group cannot fit. Each reserved slot is consumed once; extra attempts need additional allowance and cannot consume another check's slot. Actual request estimates, deadline and available cooldown status are checked again before dispatch. All source checks remain mandatory.

On cancellation or failure, slots known never to have reached inference are retained as cancelled with actual_tokens=0 and removed from local allowance counts. A sent cancellation has unknown usage and keeps its reservation. A process crash or failed cleanup conservatively retains pending reservations; do not infer that a recorded reservation was a provider call. Group progress events distinguish reservations, started attempts and released slots.

For both providers' overviews, known post-draft work is one plan: all source-local rewrites, isolated claim checks and the completeness check are reserved before the first rewrite. Future check estimates include the server's maximum rewritten text length and JSON escaping. Each point still sees only its selected sources; original visual bytes and generation metrics remain attached. A mixed text/visual point can narrow to native evidence during rewriting. When this changes the review model, the plan conservatively holds both model roles and releases the unused one. This can reject a feasible plan near a quota limit; it does not promote a model or discard visual-only support.

The ledger marks future reservations pending=true. They hold turn capacity and Google's daily capacity. They enter the rolling minute counters only at admission to inference. Admission marks the row pending=false, resets its start time and replaces the future bound with the actual request estimate. The durable request cap uses the configured RPM, rounded down to a whole request with a minimum of one. It applies per configured Gemini model and across guarded NVIDIA request kinds. When the rolling minute is full, admission waits for its oldest call to leave the window (event `admission_wait`) and fails visibly only when that slot falls after the operation deadline. The fallback clock starts only after admission, so a wait is never a provider timeout and never selects another model. Source groups add one rolling minute to their own deadline for this wait. Call and token caps are unchanged. Process-local pacing still applies. Successful reported usage reconciles the token estimate. The additive upgrade defaults earlier rows to pending=false, provider=google_genai and kind=chat. Readiness checks all three column types. This checkout's retained local database was upgraded on 4 November.

Initial generation, a permitted correction and their transport retries each require room for the minimum later review: one claim check and one completeness call, plus one rewrite for an overview. For Google, admission also checks daily room and cooldown for those calls' model. The check uses the primary role when the request includes selected page images and the fast role for text. It forecasts these calls without reserving them, so another turn can still use that capacity. An abstention needs only the completeness call, so near a cap the floor can reject a draft that would have fit. Actual claim counts and review inputs become available after generation. Each correction receives a fresh post-draft plan within the same turn caps and deadline. Both providers recheck the turn token budget before sending reserved requests, after reconciling reported usage. A call already sent can consume more than its estimate. Provider failures, external usage or a later minute limit can still stop an admitted plan.

NVIDIA chat, embeddings and reranking also share the existing process-local limiter. Reranking acquires one slot per SDK request batch, not per candidate pool. `get_reranker` sets the batch size to 64 (the SDK default of 32 split every 36-candidate PDF pool into two calls); NVIDIA documents 1-512 passages per Nemotron 3.5 Rerank request. Both document and record retrieval await its async reranker; cancellation while a later batch waits prevents that batch from starting. Already-dispatched work may still use quota. The SDK still owns payload construction, ranking and top-n merging. Pacing applies outside guarded operations too; the durable ledger does not establish NVIDIA account allowance or cover every independent entry point.

All chat routes have a 360-second total deadline, including rate admission and checks. Visual admission uses a declared page allowance plus native-text byte size; PDF container bytes are not tokens. Image input uses a larger allowance. Text/schema estimates and visual allowances are estimates, not a provider tokenizer or bill. Source checks are never skipped to fit a budget; excess work stops with an event and an unavailable-answer outcome. Independent quality, full trace lineage and whole-provider acceptance remain open in TASKS.md.

## Data flow

```mermaid
flowchart TD
    U[Browser] --> API[FastAPI routes]
    API --> D[PDF and image parser]
    D --> P[(Original bytes, parse and passages)]
    API --> I[JSON, CSV, XLSX or public JSON API]
    I --> S[(Source records and revisions)]
    S --> ER[Field discovery and entity resolution]
    ER --> G[(Canonical assets, graph and asset dossiers)]
    P --> R[Document retrieval]
    G --> R
    API --> T[Topic check]
    T --> R
    T --> W[RCA and compliance workflows]
    G --> W
    R --> L[Hosted model]
    L --> V[Claim, span and citation checks]
    V --> U
    W --> U
```

Chat has no web-search tool. A connector may fetch an API during sync.
Sync is accumulative: records missing from a later sync stay stored, and the sync reports how many are absent.
NVIDIA is the saved chat default; AI Studio chat is an opt-in candidate. Embeddings and reranking use NVIDIA.
Selected source text leaves the computer for those requests.
Optional LangSmith tracing can also export prompts, evidence and answers. It is off in the example configuration.
When enabled, a dispatched inference attempt has a separate child span with run/attempt IDs, provider/model/kind, terminal status, structured HTTP status and reported token counts. It has no input content or raw error text. It uses the chain type to avoid duplicate model token/cost aggregation. Attempt telemetry is best effort and cannot change ledger/inference outcomes. Unfinished spans close as operation_ended when their operation exits. The full retrieval/prompt lineage target remains open.

Two evidence paths serve different questions. Manual questions use document passages directly.
Installed-asset questions use retained site records, reviewed identities and graph links.
A graph link can connect evidence; it does not establish causation or turn a product description into a site observation.

## Components and contracts

| Component | Code | Responsibility |
|---|---|---|
| API | backend/app/api/routes.py | Validate requests; expose uploads, imports, queries and event streams. |
| Documents | services/documents.py, document_worker.py, remote_parser.py | Save native text first; scanned pages go to the configured Codespace's Docling job through gh. Docling never runs locally. |
| Document custody | services/document_ingest.py, document_index.py | Save source bytes and parse before enrichment; index passages. |
| Structured input | services/record_import.py, connectors.py, pipeline.py | Validate records, save changed payloads and retain prior values. |
| Identity | engine/schema_discovery.py, engine/resolution/ | Classify fields; compare identifiers and optional embeddings; flag conflicts. |
| Graph | engine/graph/, services/persistence.py | Rebuild derived assets, links and review items from retained records. |
| Retrieval | workflows/retrieval.py | Retrieve passages and asset evidence; report missing embedding or reranking stages. |
| Answering | workflows/chat.py | Check topic, select a bounded workflow and validate model output before display. |
| Diagnosis | workflows/rca.py, compliance.py, extract_ops.py | Extract events; produce cited hypotheses and recorded obligation checks. |
| Browser | frontend/src/pages/, lib/api.ts | Upload files, review imports and matches, show sources and workflow results. |

## Storage model

All stores use PostgreSQL with pgvector. The graph is an edges table; it does not use a separate graph database.
The following diagram shows logical links. Some links use source names or text IDs rather than foreign keys.

```mermaid
erDiagram
    CONNECTORS ||--o{ SOURCE_RECORDS : supplies
    SOURCE_RECORDS ||--o{ SOURCE_RECORD_REVISIONS : retains
    SOURCE_RECORDS ||--o{ ASSET_SOURCE_RECORDS : links
    UNIFIED_ASSETS ||--o{ ASSET_SOURCE_RECORDS : combines
    UNIFIED_ASSETS ||--o{ ASSET_IDENTIFIERS : has
    UNIFIED_ASSETS ||--o{ EDGES : participates
    UNIFIED_ASSETS ||--o| OKF_DOCUMENTS : projects
    DOCUMENT_PARSES ||--o{ DOCUMENT_CHUNKS : contains
    DOCUMENT_PARSES ||--o| DOC_EXTRACTIONS : caches
```

`document_parses` retains original bytes and parsed content. `document_chunks` retains page and chunk numbers, source SHA-256, parser/index versions, exact-text hash and item coordinates. Docling JSON and table cells remain in the custody record. Source labels stay separate from derived retrieval context.

Parser revision atlas-evidence-4 explicitly includes Docling's body and furniture layers. Header/footer furniture becomes separate document_metadata passages with its original page, item reference and coordinates. It does not alter body heading paths or join metadata to procedures. Notes, background and invisible layers are not added. This fixes a body-only export omission when source metadata exists in the Docling result; it cannot recover text the model never extracted or repair table cells. Existing stored parses are not silently rewritten.

The experimental Codespaces worker reads the validated deploy/docling.json profile. Inference threads, stage batches, queues, OCR and table modes are explicit and form the converter cache key. Before model conversion it checkpoints native text and, by default in that remote profile, hashed original-page previews. The application default still omits preview export and local Docling remains disabled. The manual job checks custody, page completion and optional source-labelled text/cells. Those checks do not certify semantic completeness or diagram interpretation. compare_parsing.py compares frozen pages and never promotes a profile. Operations owns its commands and resource limits.

Upload transport (T10): with DOCLING_ENABLED=false and REMOTE_PARSER_CODESPACE set, parse_pdf sends pages that have an image and no native text to that Codespace. remote_parser.py uses only `gh codespace list/ssh/cp`, checks that the Codespace is Available and never starts it. It runs the same docling_job.py on up to ten physical pages per job and imports passages and tables only after the manifest has no failure, the original SHA-256 and requested pages match, any recorded artifact hash matches and all content stays on those pages. Native passages remain for selectable pages, and the original bytes and page numbers are unchanged. Remote validation warnings become parse warnings; raw.remote_parser keeps the artifact hash, timing, versions and options per job. The upload job emits `waiting_remote_parser` during the wait. A stopped Codespace, missing gh or failed check marks the document failed with its reason and keeps the native passages and job input for retry. Restart recovery reruns the document. These checks cover custody, not OCR accuracy.

An operator can import figure labels from a completed job into `document_figure_hints`. Import checks the original SHA-256, physical page coverage and output limits. Each index row retains the source and artifact hashes. Search joins only this small index to the selected document IDs and their current source hashes. The original bytes and native answer passages stay separate. The user inspects and selects the suggested original page before visual inference. The index covers only imported pages and exact figure numbers.
PDF citations use `PDF:<document ID>:p<physical page>:c<chunk index>`.
Structured source citations include the connector name and record ID.
`manual_decisions` retains review decisions. `workflow_runs` retains RCA and compliance reports.
`OKF` means this project's Markdown asset dossier convention. It is not an interoperability certification.

## Identity and graph rules

Field classification uses value patterns, field-name similarity and fixed concept weights.
These are general heuristics, not an industry-trained accuracy model.
Resolution compares candidate pairs, then forms clusters while checking contradictory identifiers and identity scope.
Human merge and separation decisions persist across rebuilds.
A shared descriptive value such as a model number adds no merge confidence. Similar text plus a shared model is suggested for review, never merged automatically.
The current candidate comparison is quadratic. Measure it before using a large asset register.

A manual model or component type does not establish an installed asset.
Document asset extraction is optional and samples at most 24 eligible narrative passages, plus eligible tables.
Full-text document questions do not require asset extraction. Layout/table processing is independent of that option. Undecodable/control glyphs are flagged; where Docling is enabled in the Codespace, they request OCR from the rendered page. Native-only mode preserves them with a warning and never repairs a value. Parser version atlas-evidence-6 keeps those warnings and exports visible OCR text nested inside pictures. Keep picture annotations and hidden layers outside source quotes. Missing/repeated table headers, unreadable text and numeric-token discrepancies produce visible warnings. Image-only native failures point to original-page input or remote OCR; originals remain available.
Source records survive a graph rebuild. Physical links, operational links, asset dossiers and the published source fingerprint commit together. A publication failure rolls back the derived changes. Asset workflows check the published fingerprint against current records and stop when they differ; raw updates remain available for retry.
RCA calls the model only when the asked asset has a recorded failure. A failure on a depended-on asset can explain that failure but cannot replace it; it is listed as unresolved instead.

## Retrieval and answer checks

Short selected documents use complete text up to a 60,000-character limit.
Long documents use keyword and optional vector retrieval, with optional reranking.
Passage construction groups headings and following text within a physical page, then uses character windows with overlap. Windows do not overlap across pages. When a hybrid-search passage starts mid-sentence at a page boundary (after header-only lines), retrieval adds the stored previous chunk; when it ends mid-sentence there, it adds the next chunk. Missing beginnings come first. At most k//4 neighbours (3 of 12) are added and no ranked passage is displaced, because displacement lost gold pages in the development replay. Neighbours keep their own citations and spans. Table rows retain labels and cells. Tables of at most 6,000 characters also have a complete-table passage alongside individual rows. Repeated or blank headers do not discard values.
Parser revision atlas-evidence-7 uses the preceding Docling body heading on the same physical page as table retrieval context. It keeps this heading separate from table cells and row text. The heading helps distinguish nearby tables. Its position alone does not establish a footnote or condition relationship.
OCR uses word boxes to separate adjacent columns. Simple OCR tables can be re-read from cell crops; originals, crop bounds and OCR scores remain available. Merged or overlapping grids retain warnings. OCR scores are not correctness probabilities.
The worker reuses one model pipeline and forces full-page OCR only on damaged or scanned pages. Usable partial conversions retain native fallback pages and visible warnings; they are not reported as complete extraction.
An overview combines the first 32 passages with 16 distributed samples, with at most 64 passages and 60,000 characters. Each overview passage uses at most 1,100 characters. This is not an exhaustive review. Named procedures use ranked search rather than this sample.
Retrieval reads large custody JSON once per selected document, after passage selection. Query term frequencies are materialized once rather than recalculated for each candidate passage.
Vector columns require 2048 dimensions. Changing the embedding model requires a deliberate reindexing plan.
Decision, 24 November 2026 (forced by retirement, not by a comparison win): EMBEDDING_MODEL is nvidia/nemotron-3.5-embed-1b (native 2048 dimensions) and RERANK_MODEL is nvidia/nemotron-3.5-rerank-8b (the user authorised the reranker replacement on 24 November). NVIDIA retired nemotron-3-embed-1b on 23 November and llama-nemotron-rerank-vl-1b-v2 on 16 November. Search reads only vectors whose embedding_model equals the configured model, so old and new vectors never mix; partial coverage adds a keyword-only warning. `get_reranker` registers the hosted retrieval endpoint for a reranker the pinned SDK does not list. An embedding HTTP 422 (NVIDIA content-safety screening) is input-specific: the indexer halves the batch until it isolates the rejected passages, marks each with `evidence.embedding_rejected=<model>` and a keyword-only parse warning, and never resends them for that model. Each embedded or rejected sub-batch is saved at once, so a rerun resumes inside a batch. Other failures leave the index incomplete for `manage.py reembed` to resume. The retrieval comparison is in AUDIT.md.
Document embedding writes check the same passage text, section and index version used to build the request. If a reindex replaces the passages during the call, unfinished replacements keep keyword search and an incomplete semantic index status.

Literal identifier retrieval supplements lexical and dense search. Bounded candidates keep case, separators and leading zeros; plain numbers need a serial/part/tag/identifier cue or a bare-number query. Matching reads original passage text or source-record JSON, including nested values. It does not establish a canonical identity, installed asset, current revision or semantic support.
At most eight query identifiers of 128 characters are considered. Record candidates are capped at 12; document candidates at three times k. Literal candidates survive semantic reranking, with at most half the result budget reserved for them (one for k=1). Remaining slots follow the ranked candidates, so repeated model headings do not automatically consume the whole context. Returned metadata lists matched_identifiers. Selected-document scope and original citation/hash custody remain unchanged.

For an explicit multi-manual search, the keyword and literal candidate limits admit a leading match from each matching manual before taking more from the same manual. The final shortlist can replace a repeated-source passage with a match from a missing selected manual within the original result limit. This preserves conflicting evidence even when one manual contains many repeated matches.
This is a case-sensitive literal preference, not fuzzy identifier repair or exhaustive matching. Unlabelled numeric-only identifiers inside a sentence are not detected. No normalization merges punctuation or removes leading zeros. The current bounded scans need an indexed identifier representation if measured query cost or corpus size requires it.

Topic classification runs before selected-document and explicit-intent routing.
It classifies the topic and requested information. Retrieval determines whether the records contain the answer.
For a selected upload, classification receives its filename and title (200 characters each) and a 1600-character excerpt from the first eight passages. A separate selected-document task prompt admits factual questions about the upload, including missing facts, while guarding unrelated creation tasks.
This bounded context is untrusted data. It resolves document references and permits questions about that document's subject while unrelated tasks remain guarded.
Known instruction overrides have an additional deterministic guard.
Missing credentials, timeout or invalid classification produce a guarded service message.
The answer model receives source text and bounded conversation history. History is context, not evidence.
The browser sends at most six prior messages. It keeps previous questions and completed answers. It omits interrupted responses, excerpts and service messages. Scope changes start a fresh conversation.
The answer model selects exact source-span IDs for each factual point. Each span has an immutable source handle, character range and text hash. Short values and trailing qualifiers remain eligible. Spans hold at most 160 characters and end at the last sentence end in that window when there is one, otherwise at whitespace; a list number such as "2." is not a sentence end. The server copies the quote from that slice and validates it against the same passage before rendering the claim and citations.
Unknown or stale span IDs fail validation. Generated retrieval descriptions and derived asset dossiers cannot supply quotable evidence.
The response is bounded to 16 points, eight supporting spans per point and 4096 output tokens. Overviews reserve purpose, requirements and at most six topic groups. Each overview point is rewritten from only its selected passages. The prompt targets concise, complete sentences below 400 characters; the schema allows 1,200 to avoid cutting a clause at that target. Named procedures retain the larger budget. Generation defaults to a 90-second timeout. Source groups use configured pacing, generation bounds and the remaining operation deadline; known post-draft overview work is admitted together. One correction is allowed; failed generation produces labelled excerpts.
Broad summaries request concise coverage; procedures and questions about what is prohibited, allowed or required retain prerequisites, order and exceptions. A permission limited by "only when", "only if" or "unless" is stated as its own point with its condition. A question premise that the sources contradict is corrected as its own point. The draft compares each number the question states about the sources (a reading, count or entry, not a hypothetical input) with the evidence, including original pages, states the evidence value when they differ, and says so when the evidence does not show it. It also states every condition, value and "or" alternative of a requirement, and says when a source does not address a case the question names. On original pages, a requested position is stated as a direction read from the layout and numbering order. Larger exhaustive tasks can exceed the output budget and require narrower questions.
Each support-check call receives one claim and only its cited passages. It checks units, conditions, scope, identities and counts. A separate checklist reviews required facts against all retrieved evidence and selects exact span IDs. This also checks false abstentions. Both checks are fallible.
A visual support check sees the cited page image, but not the question. Its verdict must also name one difference: none, wording_only, spatial_or_direction, value_unit_or_condition or unreadable_or_missing. The server decides: a claim passes only with none and supported=true, or with wording_only (spelling, spacing, punctuation or paraphrase of a non-spatial label). A reversed, swapped or different position, order or direction always fails, even when the checker returns supported=true. Text-only support checks have no difference field and keep the strict prompt and the model's boolean. In the 23 November live run, Super VL still reversed a pin direction in an answer, and the check accepted it. The check also rejected a correct arrow answer twice. Visual direction claims are not yet reliably checked (AUDIT.md).
When the checklist uses an original image as evidence for a required fact, a checked claim must cite that original page. A page cited elsewhere still needs semantic review for the particular fact.
Required-fact parts and premises (25 November): each checklist fact lists its parts, meaning every condition, value and "or" alternative the evidence states, plus a source's silence on a case the question names. The server treats a fact as missing when any part is uncovered, even if the fact's covered flag is true. The checklist also returns premises: each number the question asserts about the sources, with status matches, contradicted or not_shown, the evidence IDs and whether the answer corrects it. The server rejects a premise whose numbers are not in the question, a contradiction with no evidence and unknown IDs. A contradicted premise that the answer does not correct is an issue, including for an empty answer. A not_shown premise is an issue only when a nonempty answer adopts it. These issues go through the same single correction. The checker itself is a fallible model.
An empty answer cannot cover a nonempty required-fact list, regardless of the checker's covered flag. Generated claim text also rejects non-rendering control characters; it is not silently stripped. Literal source quotes and original bytes remain unchanged. These server checks do not prove semantic completeness.
Verification uses at most three concurrent calls. Gemini's source-review deadline includes model-specific pacing and service-time allowances, capped by the remaining total question deadline; it no longer fixes text review at 60 seconds. Both providers now use the adaptive source-group deadline; the earlier NVIDIA 60-second bound was removed. The 16-point answer and eight-point overview limits allow at most 36 scheduled generation/review invocations across two attempts, before stricter turn/account admission. Classification and transport recovery retain separate caps. Timing and usage remain separate from generation. Checker failure produces labelled excerpts.
These checks do not prove entailment or completeness. There is no independent human judge calibration or calibrated correctness probability. Retained comparisons and source reviews are in AUDIT.md.

## Research decisions and next changes

These decisions apply [P1–P10 in the research guide](INDUSTRY_PRACTICES.md#9-research-evidence-from-scholar-and-nature).
D1–D5 guide controlled comparisons. Implemented changes and remaining targets are distinguished in the plan below.
The [book and primary-source review](INDUSTRY_PRACTICES.md#10-engineering-reading-review) refines these decisions without changing the current runtime.

| Decision | Keep as the baseline | Next change only after measurement | Basis |
|---|---|---|---|
| D1: preserve useful context | Retain originals, page references and the current passage builder. | Test grouping a procedure with its warnings and conditions, and table cells with headers, units and footnotes. Keep links to every source page when a group spans pages. Choose passage size from manual tests. | P2, P5 |
| D2: measure retrieval separately | Use the current whole-document and hybrid paths as the baseline. | Compare keyword, hybrid and graph-assisted variants on the same frozen questions. Use compact human-selected evidence to diagnose retrieval failures. The offline component harness supports this diagnostic; it is not an HTTP option. | P1, P2, P3, P10 |
| D3: check meaning and omissions | Keep schema, citation-handle and exact-quote validation. | Review claim support and required facts independently. Test a procedure-aware answer budget if the 180-word prompt omits necessary steps. Trial an automated judge only after comparison with human labels. | P3, P4, P9 |
| D4: protect identity before graph use | Keep identifier-conflict and identity-scope checks, retained source records and human review decisions. | Compare optional semantic matching with the identifier baseline on labelled clean and noisy records. Add candidate blocking only when scale requires it; measure missed true pairs as well as speed. | P6, P7, P10 |
| D5: report uncertainty honestly | Keep abstention, refusal and service-failure outcomes separate. | Repeat a prespecified difficult subset offline within a fixed budget. Report variability and correctness separately. This is not semantic entropy or a calibrated correctness probability. | P8, P9 |

### Where optimisation starts

1. Freeze a development corpus, expected facts and baseline configuration. Keep the teacher's holdout separate.
2. Inspect original pages, extracted content, retrieved passages and the final answer in that order. Fix the first failed stage.
3. Change one stage at a time. Keep the other settings and test inputs fixed; record the changed setting.
4. Accept changes using the quality criteria agreed before the comparison. Check critical errors and false abstentions separately from average scores.
5. Then compare context size, model calls, elapsed time, cost and memory. Keep an optional stage only when its measured benefit justifies its cost within the agreed budget.

Start with table and procedure fidelity, retrieval coverage, then evidence use in answers.
Use graph-assisted retrieval for cases that need relationships and test its benefit against the same questions.
The papers do not require a new framework, graph database or additional agent.
Use the [evaluation protocol](EVALUATION.md#compare-a-baseline-and-a-candidate) to record each comparison.

### Implementation plan and outcome — 28 October 2026

This pass targets a reliable shared workspace for a trusted organisation. A public multi-tenant service needs a separate identity and isolation design.
No manual-specific answers, filenames or question identifiers enter application logic.

| Order | Edit and completion check | Status |
|---|---|---|
| 1 | Process native tables independently of asset extraction; retain Docling structure, page coordinates and warnings. Test source and page boundaries. | Implemented and tested. Real table defects remain visible. |
| 2 | Version evidence and keep retrieval context separate. Require claim-linked immutable source spans, exact quotes and offsets. Reject unknown/stale references. | Implemented and tested. A fallible model support check is implemented; independent support/omission review remains necessary. |
| 3 | Add offline retrieval and human-selected-evidence diagnostics, stable source labels and coverage/ranking metrics. Retain all live comparisons. | Implemented; the existing HTTP runner remains separate. |
| 4 | Persist upload inputs/events; resume interrupted work; retain cancellation/failure; enforce one database-owned worker. | Implemented; restart, cancellation and concurrent-admission tests pass. |
| 5 | Publish the derived graph atomically; block stale asset workflows. Require an authenticated HTTPS gateway for hosted access and disable server-path import there. | Implemented; rollback, source-version, origin and access-boundary tests cover failure paths. |
| 6 | Run backend tests, frontend checks, dependency audit, gateway build, real-model questions and restore checks. Update the guides and commit only this work. | Verification recorded in AUDIT.md. |

The offline component harness is `backend/evaluate_components.py`. It does not add an oracle-evidence HTTP route.
Atlas still uses PostgreSQL full-text ranking (`ts_rank` / `ts_rank_cd`), not BM25. Whole-document context is reported separately from ranked retrieval.
The accurate-table candidate on the inspected development page produced the same defects as FAST; FAST was retained. Do not apply generated contextual retrieval, a new agent framework, caching or a new trace backend without a controlled comparison.
New vendor API adapters require the endpoint, authentication contract and representative test data. They cannot be inferred from a book.
Keep the teacher holdout separate from these repaired regression and synthetic development cases.

### Chatbot work order — 29 October 2026

Use the current stack and retain each baseline. This order starts from observed failures, not a replacement framework.

| Stage | Work and completion gate | Current state |
|---|---|---|
| Source fidelity and memory | Inspect original tables/procedures and extraction coverage. Keep every missing or corrupted fact. Compare parsers on the same pages and resource budget. | Docling parser memory patch retained; long-file OCR, merged tables and diagrams remain incomplete. |
| Exact evidence retrieval | Reproduce identifier misses and near collisions. Keep literal source values, scope and adjacent context through reranking. Then measure labelled table/procedure support. | Raw-record misses fixed; bounded literal preference added for records and long documents. Regression checks are separate from answer quality. |
| Answer meaning and freshness | Independently label required facts, prerequisites, conflicting versions and false abstentions. Review the retained HP/TI failures and calibrate any judge. | Existing source-span and fallible model checks remain. Independent calibration and full freshness acceptance are pending. |
| Model routing and monitoring | Compare a cheaper model against the current model on fixed tasks; record critical failures, calls, provider usage and latency. Route only after a measured win. | Separate settings, LangSmith and a fixed-evidence NVIDIA screening command exist. The first pilot retained a table omission, image-input rejection and endpoint timeouts. Cheap/strong routing and a complete routing/cost benchmark remain unimplemented. |
| Wider sources and scale | Add diagram-aware evidence or vendor API adapters only with representative authorised data, source permissions and a measured need. | No diagram-answering contract, new cloud parser, vendor authentication/pagination or public tenant isolation is claimed. |

Use the tools in OPERATIONS.md for the relevant stage. Exa/DeepWiki research and Ragas evaluation never become chatbot tools. No paid service, extra agent or new telemetry backend is needed for the current regression work.

### Original request: unresolved decisions and delivery gates

The original request is not complete. Regression tests and fixed-evidence model screens do not prove an industrial chatbot or a full codebase revamp.
The accepted inputs are PDF/PNG/JPEG manuals and JSON/CSV/XLSX/public-JSON records. DOCX/PPTX/HTML manuals, general vendor integrations and diagram reasoning are not accepted capabilities yet.

- **Parsing:** keep the native PDFium pass and original bytes. Compare patched Docling with page-level pdfplumber for machine-generated tables and remote PP-StructureV3 for scanned/complex pages. These are candidates, not installed replacements or measured winners. Retain page/cell/header/unit/footnote labels and peak-memory measurements. The remote-runtime choice and current free-offer limits are in OPERATIONS.md.
- **Chunking:** search units and answer context can differ. Compare bounded neighbouring passages or table/footnote groups against the existing page-bounded baseline on source-labelled cases. Keep each original passage ID and physical page; do not turn concatenated or generated text into a new supporting quote. More context must improve complete support without hiding model/version conflicts.
- **Model routing:** final chat generation now uses get_answer_model with CHAT_MODEL; topic classification and evidence checks retain get_fast_chat_model with CHAT_FAST_MODEL. CHAT_MODEL and CHAT_FAST_MODEL default to the same Super VL model. Separate settings are not a cheap/strong routing implementation. A candidate policy is deterministic record lookups where sufficient, a smaller model for supported short tasks, and a stronger model for multi-source procedures/conflicts. The current builder disables thinking for Nemotron 3 models; record that mode and compare any reasoning-mode change separately from a model change. Verify structured-output compatibility, routing mistakes, quality and latency before switching defaults. Keep topic checks and evidence validation on every route.
  A separate screening run can now wait six minutes per call and pause after completion. This does not extend the application's 90-second generation or 60-second review deadlines. A model that succeeds only after several minutes needs an explicit slow-task route, compatible request/proxy deadlines and account/model cooldown handling before promotion. The existing process-local limiter and retries do not establish NVIDIA's actual quota.
- **Images and diagrams:** the hosted model's vision capability does not mean Atlas supplies images. Add source-linked page/crop inputs, coordinate attribution and labelled visual questions before admitting this capability. Fine print, connector arrows, legends and conflicting generic text need their own cases.
- **Freshness and monitoring:** source hashes and changed-record revisions exist; authoritative document supersession does not. Add effective revision/authority decisions and conflicting/stale-record tests before promising the current answer. Keep LangSmith, but complete the retrieval/tool/stage/cost record and independent answer review; ExactMatch and a trace flag do not supply those measurements.
- **Full codebase quality:** prioritise chatbot acceptance and the two retained public-manual failures. Extend acceptance to connectors, resolution, graph, RCA and compliance with representative records before calling the entire system production-ready. Keep FastAPI, LangGraph and PostgreSQL for the current slice. Haystack, LlamaIndex and RAGFlow are reviewed alternatives, not new dependencies or evidence of a required rewrite.

The next comparison starts with the retained HP/TI failures. HP received whole-document evidence including the preparation pages, so a retrieval-only improvement cannot be credited as a fix for its omitted prerequisite. TI received partial table-related evidence but fell back after support checks; inspect the original row relationships and supplied context before choosing extraction, retrieval or generation as the first failed stage. Retain both failures and keep the teacher holdout untouched.

### Proposed routing policy — not implemented

On 31 October the user narrowed the next candidate set to AI Studio Gemini, with gemini-3.8-flash first. Other Gemini candidates must be 3.6 Flash or earlier; the selected routine-work candidates are gemini-3.6-flash and gemini-3.5-flash-lite. DeepSeek V4.1 Flash through NVIDIA NIM remains an explicitly requested comparison. This replaces the earlier Mercury/Gemma/Cohere integration priority below, which is retained as historical rationale. It does not select a runtime provider or change embeddings, reranking or parsing. The opt-in Google factory and stage ownership added later on 31 October are described below. Compare the selected profiles on frozen evidence and then the full topic/generation/checker path before promotion. Free quota must cover every check and correction, not only the visible answer.

The proposed division is Flash-Lite for scope/extraction and simple source-backed tasks, 3.6 as a balanced answer challenger, and 3.8 for demanding procedures, conflicts or visual reasoning. These are roles to validate, not implemented routes. Do not map every generation/checking call to 3.8: the supplied screenshot gives only 5 RPM and 20 RPD, while a single answer can schedule many isolated checks. A cheaper verifier needs independently labelled support and omission tests. Shared pacing, daily exhaustion, correction budgets and honest service failure must work before a runtime switch; extending a timeout alone does not solve quota.

Keep this user-selected set while resolving provider contracts. The controlled dependency update now pins core 1.7.3 and Google integration 4.4.2 with aligned LangChain, LangGraph and LangSmith versions; changing a model string alone is insufficient. Use the Developer API for AI Studio, preserve Gemini tool IDs/thought signatures across a full tool round trip, and adapt only provider-side schema constraints while keeping full server validation. The current argument-only screen does not prove that round trip. For demanding work, compare 3.8 medium/high and Flash-Lite medium separately from the retained low/minimal profiles. DeepSeek's hosted final-content path still needs diagnosis; empty final text is not a reason to substitute hidden reasoning or assume token exhaustion. OPERATIONS.md records the verified protocol/version boundaries.

Keep Super VL as the active baseline. The [model shortlist](INDUSTRY_PRACTICES.md#model-shortlist-for-atlas) keeps Flash-Lite as a scope/extraction candidate and Flash as a text/visual comparator. Their first direct-API screen exposed a false abstention, request/service failures and Flash completion times above the current generation deadline. No non-NVIDIA runtime provider or automatic route was enabled. The partial Ultra comparison also exposed a serial-identity error. These results do not support automatic promotion.

The later compatible text screen makes Cohere Command A Reasoning an integration/full-pipeline candidate. Its native schema needs adaptation while Atlas's full validation remains intact, and the procedure duration still needs review. Groq GPT-OSS 120B was fast but confused serial identity and changed a procedural condition's scope. Neither candidate is accepted as a runtime replacement from these short diagnostics. A cheap scope/tool route also needs broader guard tests before deployment.

The 30 October Azure GPT-5 Mini direct screen completed eight calls and passed six frozen automatic checks. The two failed checks involve explicitly distinguished distractor/injection text, not an observed wrong target value, but remain failures. It is another integration candidate, not a runtime route. The unused off-topic clarification text also needs guard review. See AUDIT.md; LangChain compatibility and full generation/checker behavior remain untested.

The same day's Mercury 3 instant/low screen passed all seven original text cases in each mode. Median completion was 1.201 seconds for instant and 1.612 for low; low used more completion tokens without a measured quality gain. Instant is a promising next short-text integration candidate, not an accepted route or a demonstrated reasoning/vision replacement. Its chat endpoint cannot receive images or replace embeddings. Compare full topic/generation/checker behavior and longer/conflicting procedures before promotion. The one-time free allowance, temperature floor, adapter limits and unknown remaining balance are recorded in OPERATIONS.md and AUDIT.md.

The [public-benchmark review](INDUSTRY_PRACTICES.md#12-benchmarks-for-atlas-model-selection--reviewed-30-october-2026) adds Google-hosted Gemma 4 26B A4B/31B and Cohere Command A+ as screening candidates. Their catalogue entries and public scores do not establish Atlas inference, schema or checker compatibility. Keep embeddings, reranking and parser changes separate from an answer-model comparison. Published thinking-on scores do not describe the current thinking-off NVIDIA route. No runtime routing policy changed.

The [requested NVIDIA diagnostic](INDUSTRY_PRACTICES.md#13-user-requested-nvidia-endpoints--reviewed-30-october-2026) separates five chat endpoints from Nemotron OCR v2. The direct screen uses thinking-enabled Ultra, high-effort Mistral and provider-default MiniMax/DeepSeek/GLM; those modes differ from the earlier baseline. A successful direct request establishes neither ChatNVIDIA integration nor acceptable full-answer/checker latency. Hosted OCR can avoid local inference weights, but its words and boxes still need source-linked layout/table processing and a matched parser comparison. It is not an enabled Docling replacement. See AUDIT.md for retained outcomes before choosing any integration candidate.

Topic and instruction checks still precede every route. Prefer deterministic, revision-aware record/cell lookup for exact identifiers and known table fields; preserve source labels, units and conditions. A short answer is not automatically an easy task. A cheap model must pass identifier, refusal and required-fact checks for its assigned cohort before it handles those requests.
Use explicit task needs and source metadata to propose escalation: a procedure with prerequisites, conflicting revisions, multiple supporting sources or required visual evidence. Missing retrieval evidence triggers source repair, clarification or abstention; a larger model cannot replace it. A model's confidence alone is not a routing signal. Image questions need source-linked page/crop inputs and a modality-capable model.
Any future escalation must stay within the existing one-correction and overall call/time budgets. Keep source-span, claim-support and required-fact checks on every answer route. Record requested/resolved provider and model, thinking setting, selected route/reason, evidence revision, all call usage/timing, failures and final answer mode in the existing tracing/evaluation path. LangSmith remains the inspection backend.
Enforce request/token budgets and provider cooldowns across generation and checking. Unknown reset times stay unknown; do not rotate keys or retry through models to evade them. A separately configured provider fallback would need its own quality, privacy, quota and deadline checks. LangChain's shared interface does not equalise schemas, streaming or tool/image support. In particular, Groq's documented strict-output path requires a non-streaming compatibility check; the browser can still show workflow progress before a validated final answer.

### Model roles and fallback — 13 November 2026

Decision (parent session, delegated by the user, from the two 13 November screens): the answer chain is nvidia/nemotron-3.5-super-vl-120b-a12b, then gemini-4-hydrogen on AI Studio. NVIDIA retired google/gemma-4-31b-it (HTTP 410, 24 November), so it was removed from the chain on 25 November. The fast chain (topic checks, routing, claim and completeness checks, extraction) is Super VL, then gemini-3.5-flash-lite. Flash-Lite never writes answer text: drafts, overview rewrites and the RCA and compliance narratives use the answer chain. Embeddings and reranking stay on NVIDIA with no fallback, because the 2048-dimension index would need reindexing.

Contract (`ModelChain` in llm.py; CHAT_MODEL_CHAIN and CHAT_FAST_MODEL_CHAIN replace CHAT_PROVIDER, CHAT_MODEL and CHAT_FAST_MODEL):
- The next member runs only after HTTP 404, 410, 429 or 503, a timeout or a connection error. HTTP 404 and 410 mean the model is permanently unavailable: the process skips that member until restart and emits a `model_retired` event with model, provider and status. It is never a quality outcome. If every member is retired, the call raises ModelsRetired before any request and the answer graph shows its visible unavailable answer. Startup also compares configured models with the providers' model lists (OPERATIONS.md, Routine checks). HTTP 429 also pauses that scope for the existing rolling 24-hour window (all NVIDIA models, or one Google model). Keys and accounts never change.
- Validation, evidence and other request errors return to the caller unchanged. The generate/verify/correct/fail graph and its one correction are unchanged; a correction starts again from the first available member.
- Transport retry (25 November): after HTTP 503 or a timeout, the chain retries the same model once before the next member. It waits for Retry-After when the provider sends one of at most 30 s, otherwise 1-3 s with jitter. A longer Retry-After moves straight to the next member. The retry runs only if the pause plus one more CHAT_FALLBACK_TIMEOUT_SECONDS attempt fits the operation deadline. It is admitted like any call, so it counts against the turn, minute and daily caps and gets its own ledger row. HTTP 429, 404, 410 and other 4xx are never retried. A stream is retried only before its first chunk. This is separate from the one answer correction, and the client and SDK retries stay off, so a call makes at most two attempts per model. Inside a chain the Google client's own server-error retry is off; a direct Google call keeps it. Non-final members must respond (first chunk when streaming) within CHAT_FALLBACK_TIMEOUT_SECONDS. That clock starts after limiter and ledger admission succeed and stops when the provider responds. Admission waits stay under the operation and turn deadlines; if those expire, the call fails as a budget or deadline outcome and never falls back. A stream that has started is never continued by another model.
- Text topic checks also bound the last fast member with CHAT_FALLBACK_TIMEOUT_SECONDS from dispatch. Their overall deadline is 2 × (2 × that timeout + 3 s) + 20 s, so each fast member can use its two attempts and backoff. If every member fails, the turn ends with the "topic check is unavailable" message. Topic checks with page images keep their min(120 s, CHAT_GENERATION_TIMEOUT_SECONDS) deadline on the answer chain.
- Each generation metric (drafts and overview rewrites) records answer_model, answer_provider and fallbacks. evaluate.py copies them to each case as answer_models and fallback_answer, and lists fallback-written cases in fallback_answer_cases so grading can report them separately.
- Every attempt passes its provider's limiter, durable ledger, turn caps and per-model daily cap. A member cooling after a 429 or past its daily cap is skipped while a later member remains; the last member's refusal ends the operation with the budget message. Local minute pacing and token limits still stop the operation, so they cannot spend a scarcer fallback allowance. A source group whose first-choice model is refused admits each call through its chain instead.
- Messages with original pages skip models not listed in CHAT_VISUAL_MODELS. If none remains, the call fails visibly; pages are never dropped. Super VL is listed (diagram-direction probe, `evaluation-results/workflow-20261114-fixes/vision-probe/super-vl-01.json`). gemini-4-hydrogen is listed since 25 November: the same probe, sent through the app's Gemini file block, answered PUMP-13 (`evaluation-results/remaining-fixes-20261125/vision-probe/hydrogen-png-02.json`). Its image-only PDF-page variant returned HTTP 503 and is unmeasured. A page-image turn can therefore fall back from Super VL to Hydrogen. Gemini members receive the original page bytes as an inline file part. NVIDIA members receive each page as an image_url: the original PNG/JPEG, or a derived 150 DPI PNG of a PDF page (at most 4 MP, 8 MiB total). Citations, hashes and admission stay on the original page bytes. A member that cannot carry a visual block raises before any call.
- Generation metrics in the run record carry answer_model, answer_provider and fallbacks; the chat UI shows them. Fallback and skip events are in the activity list. The ledger keeps every admitted attempt. With tracing on, each attempt span carries model and provider.

### Implemented provider boundary — 31 October 2026

Superseded on 13 November by the role chains above. CHAT_PROVIDER=nvidia remained the default. An explicit google_genai setting constructs ChatGoogleGenerativeAI for the AI Studio Developer API, using the saved GEMINI_API_KEY. The SDK update adds no autonomous agent loop or provider fallback. Model-specific thinking settings are optional. Sampling controls are omitted on Google, and automatic Google retries are disabled. Separate per-model local pacing prevents the fast and primary roles from multiplying one shared model's configured budget. Account-wide coordination and a persistent daily ledger remain absent.

Final chat generation uses the primary model with 4,096 output tokens; classification, source-local overview rewriting and support/omission checks retain the fast model. This separates stage ownership without implementing per-question difficulty routing. Defaults retain the same NVIDIA model IDs. Google receives a native grammar without maxItems, while the original full application contract remains mandatory. A shared final-text reader excludes reasoning blocks from answer and extraction parsing. The answer deadline is configurable from 1 to 360 seconds, default 90. No saved runtime provider was switched after the diagnostic.

The repaired SDK path generated the retained synthetic procedure with 3.6 Flash / 3.5 Flash-Lite in 67.621 seconds over eight calls. All ten phrase groups passed; its Ragas faithfulness was 1.0 from two same-family judge calls. This is an oracle-generation diagnostic, not a retrieval, tool-loop, blind or independent correctness result. See Audit for the serial comparison and retained service failures. Docling's CPU-only Codespace job is a manual experimental worker, not an upload endpoint. Operations owns its setup and limits.

## Runtime and design decisions

- Use one FastAPI process. A Postgres advisory lock enforces one upload worker; a separate database lock serialises graph rebuilds. Jobs, inputs and replayable events survive process restarts. Completed inputs are cleared; failed/cancelled inputs and job history are retained for 30 days.
- Keep raw evidence separate from derived graph data.
- Keep the existing LangGraph workflows. Do not add an unrestricted agent with equipment or shell tools.
- Use installed parsers. CSV uses Python's standard library; XLSX uses openpyxl without formula execution.
- Require stable record IDs for file imports. Row position is not a reliable source identity.
- Keep partial extraction and provider failures visible.
- Start the isolated Docling worker from the backend directory, including when the API starts from the repository root.

Hosted access uses a Caddy HTTPS login and internal token. Local mode accepts loopback clients only; unsafe browser requests require a configured origin. Server-path ingestion is disabled in gateway mode. Tenant isolation, document supersession authority, independent semantic-check calibration and calibrated confidence remain open work. Required-fact coverage now has an automated checklist but still needs independent acceptance.
See AUDIT.md for their effect on the supported use case.
