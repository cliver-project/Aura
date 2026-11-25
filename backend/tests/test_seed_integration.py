"""Opt-in database integration tests for startup seeding.

Set AURA_TEST_DATABASE_URL to a PostgreSQL admin URL to run these. They create
and drop their own scratch database and never touch the application database.
"""

from __future__ import annotations

import asyncio
import os
import uuid

import psycopg
import pytest
from sqlalchemy import select
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aura import alembic as migrations
from aura.models import AgentProfile, McpServer
from aura.services.seed import (
    seed_default_agents,
    seed_default_mcp_servers,
)

pytestmark = pytest.mark.skipif(
    not os.environ.get("AURA_TEST_DATABASE_URL"),
    reason="Set AURA_TEST_DATABASE_URL to run scratch-database seed tests",
)


def _create_scratch() -> tuple[str, str, str]:
    admin_url = make_url(os.environ["AURA_TEST_DATABASE_URL"]).set(drivername="postgresql")
    admin_dsn = admin_url.render_as_string(hide_password=False)
    database = f"aura_seed_test_{uuid.uuid4().hex[:10]}"
    test_url = admin_url.set(database=database).render_as_string(hide_password=False)
    with psycopg.connect(admin_dsn, autocommit=True) as connection:
        connection.execute(f'CREATE DATABASE "{database}"')
    migrations.upgrade("head", test_url)
    return admin_dsn, database, test_url


def _drop_scratch(admin_dsn: str, database: str) -> None:
    with psycopg.connect(admin_dsn, autocommit=True) as connection:
        connection.execute(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)')


def test_seeding_is_idempotent() -> None:
    admin_dsn, database, sync_url = _create_scratch()
    async_url = make_url(sync_url).set(drivername="postgresql+asyncpg").render_as_string(
        hide_password=False
    )
    try:

        async def scenario() -> None:
            engine = create_async_engine(async_url)
            session_factory = async_sessionmaker(engine, expire_on_commit=False)
            try:
                async with session_factory() as session:
                    await seed_default_mcp_servers(session)

                    docling = (
                        await session.execute(
                            select(McpServer).where(McpServer.name == "docling")
                        )
                    ).scalar_one()
                    assert docling.transport == "stdio"
                    assert docling.command == "uvx"

                    await seed_default_agents(session)
                    ba = (
                        await session.execute(
                            select(AgentProfile).where(AgentProfile.role_key == "ba")
                        )
                    ).scalar_one()
                    assert ba.skill_names == ["requirement-refinement"]

                    # Re-running the seeds must not duplicate rows or edits.
                    await seed_default_mcp_servers(session)
                    await seed_default_agents(session)
                    servers = (
                        await session.execute(select(McpServer))
                    ).scalars().all()
                    assert [server.name for server in servers] == ["docling"]
            finally:
                await engine.dispose()

        asyncio.run(scenario())
    finally:
        _drop_scratch(admin_dsn, database)
