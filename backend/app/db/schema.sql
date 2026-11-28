-- Unified Assets Brain — schema (ONE database: Supabase Postgres + pgvector).
-- The knowledge graph is the `edges` table (traversed with recursive CTEs),
-- NOT a separate graph database. See Tech Stack steering + decision log.

create extension if not exists vector;

-- ---------------------------------------------------------------------------
-- Layer 1/2 — source systems and their raw records + discovered schema
-- ---------------------------------------------------------------------------
create table if not exists source_systems (
    id            bigserial primary key,
    name          text not null unique,          -- e.g. "SAP_PM", "ServiceNow"
    industry      text,                           -- detected industry
    connected_at  timestamptz not null default now()
);

create table if not exists source_records (
    id             bigserial primary key,
    system         text not null,
    record_id      text not null,                 -- native id within the system
    raw_json       jsonb not null,                -- untouched source payload
    semantic_text  text,                          -- text used for embedding match
    embedding      vector(2048),                  -- pgvector; EMBEDDING_MODEL (2048-dim)
    ingest_ts      timestamptz not null default now(),
    unique (system, record_id)
);
create index if not exists source_records_system_idx on source_records (system);

create table if not exists source_record_revisions (
    id bigserial primary key,
    source_record_id bigint not null references source_records(id) on delete cascade,
    raw_json jsonb not null,
    replaced_at timestamptz not null default now()
);

-- Result of schema discovery per (system, field), plus the human-validation lock.
create table if not exists discovered_fields (
    id                 bigserial primary key,
    system             text not null,
    field_name         text not null,
    detected_concept   text not null,
    role               text not null,             -- anchor|probable_anchor|descriptive|transactional|internal_id
    weight             real not null default 0,
    confidence         real not null default 0,
    cardinality_ratio  real,
    pattern_concept    text,
    semantic_concept   text,
    semantic_score     real,
    is_locked          boolean not null default false,  -- confirmed by a human
    locked_concept     text,
    locked_by          text,
    updated_at         timestamptz not null default now(),
    unique (system, field_name)
);

-- ---------------------------------------------------------------------------
-- Layer 3/4 — unified assets (canonical) + identifiers + graph projection
-- ---------------------------------------------------------------------------
create table if not exists unified_assets (
    unified_id     text primary key,              -- e.g. "ua-4521987"
    asset_name     text,
    entity_type    text not null default 'Asset',
    status         text not null default 'active',
    needs_review   boolean not null default false,
    review_reason  text not null default '',
    created_at     timestamptz not null default now()
);

-- Multi-valued identifiers (serial: typically 1; MACs/tags: N).
create table if not exists asset_identifiers (
    id             bigserial primary key,
    unified_id     text not null references unified_assets (unified_id) on delete cascade,
    concept        text not null,                 -- serial_number | mac_address | asset_tag | ...
    value          text not null,
    source_system  text,
    is_primary     boolean not null default false
);
create index if not exists asset_ident_value_idx on asset_identifiers (concept, lower(value));
create index if not exists asset_ident_asset_idx on asset_identifiers (unified_id);

-- Which raw source records were merged into a unified asset, and how.
create table if not exists asset_source_records (
    unified_id        text not null references unified_assets (unified_id) on delete cascade,
    source_record_id  bigint not null references source_records (id) on delete cascade,
    confidence        real not null,
    method            text not null,              -- anchor | embedding | manual
    primary key (unified_id, source_record_id)
);

-- Knowledge graph (a PROJECTION of the canonical model). Two layers.
create table if not exists edges (
    id            bigserial primary key,
    source_id     text not null,
    relation_type text not null,                  -- HAS_SERIAL, HAS_FAILURE, VIOLATES, ...
    target_id     text not null,
    layer         text not null check (layer in ('physical', 'operational')),
    metadata      jsonb not null default '{}'::jsonb
);
create index if not exists edges_source_idx on edges (source_id);
create index if not exists edges_target_idx on edges (target_id);
create index if not exists edges_layer_idx on edges (layer);

-- Anything a human must confirm: probable anchors, suggested merges, bridge
-- records with conflicting identifiers.
create table if not exists review_queue (
    id          bigserial primary key,
    kind        text not null,                    -- anchor_confirm | suggest_merge | bridge_conflict
    payload     jsonb not null,
    reason      text not null default '',
    status      text not null default 'open',     -- open | resolved | dismissed
    created_at  timestamptz not null default now()
);

