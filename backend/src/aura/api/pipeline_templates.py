"""Pipeline template authoring endpoints.

Clients send structured definitions; the server validates them and stores
canonical YAML. There is no filesystem endpoint and the client cannot choose
``source``.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from aura.db import get_session
from aura.schemas import (
    PipelineTemplateCreate,
    PipelineTemplateDetail,
    PipelineTemplateOut,
    PipelineTemplateUpdate,
)
from aura.services.pipeline_templates import (
    PipelineTemplatesService,
    TemplateConflictError,
    TemplateError,
)
from aura.services.skills_service import SkillsService

router = APIRouter(prefix="/api/pipeline-templates", tags=["pipeline-templates"])
service = PipelineTemplatesService()
skills = SkillsService()


def _out(view: dict[str, Any]) -> PipelineTemplateOut:
    data = {key: value for key, value in view.items() if key in PipelineTemplateOut.model_fields}
    return PipelineTemplateOut(**data)


def _detail(view: dict[str, Any]) -> PipelineTemplateDetail:
    data = {key: value for key, value in view.items() if key in PipelineTemplateDetail.model_fields}
    return PipelineTemplateDetail(**data)


@router.get("", response_model=list[PipelineTemplateOut])
async def list_templates(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[PipelineTemplateOut]:
    infos = await skills.list(session)
    enabled = {info.name for info in infos if info.enabled}
    views = await service.list(session, enabled)
    return [_out(view) for view in views]


@router.get("/{name}", response_model=PipelineTemplateDetail)
async def get_template(
    name: str,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> PipelineTemplateDetail:
    try:
        view = await service.get(session, name)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Template not found") from exc
    return _detail(view)


@router.post("", response_model=PipelineTemplateDetail, status_code=201)
async def create_template(
    payload: PipelineTemplateCreate,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> PipelineTemplateDetail:
    try:
        row = await service.create(session, payload.model_dump())
    except TemplateConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except TemplateError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _detail(await service.get(session, row.name))


@router.put("/{name}", response_model=PipelineTemplateDetail)
async def update_template(
    name: str,
    payload: PipelineTemplateUpdate,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> PipelineTemplateDetail:
    try:
        await service.get(session, name)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Template not found") from exc
    try:
        row = await service.update(session, name, payload.model_dump())
    except TemplateError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _detail(await service.get(session, row.name))
