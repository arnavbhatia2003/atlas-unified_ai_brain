"""Unit tests must not spend provider credit or export source text to tracing."""
import os

import pytest

test_database = os.environ.get("ATLAS_TEST_DATABASE_URL", "").strip()
if not test_database:
    raise pytest.UsageError("Set ATLAS_TEST_DATABASE_URL to a dedicated test database. Tests must not inherit backend/.env's application database.")
os.environ["DATABASE_URL"] = test_database

# Set before test modules import Settings or LangChain. Database tests still
# use the configured Postgres connection and roll back their fixtures.
os.environ["LANGCHAIN_TRACING_V2"] = "false"
os.environ["LANGSMITH_TRACING"] = "false"
os.environ["EMBEDDINGS_ENABLED"] = "false"
os.environ["DOCUMENT_EXTRACTION_ENABLED"] = "false"  # Hosted page readers; extraction tests enable them with fake transports.
os.environ["PYTHON_DOTENV_DISABLED"] = "true"
os.environ["CACHE_ENABLED"] = "false"  # Cross-test reuse would hide model calls; cache tests enable it.
os.environ["CHAT_ANSWER_MODE"] = "verified"  # The suite keeps covering the strict path; test_conversation.py covers the default.
os.environ["REMOTE_PARSER_CODESPACE"] = ""  # Tests use a fake gh runner, never the user's Codespace.

from app.config import Settings

# Pydantic reads env files independently of python-dotenv's load_dotenv switch.
Settings.model_config["env_file"] = None


@pytest.fixture(autouse=True)
def no_hosted_models(monkeypatch):
    from app.services import llm
    from langchain_nvidia_ai_endpoints import embeddings
    from langchain_nvidia_ai_endpoints.reranking import NVIDIARerank
    def disabled(*args, **kwargs):
        raise ConnectionError("Hosted models disabled in unit tests; use a live evaluation")
    monkeypatch.setattr(llm, "ChatNVIDIA", disabled)
    monkeypatch.setattr(llm, "ChatGoogleGenerativeAI", disabled)
    monkeypatch.setattr(llm, "_GoogleChatModel", disabled)
    monkeypatch.setattr(llm, "NVIDIARerank", disabled)
    monkeypatch.setattr(NVIDIARerank, "__init__", disabled)
    monkeypatch.setattr(embeddings, "NVIDIAEmbeddings", disabled)
    from app.services import model_preflight
    async def no_catalogue(*args, **kwargs):
        raise ConnectionError("Provider model lists disabled in unit tests")
    monkeypatch.setattr(model_preflight, "fetch_catalogue", no_catalogue)
    monkeypatch.setattr(llm, "_retired", {})  # Retirement is process-wide; each test starts clean.
    monkeypatch.setattr(llm, "credential_rejected", {})
    monkeypatch.setattr(llm, "_RETRY_BACKOFF", (0.0, 0.0))  # The chain's retry pause; tests that measure it override this.
