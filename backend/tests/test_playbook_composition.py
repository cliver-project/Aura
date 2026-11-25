"""Composition tests: Aura assembles the cliver-playbook rag profile."""

from __future__ import annotations

from aura.config import Settings
from aura.main import create_app


def test_settings_subclasses_the_playbook_rag_stack() -> None:
    settings = Settings(_env_file=None)
    assert settings.app_name == "Aura"
    # Aura overrides the offline-safe defaults with the local BGE stages.
    assert settings.rag.chunker == "recursive"
    assert settings.rag.embedder == "bge-m3"
    assert settings.rag.reranker == "bge-reranker-v2-m3"
    assert settings.rag.retriever == "pgvector-hybrid"
    assert settings.rag.llm == "cliver-core"
    # Aura's own defaults keep winning over the playbook defaults.
    assert settings.database_url == "postgresql+asyncpg://aura:aura@127.0.0.1:5533/aura"
    # The OAuth 2.1 agent-client surface stays off; login is enough.
    assert settings.oauth21_enabled is False


def test_cliver_settings_mirror_into_the_rag_chat_binding() -> None:
    settings = Settings(
        _env_file=None,
        cliver_model="test-model",
        cliver_base_url="https://api.example.test",
        cliver_api_key="test-key",
        cliver_protocol="openai",
    )
    binding = settings.rag.cliver_llm
    assert binding.model == "test-model"
    assert binding.base_url == "https://api.example.test"
    assert binding.api_key == "test-key"
    assert binding.protocol == "openai"


def test_rag_binding_fields_win_over_the_mirror() -> None:
    settings = Settings(
        _env_file=None,
        cliver_model="chat-model",
        rag={
            "cliver_llm": {
                "model": "rag-model",
                "base_url": "https://rag.example.test",
                "api_key": "rag-key",
            }
        },
    )
    binding = settings.rag.cliver_llm
    assert binding.model == "rag-model"
    assert binding.base_url == "https://rag.example.test"
    assert binding.api_key == "rag-key"


def test_sync_db_urls_agree_with_the_playbook_derivation() -> None:
    settings = Settings(_env_file=None)
    assert settings.sync_database_url == settings.sync_db_url
    assert settings.db_url == settings.database_url


def test_create_app_mounts_playbook_routers_before_aura_routers() -> None:
    app = create_app(startup=False)
    paths = app.openapi()["paths"]
    # Identity stack.
    assert "/api/v1/auth/login" in paths
    assert "/api/v1/admin/settings" in paths
    # RAG surface.
    assert "/api/v1/rag/stages" in paths
    assert "/api/v1/rag/documents" in paths
    # Aura's own routers stay mounted.
    assert "/api/health" in paths
    assert "/api/projects" in paths


def test_db_module_delegates_to_the_playbook_runtime() -> None:
    from sqlalchemy.ext.asyncio import AsyncSession

    from aura.db import SessionLocal, engine

    # Importing aura.main binds the runtime (module-level create_app()), so
    # the lazy proxies resolve to the shared runtime engine/factory.
    assert engine.__class__.__name__ == "_EngineProxy"
    assert hasattr(engine, "pool")
    session = SessionLocal()
    assert isinstance(session, AsyncSession)
    assert not session.in_transaction()
