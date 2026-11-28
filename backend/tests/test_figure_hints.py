import asyncio
import base64
import hashlib
import json

import asyncpg
import pypdfium2 as pdfium
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import routes
from app.config import get_settings
from app.services.figure_hints import find_figure_pages, read_figure_hints, store_figure_hints


@pytest.fixture
def exported_job(tmp_path):
    source = tmp_path / 'source.pdf'
    with pdfium.PdfDocument.new() as pdf:
        for _ in range(2):
            pdf.new_page(200, 200).close()
        pdf.save(source)
    sha = hashlib.sha256(source.read_bytes()).hexdigest()
    manifest = {'source_sha256': sha, 'physical_pages': [1, 2], 'exit_code': 0, 'failure': None,
                'output_present': True, 'validation': {'errors': 0}}
    output = {'documents': [{'status': 'success', 'physical_pages': [1, 2]}], 'chunks': [
        {'page': 1, 'text': 'See Figure 7-2 for the connection.\nFigure 7-21: rear view\nFigure 7-2B'},
        {'page': 2, 'text': 'A diagram\nFig. 7-2: connector layout\nFig. 7.2: alternate orientation'},
    ]}
    (tmp_path / 'manifest.json').write_text(json.dumps(manifest))
    (tmp_path / 'document.json').write_text(json.dumps(output))
    return tmp_path, manifest, output


@pytest.mark.parametrize('fault', ['wrong_source', 'partial_job', 'foreign_page', 'missing_page', 'duplicate_page'])
def test_reject_unbound_or_incomplete_figure_artifact(exported_job, fault):
    directory, manifest, output = exported_job
    if fault == 'wrong_source':
        manifest['source_sha256'] = '0' * 64
    elif fault == 'partial_job':
        output['documents'][0]['status'] = 'partial_success'
    elif fault == 'foreign_page':
        output['chunks'][0]['page'] = 3
    elif fault == 'missing_page':
        output['chunks'].pop()
    else:
        output['documents'][0]['physical_pages'].append(2)
    (directory / 'manifest.json').write_text(json.dumps(manifest))
    (directory / 'document.json').write_text(json.dumps(output))
    with pytest.raises(ValueError):
        read_figure_hints(directory)


def test_figure_hints_are_scoped_and_keep_native_evidence(exported_job):
    directory, manifest, _ = exported_job
    sha, hints = read_figure_hints(directory)
    assert sha == manifest['source_sha256']
    assert hints[1]['figures'] == ['7-21']
    assert hints[2]['figures'] == ['7-2', '7.2']
    assert hints[2]['artifact_sha256'] == hashlib.sha256((directory / 'document.json').read_bytes()).hexdigest()

    async def run():
        conn = await asyncpg.connect(get_settings().database_url)
        transaction = conn.transaction()
        await transaction.start()
        try:
            source = (directory / 'source.pdf').read_bytes()
            native = {'raw': {}, 'chunks': [{'index': 0, 'page': 1, 'text': 'Native evidence'}]}
            doc = await conn.fetchval("insert into document_parses(system,filename,sha256,page_count,parsed) values('fixture','manual.pdf',$1,2,$2) returning id", sha, json.dumps(native))
            await conn.execute("insert into document_originals(document_id,sha256,mime,size,bytes) values($1,$2,'application/pdf',$3,$4)", doc, sha, len(source), source)
            assert not await store_figure_hints(conn, doc, '0' * 64, hints)
            assert not await store_figure_hints(conn, doc, sha, {3: hints[2]})
            assert await store_figure_hints(conn, doc, sha, {1: hints[1]})
            assert await store_figure_hints(conn, doc, sha, {2: hints[2]})
            assert await store_figure_hints(conn, doc, sha, hints)
            assert await find_figure_pages(conn, [doc], '7-2') == [{'document_id': doc, 'filename': 'manual.pdf', 'sha256': sha, 'page': 2}]
            assert await find_figure_pages(conn, [doc], '7-21') == [{'document_id': doc, 'filename': 'manual.pdf', 'sha256': sha, 'page': 1}]
            assert await find_figure_pages(conn, [doc + 1], '7-2') == []
            saved = json.loads(await conn.fetchval('select parsed from document_parses where id=$1', doc))
            assert saved == native
            assert await conn.fetchval('select count(*) from document_figure_hints where document_id=$1', doc) == 2
            await conn.execute('update document_parses set sha256=$2 where id=$1', doc, '0' * 64)
            assert await find_figure_pages(conn, [doc], '7-2') == []
        finally:
            await transaction.rollback()
            await conn.close()

    asyncio.run(run())


def test_manifest_digest_binds_same_page_parser_output(exported_job):
    directory, manifest, output = exported_job
    artifact = directory / 'document.json'
    manifest['artifact_sha256'] = hashlib.sha256(artifact.read_bytes()).hexdigest()
    (directory / 'manifest.json').write_text(json.dumps(manifest))
    assert read_figure_hints(directory)[1][2]['figures'] == ['7-2', '7.2']

    output['chunks'][1]['text'] = 'Figure 8-6: unrelated layout'
    artifact.write_text(json.dumps(output))
    with pytest.raises(ValueError, match='output hash'):
        read_figure_hints(directory)


def test_native_figure_captions_are_scoped_exact_and_current():
    async def run():
        conn = await asyncpg.connect(get_settings().database_url)
        try:
            async with conn.transaction():
                sha = '1' * 64
                doc = await conn.fetchval("insert into document_parses(system,filename,sha256,page_count,parsed) values('fixture','native.pdf',$1,5,'{}') returning id", sha)
                rows = [(1, 'See Figure 2-2 for details.', sha),
                        (2, 'Figure 2-21: different connector\nFigure 2-2B', sha),
                        (3, 'Caption follows\r\nFigure 2-2. Pin layout', sha),
                        (4, 'Figure 2-2.3: a subfigure', sha),
                        (5, 'Figure 2-2. Stale caption', '0' * 64)]
                await conn.executemany("""
                    insert into document_chunks(document_id,chunk_index,page,text,evidence)
                    values($1,$2,$2,$3,$4::jsonb)
                """, [(doc, page, text, json.dumps({'source_sha256': digest})) for page, text, digest in rows])
                expected = [{'document_id': doc, 'filename': 'native.pdf', 'sha256': sha, 'page': 3}]
                assert await find_figure_pages(conn, [doc], '2-2') == expected
                assert await find_figure_pages(conn, [doc + 1], '2-2') == []
                await conn.execute("""
                    insert into document_figure_hints(document_id,page,source_sha256,artifact_sha256,figures)
                    values($1,3,$2,$2,array['2-2'])
                """, doc, sha)
                assert await find_figure_pages(conn, [doc], '2-2') == expected
                await conn.execute('delete from document_parses where id=$1', doc)
        finally:
            await conn.close()

    asyncio.run(run())


@pytest.mark.parametrize('params', [{'figure': '7-2'}, {'figure': '7-2x', 'document_id': 1},
                                    {'figure': '7-2', 'document_id': 2**63}, {'figure': '7-2', 'document_id': list(range(1, 10))}])
def test_figure_endpoint_rejects_invalid_search_without_a_database(monkeypatch, params):
    monkeypatch.setattr(routes, 'get_pool', lambda: pytest.fail('Invalid figure search reached database'))
    app = FastAPI()
    app.include_router(routes.router)
    with TestClient(app) as client:
        assert client.get('/api/documents/figure-pages', params=params).status_code == 422
