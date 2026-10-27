# System design and architecture

Status: implemented prototype, with limits listed below. Reviewed: 27 October 2026.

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
    L --> V[Citation and quote checks]
    V --> U
    W --> U
```

Chat has no web-search tool. A connector may fetch an API during sync.
Chat, embeddings and reranking use NVIDIA's hosted service.
Selected source text leaves the computer for those requests.
Optional LangSmith tracing can also export prompts, evidence and answers. It is off in the example configuration.

## Components and contracts

| Component | Code | Responsibility |
|---|---|---|
| API | backend/app/api/routes.py | Validate requests; expose uploads, imports, queries and event streams. |
| Documents | services/documents.py, document_worker.py | Extract selectable text; use isolated Docling OCR for image pages. |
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

`document_parses` retains original bytes and parsed content. `document_chunks` retains page and chunk numbers.
PDF citations use `PDF:<document ID>:p<physical page>:c<chunk index>`.
Structured source citations include the connector name and record ID.
`manual_decisions` retains review decisions. `workflow_runs` retains RCA and compliance reports.
`OKF` means this project's Markdown asset dossier convention. It is not an interoperability certification.

## Identity and graph rules

Field classification uses value patterns, field-name similarity and fixed concept weights.
These are general heuristics, not an industry-trained accuracy model.
Resolution compares candidate pairs, then forms clusters while checking contradictory identifiers and identity scope.
Human merge and separation decisions persist across rebuilds.
The current candidate comparison is quadratic. Measure it before using a large asset register.

A manual model or component type does not establish an installed asset.
Document asset extraction is optional and samples at most 24 eligible narrative passages, plus eligible tables.
Full-text document questions do not require that extraction.
Source records survive a graph rebuild. A graph rebuild can still leave incomplete enrichment after a later failure.

## Retrieval and answer checks

Short selected documents use complete text up to a 60,000-character limit.
Long documents use keyword and optional vector retrieval, with optional reranking.
An overview uses sampled sections. It is not an exhaustive document review.
Vector columns require 2048 dimensions. Changing the embedding model requires a deliberate reindexing plan.

Topic classification runs before selected-document and explicit-intent routing.
Known instruction overrides have an additional deterministic guard.
Missing credentials, timeout or invalid classification produce a guarded service message.
The answer model receives source text and bounded conversation history. History is context, not evidence.
Generated text is buffered until its schema, citation handles and supporting quotes pass checks.
One corrective attempt is allowed. Invalid output falls back to labelled excerpts.
Quote validation does not check whether every claim logically follows from the quote.

## Runtime and design decisions

- Use one FastAPI process. Jobs and ingestion locks are process-local.
- Keep raw evidence separate from derived graph data.
- Keep the existing LangGraph workflows. Do not add an unrestricted agent with equipment or shell tools.
- Use installed parsers. CSV uses Python's standard library; XLSX uses openpyxl without formula execution.
- Require stable record IDs for file imports. Row position is not a reliable source identity.
- Keep partial extraction and provider failures visible.

Public access control, durable jobs, document supersession rules, semantic claim checking and calibrated confidence remain open work.
See AUDIT.md for their effect on the supported use case.
