"""Harness builder API: list, inspect, create, edit, and validate harnesses."""

from __future__ import annotations

from typing import Annotated, NoReturn

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from aura.db import get_session
from aura.schemas import (
    HarnessCreate,
    HarnessDetailOut,
    HarnessEvalRunOut,
    HarnessMcpOut,
    HarnessSummaryOut,
    HarnessUpdate,
    HarnessValidationOut,
)
from aura.services.harness_builder import HarnessBuilderService, HarnessError
from aura.services.harness_mcp import HarnessMcpService
from aura.services.harness_projects import (
    HarnessProjectError,
    harness_project_map,
    harness_project_view,
    sync_harness_project,
)

router = APIRouter(prefix="/api/harnesses", tags=["harnesses"])
service = HarnessBuilderService()
mcp_service = HarnessMcpService(service)


def _raise_harness_error(exc: HarnessError) -> NoReturn:
    raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


async def _sync(
    session: AsyncSession, name: str, message: str
) -> None:
    try:
        await sync_harness_project(session, name, message, builder=service)
    except HarnessProjectError as exc:
        raise HTTPException(
            status_code=502,
            detail=f"{exc} (the local harness files were saved)",
        ) from exc


async def _detail_out(session: AsyncSession, name: str) -> HarnessDetailOut:
    detail = service.detail(name)
    detail.update(await harness_project_view(session, name))
    return HarnessDetailOut(**detail)


@router.get("", response_model=list[HarnessSummaryOut])
async def list_harnesses(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[HarnessSummaryOut]:
    projects = await harness_project_map(session)
    return [
        HarnessSummaryOut(**{**view, **projects.get(str(view.get("name")), {})})
        for view in service.list_harnesses()
    ]


@router.post("", response_model=HarnessDetailOut, status_code=201)
async def create_harness(
    payload: HarnessCreate,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> HarnessDetailOut:
    try:
        service.create(
            name=payload.name,
            template=payload.template,
            description=payload.description,
            version=payload.version,
            target=payload.target,
        )
    except HarnessError as exc:
        _raise_harness_error(exc)
    return await _detail_out(session, payload.name)


@router.get("/{name}", response_model=HarnessDetailOut)
async def get_harness(
    name: str,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> HarnessDetailOut:
    try:
        return await _detail_out(session, name)
    except HarnessError as exc:
        _raise_harness_error(exc)


@router.get("/{name}/mcp", response_model=HarnessMcpOut)
async def get_harness_mcp(
    name: str,
    base_url: str | None = None,
) -> HarnessMcpOut:
    try:
        return HarnessMcpOut(**mcp_service.view(name, base_url))
    except HarnessError as exc:
        _raise_harness_error(exc)


@router.patch("/{name}", response_model=HarnessDetailOut)
async def update_harness(
    name: str,
    payload: HarnessUpdate,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> HarnessDetailOut:
    try:
        service.update(name, payload.model_dump(exclude_unset=True))
    except HarnessError as exc:
        _raise_harness_error(exc)
    await _sync(session, name, f"builder: update {name}")
    return await _detail_out(session, name)


@router.post("/{name}/validate", response_model=HarnessValidationOut)
async def validate_harness(
    name: str,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> HarnessValidationOut:
    try:
        result = service.validate(name)
    except HarnessError as exc:
        _raise_harness_error(exc)
    await _sync(session, name, f"builder: validate {name}")
    return HarnessValidationOut(**result)


@router.post("/{name}/evals", response_model=HarnessEvalRunOut)
async def run_harness_evals(
    name: str,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> HarnessEvalRunOut:
    try:
        result = service.run_evals(name)
    except HarnessError as exc:
        _raise_harness_error(exc)
    await _sync(session, name, f"builder: run evals for {name}")
    return HarnessEvalRunOut(**result)
