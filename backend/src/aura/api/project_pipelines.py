"""Project pipeline registry endpoints."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query

from aura.schemas import ProjectPipelineOut
from aura.services.project_pipelines import (
    ProjectPipelineError,
    list_project_pipelines,
)

router = APIRouter(prefix="/api/project-pipelines", tags=["project-pipelines"])


@router.get("", response_model=list[ProjectPipelineOut])
async def index(
    kind: Annotated[str | None, Query()] = None,
) -> list[dict]:
    try:
        return list_project_pipelines(kind)
    except ProjectPipelineError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
