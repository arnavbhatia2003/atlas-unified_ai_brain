"""Unit tests must not spend provider credit or export source text to tracing."""
import os

import pytest

# Set before test modules import Settings or LangChain. Database tests still
# use the configured Postgres connection and roll back their fixtures.
os.environ["LANGCHAIN_TRACING_V2"] = "false"
os.environ["LANGSMITH_TRACING"] = "false"
os.environ["EMBEDDINGS_ENABLED"] = "false"


@pytest.fixture(autouse=True)
def no_hosted_models(monkeypatch):
    from app.services import llm
    from langchain_nvidia_ai_endpoints import embeddings
    def disabled(*args, **kwargs):
        raise ConnectionError("Hosted models disabled in unit tests; use a live evaluation")
    monkeypatch.setattr(llm, "ChatNVIDIA", disabled)
    monkeypatch.setattr(llm, "NVIDIARerank", disabled)
    monkeypatch.setattr(embeddings, "NVIDIAEmbeddings", disabled)
