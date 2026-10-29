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


def test_disabled_embeddings_do_not_spend_credit_at_startup(monkeypatch):
    from app import main
    work = AsyncMock()
    monkeypatch.setattr(main, "get_settings", lambda: SimpleNamespace(embeddings_enabled=False))
    monkeypatch.setattr(main.asyncio, "to_thread", work)
    asyncio.run(main._warm_embeddings())
    work.assert_not_called()
