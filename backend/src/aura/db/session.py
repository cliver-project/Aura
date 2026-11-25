"""Async engine, session factory, and the request-scoped session dependency.

The engine and session factory are owned by the playbook runtime
(``cliver_playbook.app.basic.runtime``), bound exactly once per process by
``create_app`` (ADR-0016). This module keeps Aura's historical names as lazy
delegations, so every existing ``from aura.db import SessionLocal`` call site
keeps working against the single shared engine.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from cliver_playbook.app.basic import runtime
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


class _EngineProxy:
    """Resolve the runtime engine lazily; attribute access reaches through."""

    def __getattr__(self, name: str) -> Any:
        return getattr(runtime.engine(), name)


class _SessionFactoryProxy:
    """Resolve the runtime session factory lazily on call."""

    def __call__(self, *args: Any, **kwargs: Any) -> AsyncSession:
        factory: async_sessionmaker[AsyncSession] = runtime.session_factory()
        return factory(*args, **kwargs)


engine = _EngineProxy()
SessionLocal = _SessionFactoryProxy()


async def get_session() -> AsyncIterator[AsyncSession]:
    async with SessionLocal() as session:
        yield session
