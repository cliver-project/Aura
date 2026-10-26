"""Skill package export endpoints: recipes, history, creation, and download."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from aura.db import get_session
from aura.models import ExportBundle
from aura.schemas import ExportBundleOut, ExportRecipeOut, ExportRequest
from aura.services.skill_packages import PackageError, RecipeError, SkillPackagesService

router = APIRouter(prefix="/api", tags=["exports"])
service = SkillPackagesService()

NOT_AVAILABLE = "Export bundle is not available"


def _bundle_out(row: ExportBundle) -> ExportBundleOut:
    """Build the API view from the ORM row, deriving the download URL."""
    download_url = (
        f"/api/exports/{row.id}/download"
        if row.status == "succeeded" and bool(row.path)
        else ""
    )
    return ExportBundleOut(
        id=row.id,
        name=row.name,
        version=row.version,
        status=row.status,
        sha256=row.sha256 or "",
        download_url=download_url,
        manifest=row.manifest or {},
        error=row.error,
        created_at=row.created_at,
        finished_at=row.finished_at,
    )


@router.get("/export-recipes", response_model=list[ExportRecipeOut])
async def list_export_recipes() -> list[ExportRecipeOut]:
    return [ExportRecipeOut(**view) for view in service.list_recipes()]


@router.get("/exports", response_model=list[ExportBundleOut])
async def list_exports(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[ExportBundleOut]:
    rows = (
        (
            await session.execute(
                select(ExportBundle).order_by(
                    ExportBundle.created_at.desc(), ExportBundle.id.desc()
                )
            )
        )
        .scalars()
        .all()
    )
    return [_bundle_out(row) for row in rows]


@router.post("/exports", response_model=ExportBundleOut, status_code=201)
async def create_export(
    payload: ExportRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> ExportBundleOut:
    try:
        row = await service.export(session, payload.recipe)
    except KeyError as exc:
        detail = str(exc.args[0]) if exc.args else "Recipe not found"
        raise HTTPException(status_code=404, detail=detail) from exc
    except (RecipeError, PackageError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _bundle_out(row)


@router.get("/exports/{bundle_id}/download")
async def download_export(
    bundle_id: str,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> FileResponse:
    row = await session.get(ExportBundle, bundle_id)
    if row is None or row.status != "succeeded" or not row.path:
        raise HTTPException(status_code=404, detail=NOT_AVAILABLE)
    relative = Path(row.path)
    # Reject absolute and lexically escaping paths before touching the filesystem.
    if relative.is_absolute() or ".." in relative.parts or "\x00" in row.path:
        raise HTTPException(status_code=404, detail=NOT_AVAILABLE)
    try:
        exports_dir = service.exports_dir.resolve()
        target = (exports_dir / relative).resolve()
    except (OSError, ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=404, detail=NOT_AVAILABLE) from exc
    if not target.is_relative_to(exports_dir) or not target.is_file():
        raise HTTPException(status_code=404, detail=NOT_AVAILABLE)
    return FileResponse(
        target,
        media_type="application/zip",
        filename=f"{row.name}-{row.version}.zip",
    )
