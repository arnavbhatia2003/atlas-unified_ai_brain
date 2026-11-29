import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from app.config import Settings


def test_unit_tests_do_not_read_developer_environment_files(monkeypatch):
    import dotenv
    def forbidden(*args, **kwargs):
        raise AssertionError("Unit settings attempted an environment-file read")
    monkeypatch.setattr(dotenv.main.DotEnv,"dict",forbidden)
    assert not dotenv.load_dotenv("unread-developer.env")
    assert Settings().model_config["env_file"] is None


def test_dimension_parses_environment_text_and_rejects_incompatible_vectors():
    assert Settings(DATABASE_URL="postgresql://local", EMBEDDING_DIM="2048", _env_file=None).embedding_dim == 2048
    with pytest.raises(ValidationError):
        Settings(DATABASE_URL="postgresql://local", EMBEDDING_DIM="1536", _env_file=None)


def test_docling_is_disabled_when_no_explicit_setting_exists(monkeypatch):
    from app.services.documents import _docling_enabled
    monkeypatch.delenv('DOCLING_ENABLED',raising=False)
    assert not _docling_enabled()


@pytest.mark.parametrize('setting',['NVIDIA_MAX_RPM','NVIDIA_BURST'])
def test_nvidia_pacing_settings_reject_nonpositive_values(setting):
    with pytest.raises(ValidationError):
        Settings(DATABASE_URL='postgresql://local',_env_file=None,**{setting:0})


@pytest.mark.parametrize('enabled',[False,True])
def test_startup_does_not_start_hosted_inference_or_local_docling(monkeypatch,enabled):
    from app import main
    from app.services import document_index,pipeline,document_jobs,documents,embeddings
    calls=[]
    monkeypatch.setattr(main,'get_settings',lambda:SimpleNamespace(embeddings_enabled=enabled))
    monkeypatch.setattr(main,'init_pool',AsyncMock())
    monkeypatch.setattr(main,'close_pool',AsyncMock())
    monkeypatch.setattr(main,'get_pool',lambda:object())
    monkeypatch.setattr(document_index,'initialize_document_index',AsyncMock())
    monkeypatch.setattr(pipeline,'initialize_source_revisions',AsyncMock())
    monkeypatch.setattr(document_jobs.registry,'initialize',AsyncMock())
    monkeypatch.setattr(document_jobs.registry,'close',AsyncMock())
    monkeypatch.setattr(documents,'close_docling_worker',AsyncMock())
    warm=AsyncMock()
    monkeypatch.setattr(documents,'warm_docling_worker',warm)
    monkeypatch.setattr(embeddings,'get_embedding_client',lambda:SimpleNamespace(embed=lambda texts:calls.append(texts)))
    async def run():
        async with main.lifespan(main.app):
            await asyncio.sleep(0.05)
    asyncio.run(run())
    assert calls==[]
    warm.assert_not_called()


@pytest.mark.parametrize('failure',['index','worker_close','parser_close'])
def test_lifespan_failure_still_closes_database_and_parser(monkeypatch,failure):
    from app import main
    from app.services import document_index,pipeline,document_jobs,documents
    failed=RuntimeError('Controlled lifecycle failure')
    monkeypatch.setattr(main,'init_pool',AsyncMock())
    close_pool=AsyncMock()
    close_parser=AsyncMock(side_effect=failed if failure=='parser_close' else None)
    monkeypatch.setattr(main,'close_pool',close_pool)
    monkeypatch.setattr(main,'get_pool',lambda:object())
    monkeypatch.setattr(document_index,'initialize_document_index',AsyncMock(side_effect=failed if failure=='index' else None))
    monkeypatch.setattr(pipeline,'initialize_source_revisions',AsyncMock())
    monkeypatch.setattr(document_jobs.registry,'initialize',AsyncMock())
    monkeypatch.setattr(document_jobs.registry,'close',AsyncMock(side_effect=failed if failure=='worker_close' else None))
    monkeypatch.setattr(documents,'close_docling_worker',close_parser)
    async def scenario():
        with pytest.raises(RuntimeError,match='Controlled lifecycle failure'):
            async with main.lifespan(main.app): pass
    asyncio.run(scenario())
    close_pool.assert_awaited_once()
    close_parser.assert_awaited_once()


def preflight_settings(**overrides):
    return Settings(DATABASE_URL='postgresql://local', _env_file=None, CHAT_MODEL_CHAIN='nvidia:super,google_genai:hydrogen',
                    CHAT_FAST_MODEL_CHAIN='nvidia:super,google_genai:lite', EMBEDDINGS_ENABLED='true',
                    EMBEDDING_MODEL='embed', RERANK_MODEL='rerank', **overrides)


def mocked_lists(monkeypatch, lists):
    from app.services import model_preflight
    calls = []
    async def listed(client, provider, settings):
        calls.append(provider)
        if isinstance(lists[provider], BaseException):
            raise lists[provider]
        return lists[provider]
    monkeypatch.setattr(model_preflight, 'fetch_catalogue', listed)
    return model_preflight, calls


def test_model_preflight_warns_about_missing_and_unlisted_models_without_blocking(monkeypatch):
    preflight, calls = mocked_lists(monkeypatch, {'nvidia': {'embed', 'rerank'}, 'google_genai': {'hydrogen', 'lite'}})
    result = asyncio.run(preflight.check_models(preflight_settings()))
    assert sorted(calls) == ['google_genai', 'nvidia'], 'One free list request per provider'
    assert result['ok'] is False and result['blocked_roles'] == [] and result['unchecked'] == {}
    assert sorted((m['role'], m['model']) for m in result['missing']) == [('answer', 'super'), ('fast', 'super')]
    assert preflight.last_result is result
    preflight, _ = mocked_lists(monkeypatch, {'nvidia': ConnectionError('offline'), 'google_genai': {'hydrogen', 'lite'}})
    result = asyncio.run(preflight.check_models(preflight_settings()))
    assert result['ok'] is False and result['missing'] == [] and result['unchecked'] == {'nvidia': 'ConnectionError'}


def test_model_preflight_unlisted_reranker_warns_without_blocking_startup(monkeypatch):
    preflight, _ = mocked_lists(monkeypatch, {'nvidia': {'super', 'embed'}, 'google_genai': {'hydrogen', 'lite'}})
    result = asyncio.run(preflight.check_models(preflight_settings()))
    assert result['blocked_roles'] == [] and result['ok'] is True and result['missing'] == []
    assert result['not_listed'] == [{'role': 'rerank', 'provider': 'nvidia', 'model': 'rerank'}]


@pytest.mark.parametrize('nvidia,google,role', [({'embed', 'rerank'}, {'lite'}, 'answer'), ({'super', 'rerank'}, {'hydrogen', 'lite'}, 'embedding')])
def test_model_preflight_stops_startup_only_when_a_whole_role_is_missing(monkeypatch, nvidia, google, role):
    preflight, _ = mocked_lists(monkeypatch, {'nvidia': nvidia, 'google_genai': google})
    with pytest.raises(preflight.ModelRoleMissing, match=role):
        asyncio.run(preflight.check_models(preflight_settings()))
    assert preflight.last_result['blocked_roles'] == [role]