-- ---------------------------------------------------------------------------
-- Connectors — named data sources (like IBM Maximo, SharePoint). Each connector
-- pulls records from an API endpoint OR carries an inline JSON payload. Sync is
-- incremental (only record_ids not already in source_records) and accumulative
-- (re-resolves over ALL stored source_records; never wipes other sources).
-- ---------------------------------------------------------------------------
create table if not exists connectors (
    id             bigserial primary key,
    name           text not null unique,           -- also the source_records.system
    description    text not null default '',
    kind           text not null default 'manual',  -- 'manual' (inline JSON) | 'api'
    endpoint       text,                            -- for kind='api'
    payload        jsonb,                           -- for kind='manual': list of records
    cursor         jsonb not null default '{}'::jsonb,
    status         text not null default 'idle',    -- idle | syncing | error
    last_synced_at timestamptz,
    last_result    jsonb,
    created_at     timestamptz not null default now()
);

-- ---------------------------------------------------------------------------
-- OKF bundle store — the "second brain". Each canonical asset is materialized
-- into an Open Knowledge Format concept document (human-readable markdown) that
-- is ALSO queryable by agents: `body` is embedded (pgvector) and full-text
-- indexed (tsv). Standalone (not FK'd to unified_assets, which is rebuilt every
-- ingest) so bundles persist; the materializer upserts current assets and prunes
-- orphans, re-embedding only when the body actually changed (body_hash).
-- ---------------------------------------------------------------------------
create table if not exists okf_documents (
    unified_id  text primary key,
    title       text,
    summary     text,                     -- one-line description for triage
    body        text not null default '', -- consolidated readable knowledge (searched)
    markdown    text not null default '', -- full OKF concept document
    body_hash   text,
    embedding   vector(2048),
    tsv         tsvector,
    updated_at  timestamptz not null default now()
);
create index if not exists okf_docs_tsv_idx on okf_documents using gin (tsv);

