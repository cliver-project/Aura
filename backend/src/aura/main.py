"""FastAPI application factory.

Aura composes the cliver-playbook ``rag`` profile (basic + user + rag) under
its own domain routers. The playbook runtime owns the process-wide settings
instance, engine, and session factory; Aura's routers run after the package
routers on the same app.
"""

from __future__ import annotations

from contextlib import asynccontextmanager

from cliver_playbook.app.basic import runtime
from cliver_playbook.app.basic.api.routes import ROUTERS as BASIC_ROUTERS
from cliver_playbook.app.basic.runtime_settings import settings_lifespan
from cliver_playbook.app.rag.api.routes import ROUTERS as RAG_ROUTERS
from cliver_playbook.app.user.api.routes import ROUTERS as USER_ROUTERS
from cliver_playbook.app.user.auth.oauth21 import RequestMetaMiddleware
from cliver_playbook.app.user.auth.oidc import build_provider_registry
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from aura.api import (
    agents,
    exports,
    harnesses,
    health,
    knowledge,
    mcp,
    onboarding,
    pipeline,
    pipeline_templates,
    project_pipelines,
    projects,
    requirements,
    runs,
    skills,
    ws,
)
from aura.api import settings as settings_api
from aura.config import get_settings
from aura.db import SessionLocal
from aura.migrate import ensure_current_revision
from aura.services.mcp_service import cleanup_runtime_configs
from aura.services.pipeline_templates import seed_pipeline_templates
from aura.services.seed import (
    apply_knowledge_defaults,
    reconcile_stale_runs,
    seed_default_agents,
    seed_default_mcp_servers,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # settings_lifespan overlays persisted playbook runtime settings and
    # disposes the shared engine on shutdown.
    async with settings_lifespan(app):
        async with SessionLocal() as session:
            await ensure_current_revision(session)
            cleanup_runtime_configs()
            await seed_default_mcp_servers(session)
            await seed_default_agents(session)
            await apply_knowledge_defaults(session)
            await seed_pipeline_templates(session)
            await reconcile_stale_runs(session)
        yield


def create_app(startup: bool = True) -> FastAPI:
    settings = get_settings()
    if startup:
        # Fail fast on a misconfigured identity stack, then bind the process
        # runtime exactly once (ADR-0016).
        build_provider_registry(settings)
        runtime.configure(settings)
    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        lifespan=lifespan if startup else None,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    for router in (*BASIC_ROUTERS, *USER_ROUTERS, *RAG_ROUTERS):
        app.include_router(router)
    app.add_middleware(RequestMetaMiddleware)
    app.include_router(health.router)
    app.include_router(onboarding.router)
    app.include_router(knowledge.router)
    app.include_router(settings_api.router)
    app.include_router(projects.router)
    app.include_router(project_pipelines.router)
    app.include_router(requirements.project_router)
    app.include_router(requirements.router)
    app.include_router(runs.router)
    app.include_router(skills.router)
    app.include_router(exports.router)
    app.include_router(harnesses.router)
    app.include_router(pipeline_templates.router)
    app.include_router(agents.router)
    app.include_router(mcp.router)
    app.include_router(pipeline.router)
    app.include_router(ws.router)
    return app


app = create_app()
