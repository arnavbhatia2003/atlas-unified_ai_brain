"""Indexed PDF passages; uploaded bytes live in document_originals."""
import json

from .evidence import chunk_metadata, retrieval_text

INDEX_SQL = """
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
create table if not exists document_originals (
    document_id bigint primary key references document_parses(id) on delete cascade,
    sha256 text not null, mime text not null, size bigint not null, bytes bytea not null
);
"""


async def initialize_document_index(pool):
    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute(INDEX_SQL)
            # Backfill existing uploads without changing their source or asset records.
            await conn.execute("""
                insert into document_chunks(document_id, chunk_index, page, section, text)
                select d.id, (c->>'index')::int, (c->>'page')::int, coalesce(c->>'section',''), c->>'text'
                from document_parses d cross join lateral jsonb_array_elements(d.parsed->'chunks') c
                where length(c->>'text') > 0
                on conflict do nothing
            """)
            await conn.execute("""
                insert into connectors(name,description,kind,status)
                select distinct system,'Document (PDF)','document','idle' from document_parses
                on conflict(name) do nothing
            """)
            await conn.execute("""
                update document_chunks c set evidence=jsonb_build_object(
                    'source_sha256',d.sha256, 'parser',d.parser, 'parser_version','legacy',
                    'index_version','legacy:'||d.sha256,
                    'text_sha256',encode(sha256(convert_to(c.text,'UTF8')),'hex'),
                    'retrieval_context',c.section)
                from document_parses d where c.document_id=d.id and c.evidence='{}'::jsonb
            """)


async def replace_document_chunks(conn, document_id, parsed):
    await conn.execute("delete from document_chunks where document_id=$1", document_id)
    await conn.executemany(
        "insert into document_chunks(document_id,chunk_index,page,section,text,evidence) values($1,$2,$3,$4,$5,$6::jsonb)",
        [(document_id, c.index, c.page, c.section, c.text, json.dumps(chunk_metadata(parsed, c))) for c in parsed.chunks if c.text.strip()],
    )


# Passages still needing a vector from $2; a passage the provider rejected for $2 stays keyword-only.
STALE_EMBEDDING = "(embedding is null or embedding_model is distinct from $2) and evidence->>'embedding_rejected' is distinct from $2"
REJECTION_WARNING = "Semantic index: "


async def _wait_for_embeddings(pool, document_id, record, model, reason, *, refused):
    """In a durable run, HTTP 429/503, a timeout or a budget refusal suspends the run; saved batches are kept."""
    from datetime import datetime, timedelta, timezone
    from app.services.chat_budget import capacity_resume_at
    from app.services.document_jobs import RunWaiting
    async with pool.acquire() as conn:
        await record(conn, "incomplete")
    kind, resume_at = await capacity_resume_at([('nvidia', model)])
    if kind != 'known':
        # A refused budget has no known reset (polled, failing after 6 h); a transient outage retries in a minute.
        resume_at = None if refused else datetime.now(timezone.utc) + timedelta(seconds=60)
    raise RunWaiting(resume_at, f'Semantic indexing paused ({reason}); saved passages remain searchable by keyword')