-- ---------------------------------------------------------------------------
-- Document parses (Docling) — the DURABLE chain-of-custody record for every
-- ingested PDF. The full structured parse (sections, tables, narrative chunks,
-- and Docling's raw export) is stored VERBATIM the moment parsing succeeds,
-- BEFORE any extraction/resolution runs. If post-parse processing fails, the
-- parse is recoverable from here and re-runnable — the source is never lost.
--   status: parsed  (durably saved, not yet turned into records)
--         | processed (records emitted + resolved into the corpus)
--         | error    (post-save processing failed; parse retained for retry)
-- Dedupe is by sha256 (re-uploading the identical file is a no-op).
-- ---------------------------------------------------------------------------
create table if not exists document_parses (
    id            bigserial primary key,
    system        text not null,                 -- connector name (one per doc)
    filename      text not null,
    sha256        text not null unique,          -- content hash (dedupe)
    doc_type      text,                          -- inferred document type (editable)
    parser        text,                          -- docling | docling-md
    page_count    int not null default 0,
    title         text,
    parsed        jsonb not null,                -- full ParsedDocument (durable)
    status        text not null default 'parsed',
    error         text,
    parsed_at     timestamptz not null default now(),
    processed_at  timestamptz
);
create index if not exists document_parses_system_idx on document_parses (system);
create index if not exists document_parses_status_idx on document_parses (status);

-- Uploaded bytes (D-12), outside the parse JSON so list and status queries stay small.
create table if not exists document_originals (
    document_id bigint primary key references document_parses(id) on delete cascade,
    sha256 text not null, mime text not null, size bigint not null, bytes bytea not null
);

create table if not exists document_figure_hints (
    document_id bigint not null references document_parses(id) on delete cascade,
    page int not null check (page between 1 and 1000),
    source_sha256 text not null,
    artifact_sha256 text not null,
    figures text[] not null,
    primary key (document_id, page)
);

create table if not exists document_chunks (
    document_id bigint not null references document_parses(id) on delete cascade,
    chunk_index int not null,
    page int,
    section text not null default '',
    text text not null,
    tsv tsvector generated always as (to_tsvector('english', text) || to_tsvector('simple', text)) stored,
    primary key (document_id, chunk_index)
);
create index if not exists document_chunks_tsv_idx on document_chunks using gin(tsv);
alter table document_chunks add column if not exists embedding vector(2048);
alter table document_chunks add column if not exists embedding_model text;
alter table document_chunks add column if not exists evidence jsonb not null default '{}';

-- ---------------------------------------------------------------------------
-- Document extraction cache — the generic information-extraction output for one
-- parsed PDF (asset/event "mention" records derived from tables + narrative
-- chunks). Cached by content hash so reprocessing a document never re-calls the
-- LLM (respects the NIM rate budget). See app/services/doc_extract.py.
-- ---------------------------------------------------------------------------
create table if not exists doc_extractions (
    sha256     text primary key,
    doc_type   text,
    records    jsonb not null default '[]'::jsonb,
    created_at timestamptz not null default now()
);
-- WP-17: one asset-mention reading per passage text and prompt/model version; a resumed extraction run reuses it.
create table if not exists asset_mentions (
    chunk_sha256 text not null, version text not null, mentions jsonb not null,
    created_at timestamptz not null default now(), primary key (chunk_sha256, version)
);

-- ---------------------------------------------------------------------------
-- Operational extraction cache — the structured event extracted from one
-- operational source record (work order / incident / inspection / rule). Cached
-- by record_id so re-resolution re-links edges to the current asset id WITHOUT
-- re-calling the LLM. See app/workflows/extract_ops.py.
-- ---------------------------------------------------------------------------
create table if not exists operational_extractions (
    record_id  text primary key,
    payload    jsonb not null,
    created_at timestamptz not null default now()
);

-- ---------------------------------------------------------------------------
-- Workflow run history — every RCA / Compliance run is persisted so users can
-- reopen past analyses. The full grounded result is stored verbatim (jsonb); a
-- short summary + posture are denormalized for fast list rendering.
-- ---------------------------------------------------------------------------
create table if not exists workflow_runs (
    id          bigserial primary key,
    kind        text not null check (kind in ('rca', 'compliance')),
    question    text not null default '',
    asset       text,
    rule        text,
    summary     text not null default '',
    posture     text,                              -- compliance only
    resolved    boolean not null default false,
    result      jsonb not null,                    -- full grounded result payload
    created_at  timestamptz not null default now()
);
create index if not exists workflow_runs_kind_idx on workflow_runs (kind, created_at desc);

-- ---------------------------------------------------------------------------
-- Manual resolution decisions — a human's accept/keep-separate calls from the
-- review queue. Applied on every re-resolution so decisions are durable:
--   'merge'    -> force these two records into one asset
--   'separate' -> never merge these two records
-- ---------------------------------------------------------------------------
create table if not exists manual_decisions (
    id         bigserial primary key,
    kind       text not null check (kind in ('merge', 'separate')),
    record_a   text not null,
    record_b   text not null,
    note       text not null default '',
    created_at timestamptz not null default now(),
    unique (kind, record_a, record_b)
);

-- Durable document queue and replayable events.
create table if not exists graph_publication (
    id smallint primary key check(id=1), source_sha256 text not null,
    published_at timestamptz not null default now()
);

-- Run queue (WP-03): the upload queue renamed in place, with ingest and answer lanes.
do $$ begin
    if to_regclass('document_jobs') is not null and to_regclass('runs') is null then
        alter table document_jobs rename to runs;
    end if;
    if to_regclass('document_job_events') is not null and to_regclass('run_events') is null then
        alter table document_job_events rename to run_events;
    end if;
end $$;
create table if not exists runs (
    id text primary key, kind text not null, label text not null, status text not null,
    inputs jsonb, extract_assets boolean not null default false, force boolean not null default false,
    attempts integer not null default 0,
    started_at timestamptz not null default now(), finished_at timestamptz
);
alter table runs add column if not exists attempts integer not null default 0;
alter table runs add column if not exists lane text not null default 'ingest' check(lane in ('ingest','answer'));
alter table runs add column if not exists conversation_id text;
alter table runs add column if not exists request jsonb;
alter table runs add column if not exists result jsonb;
alter table runs add column if not exists stage text;
alter table runs add column if not exists progress jsonb;
alter table runs add column if not exists resume_at timestamptz;
alter table runs add column if not exists wait_reason text;
alter table runs add column if not exists pause_requested boolean not null default false;
alter table runs add column if not exists cancel_requested boolean not null default false;
alter table runs add column if not exists parent_id text;
alter table runs add column if not exists idempotency_key text unique;
alter table runs add column if not exists waiting_since timestamptz;
do $$ begin
    if not exists(select 1 from pg_constraint where conname='runs_status_check' and conrelid='runs'::regclass) then
        alter table runs drop constraint if exists document_jobs_status_check;
        alter table runs add constraint runs_status_check check(status in ('queued','running','waiting','paused','done','error','cancelled'));
    end if;
end $$;
drop index if exists document_jobs_one_active;
create index if not exists runs_lane_status on runs(lane,status,started_at);
update runs set kind='document_ingest' where kind in ('upload','path');
update runs set kind='document_reprocess' where kind='reprocess';
create table if not exists run_events (
    id bigserial primary key, job_id text not null references runs(id) on delete cascade,
    event jsonb not null
);
create index if not exists document_job_events_job on run_events(job_id,id);
create table if not exists run_items (
    run_id text not null references runs(id) on delete cascade, item_key text not null, document_id bigint,
    stage text, cursor jsonb, status text not null, attempts integer not null default 0, error_class text,
    updated_at timestamptz not null default now(), primary key(run_id,item_key)
);

-- Conversations (WP-04): chat history is server-side; each turn links to its chat_turn run.
create table if not exists conversations (
    id uuid primary key default gen_random_uuid(), title text not null default '', scope jsonb,
    created_at timestamptz not null default now(), updated_at timestamptz not null default now(),
    archived boolean not null default false
);
create table if not exists conversation_turns (
    id bigserial primary key, conversation_id uuid not null references conversations(id) on delete cascade,
    role text not null check(role in ('user','assistant')), content text not null, run_id text, result jsonb,
    created_at timestamptz not null default now()
);
create index if not exists conversation_turns_conversation on conversation_turns(conversation_id,id);
-- LangGraph checkpoint tables are created by manage.py upgrade (PostgresSaver.setup), not by this file.

-- Reservations survive failures/restarts. No prompts, credentials or source bytes.
create table if not exists chat_model_attempts (
    id bigserial primary key, run_id text not null, model text not null,
    started_at timestamptz not null default now(), finished_at timestamptz,
    status text not null default 'reserved' check(status in ('reserved','succeeded','failed','cancelled')),
    reserved_tokens bigint not null check(reserved_tokens>=0), actual_tokens bigint check(actual_tokens>=0),
    provider_status integer, pending boolean not null default false,
    provider text not null default 'google_genai', kind text not null default 'chat',
    provider_retry_after double precision
);
-- Old reservations may already have been sent; keep their conservative accounting.
alter table chat_model_attempts add column if not exists pending boolean not null default false;
alter table chat_model_attempts add column if not exists provider text not null default 'google_genai';
alter table chat_model_attempts add column if not exists kind text not null default 'chat';
alter table chat_model_attempts add column if not exists provider_retry_after double precision;
-- Per-document upload stage budgets (WP-07): the stage and document a retained reservation belongs to.
alter table chat_model_attempts add column if not exists item text;
create index if not exists chat_model_attempts_model_time on chat_model_attempts(model,started_at);
create index if not exists chat_model_attempts_provider_time on chat_model_attempts(provider,started_at);

-- Stage timeline: one start row and one end row (meta.start_id) per stage. No prompts, sources or provider text.
create table if not exists run_stages (
    id bigserial primary key, run_id text not null, kind text not null, stage text not null, item text,
    status text not null check(status in ('started','succeeded','failed','skipped','cached','waiting')),
    error_class text, started_at timestamptz not null, ended_at timestamptz, duration_ms bigint,
    calls integer, tokens bigint, cache_hit boolean not null default false, meta jsonb not null default '{}'::jsonb
);
create index if not exists run_stages_run on run_stages(run_id);

-- One machine reading per page image, extractor, version and settings (D-05, WP-09); reprocessing reuses it.
create table if not exists page_extractions (
    id bigserial primary key, document_id bigint references document_parses(id) on delete set null, page int not null,
    page_image_sha256 text not null, extractor text not null, model text not null, version text not null,
    settings_hash text not null, text text not null, layout jsonb not null default '[]'::jsonb,
    tables jsonb not null default '[]'::jsonb, confidence double precision, warnings jsonb not null default '[]'::jsonb,
    created_at timestamptz not null default now(),
    unique (page_image_sha256, extractor, version, settings_hash)
);
create index if not exists run_stages_stage_time on run_stages(stage,started_at);

-- D-07 (WP-11): approximate vector search. A query must order by the same halfvec expression to use these indexes.
-- An installation with data builds them first with `manage.py vector-index` (CONCURRENTLY, after a backup).
create index if not exists document_chunks_embedding_hnsw on document_chunks using hnsw ((embedding::halfvec(2048)) halfvec_cosine_ops);
create index if not exists source_records_embedding_hnsw on source_records using hnsw ((embedding::halfvec(2048)) halfvec_cosine_ops);
create index if not exists okf_documents_embedding_hnsw on okf_documents using hnsw ((embedding::halfvec(2048)) halfvec_cosine_ops);

-- D-08 (WP-14): exact-key caches of successful results. Keys carry revisions, models, prompts and settings.
create table if not exists cache_entries (
    namespace text not null, key_hash text not null, value jsonb, bytes bytea,
    created_at timestamptz not null default now(), expires_at timestamptz not null,
    hits bigint not null default 0, last_hit_at timestamptz, meta jsonb not null default '{}'::jsonb,
    primary key (namespace, key_hash)
);
