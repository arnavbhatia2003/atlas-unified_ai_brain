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