async def index_document_embeddings(pool, document_id, progress=None):
    """Index current passages after the native text has become searchable.

    Returns ready, ready_except_rejected (some passages rejected by the provider, recorded
    in evidence and parse_warnings) or incomplete (a service failure; rerun to resume).
    Inside a waiting-enabled budget a failure raises RunWaiting instead. progress(embedded, total) follows each batch.
    """
    import asyncio
    from app.config import get_settings
    from app.services.embeddings import EmbeddingRejected, get_embedding_client
    from app.services.persistence import _vector_literal
    settings = get_settings()
    if not settings.embeddings_enabled:
        return "disabled"
    model = settings.embedding_model
    async with pool.acquire() as conn:
        rows = await conn.fetch(f"""
            select chunk_index,text,section,evidence->>'index_version' as index_version
            from document_chunks where document_id=$1 and {STALE_EMBEDDING}
            order by chunk_index
        """, document_id, model)

    async def embed(batch, known_rejected=False):
        """Save each embedded or rejected sub-batch at once, so a rerun resumes inside a batch.
        Returns False after a service failure, else whether any passage was rejected. Halve rejected batches to isolate the input."""
        if not known_rejected:
            try:
                vectors = await asyncio.to_thread(get_embedding_client().embed, [retrieval_text(r['text'], r['section']) for r in batch])
            except EmbeddingRejected:
                known_rejected = True
            else:
                if vectors is None or len(vectors) != len(batch) or any(len(v) != 2048 or _vector_literal(v) is None for v in vectors):
                    return False
                await save(list(zip(batch, vectors)))
                return "embedded"
        if len(batch) == 1:
            await save([(batch[0], None)])
            return "rejected"
        left = await embed(batch[:len(batch)//2])
        if not left:
            return False
        # When the left half embedded fully, the rejected input is in the right half: split it without resending it whole.
        return await embed(batch[len(batch)//2:], known_rejected=left == "embedded") and "rejected"

    async def save(results):
        async with pool.acquire() as conn:
            await conn.executemany("""
                update document_chunks set embedding=$3::vector,embedding_model=$4
                where document_id=$1 and chunk_index=$2 and text=$5 and section=$6
                  and evidence->>'index_version' is not distinct from $7
            """, [(document_id,r['chunk_index'],_vector_literal(v),model,r['text'],r['section'],r['index_version'])
                   for r,v in results if v is not None])
            await conn.executemany("""
                update document_chunks set evidence=evidence||jsonb_build_object('embedding_rejected',$3::text)
                where document_id=$1 and chunk_index=$2 and text=$4 and section=$5
                  and evidence->>'index_version' is not distinct from $6
            """, [(document_id,r['chunk_index'],model,r['text'],r['section'],r['index_version']) for r,v in results if v is None])

    async def record(conn, status):
        # Keep the stored label current after `manage.py reembed`, not only after an upload.
        await conn.execute("""update document_parses set parsed=jsonb_set(parsed,'{raw,semantic_index}',to_jsonb($2::text))
            where id=$1 and parsed ? 'raw' and parsed->'raw'->>'semantic_index' is distinct from $2""", document_id, status, timeout=60)
        return status
    # Bound each batch; the shared provider limiter also applies to these calls.
    from app.services.chat_budget import ChatBudgetExceeded, waiting_enabled
    from app.services.document_jobs import RunWaiting
    from app.services.telemetry import stage
    for start in range(0, len(rows), 50):
        async with stage(None, 'upload', 'embed', f'{document_id}:{start}') as timeline:
            try:
                embedded = await embed(rows[start:start+50])
            except (ChatBudgetExceeded, RunWaiting) as error:
                if isinstance(error, RunWaiting) and 'budget' not in str(getattr(error, 'reason', error)):
                    raise  # A rate-limit wait resumes by itself; only a spent budget never resets.
                if not waiting_enabled():
                    raise
                # A spent budget never resets for this upload, so waiting would block the ingest lane for hours.
                # Finish keyword-only; Reprocess retries the semantic index.
                timeline.update(status='failed', error_class='budget_exhausted')
                async with pool.acquire() as conn:
                    return await record(conn, "incomplete")
            if not embedded:
                timeline.update(status='failed', error_class='provider_unavailable')
                if waiting_enabled():
                    await _wait_for_embeddings(pool, document_id, record, model, 'the embedding service failed or timed out', refused=False)
        if not embedded:
            async with pool.acquire() as conn:
                return await record(conn, "incomplete")
        if progress:
            async with pool.acquire() as conn:
                covered = await conn.fetchrow("""select count(*) filter (where embedding is not null and embedding_model=$2) as embedded,
                    count(*) as total from document_chunks where document_id=$1""", document_id, model)
            await progress(covered['embedded'], covered['total'])
    async with pool.acquire() as conn:
        async with conn.transaction():
            missing = await conn.fetchval(f"select exists(select 1 from document_chunks where document_id=$1 and {STALE_EMBEDDING})", document_id, model)
            pages = await conn.fetch("""select page, count(*) as n from document_chunks
                where document_id=$1 and evidence->>'embedding_rejected'=$2 group by page order by page""", document_id, model)
            warning = (f"{REJECTION_WARNING}{sum(p['n'] for p in pages)} passage(s) on page(s) {', '.join(str(p['page']) for p in pages)} "
                       f"were rejected by the embedding provider (HTTP 422, {model}); they are searchable by keyword only") if pages else None
            # Replace any earlier rejection warning so reruns do not accumulate duplicates.
            await conn.execute("""
                update document_parses set parsed=jsonb_set(parsed,'{raw,parse_warnings}',
                    coalesce((select jsonb_agg(w) from jsonb_array_elements(coalesce(parsed->'raw'->'parse_warnings','[]')) w
                              where left(w#>>'{}',length($3))<>$3),'[]'::jsonb) || coalesce(to_jsonb($2::text),'[]'::jsonb))
                where id=$1 and parsed ? 'raw' and ($2::text is not null or exists(
                    select 1 from jsonb_array_elements(coalesce(parsed->'raw'->'parse_warnings','[]')) w where left(w#>>'{}',length($3))=$3))
            """, document_id, warning, REJECTION_WARNING, timeout=60)  # Large parse records exceed the pool's 10 s default.
            return await record(conn, "incomplete" if missing else "ready_except_rejected" if pages else "ready")
