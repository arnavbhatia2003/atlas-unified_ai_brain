"""Indexed PDF passages; source bytes remain in the custody record."""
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


async def index_document_embeddings(pool, document_id):
    """Index current passages after the native text has become searchable."""
    import asyncio
    from app.config import get_settings
    from app.services.embeddings import get_embedding_client
    from app.services.persistence import _vector_literal
    settings = get_settings()
    if not settings.embeddings_enabled:
        return "disabled"
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            select chunk_index,text,section,evidence->>'index_version' as index_version
            from document_chunks where document_id=$1 and (embedding is null or embedding_model is distinct from $2)
            order by chunk_index
        """, document_id, settings.embedding_model)
    # Bound each batch; the shared provider limiter also applies to these calls.
    for start in range(0, len(rows), 50):
        batch = rows[start:start+50]
        vectors = await asyncio.to_thread(get_embedding_client().embed, [retrieval_text(r['text'], r['section']) for r in batch])
        if vectors is None or len(vectors) != len(batch):
            return "incomplete"
        if any(len(v) != 2048 or _vector_literal(v) is None for v in vectors):
            return "incomplete"
        async with pool.acquire() as conn:
            await conn.executemany("""
                update document_chunks set embedding=$3::vector,embedding_model=$4
                where document_id=$1 and chunk_index=$2 and text=$5 and section=$6
                  and evidence->>'index_version' is not distinct from $7
            """, [(document_id,r['chunk_index'],_vector_literal(v),settings.embedding_model,r['text'],r['section'],r['index_version'])
                   for r,v in zip(batch,vectors)])
    async with pool.acquire() as conn:
        missing = await conn.fetchval("""
            select exists(select 1 from document_chunks
                          where document_id=$1 and (embedding is null or embedding_model is distinct from $2))
        """, document_id, settings.embedding_model)
    return "incomplete" if missing else "ready"
