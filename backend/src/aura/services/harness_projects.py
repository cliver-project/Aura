"""Gitea-backed harness projects.

A harness project is a ``Project`` row with ``kind="harness"``. Its repository
holds the complete harness: recipe, skill, contracts, bundled MCP server,
evals, and the builder state. The working copy under ``var/bundles/<slug>`` is
a clone of that repository, so every builder save becomes a commit and an
export can pin provenance to a commit.
"""

from __future__ import annotations

import contextlib
import shutil
import tempfile
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from aura.models import Project
from aura.services.git_workspace import GitError, GitWorkspace
from aura.services.gitea import GiteaError
from aura.services.harness_builder import HarnessBuilderService
from aura.services.projects import (
    SLUG_PATTERN,
    gitea_client,
    repo_url,
    slugify,
)
from aura.services.settings_service import SettingsService

COPY_IGNORE = shutil.ignore_patterns(".git", "__pycache__")


class HarnessProjectError(RuntimeError):
    """A harness project could not be created or synchronized."""


def _owner_and_repo(runtime: dict[str, Any], slug: str, repo: dict[str, Any]) -> str:
    return str(repo.get("name") or slug)


def _runtime_credentials(runtime: dict[str, Any]) -> tuple[str, str, str]:
    owner = str(runtime.get("gitea_owner") or runtime.get("gitea_user") or "aura")
    token = str(runtime.get("gitea_token") or "")
    username = str(runtime.get("gitea_user") or owner)
    return owner, token, username


async def create_harness_project(
    session: AsyncSession,
    *,
    name: str,
    slug: str,
    description: str,
    template: str,
    version: str = "0.1.0",
    target: dict[str, Any] | None = None,
    builder: HarnessBuilderService | None = None,
    client: Any | None = None,
) -> Project:
    """Create the Gitea repository, the harness bundle, and the project row.

    The builder bundle is cloned from the repository after the initial push,
    which is what lets later saves commit and push from the same directory.
    """
    builder = builder or HarnessBuilderService()
    runtime = await SettingsService.effective_raw(session)
    owner, token, username = _runtime_credentials(runtime)
    resolved_slug = slug.strip() or slugify(name)
    if not SLUG_PATTERN.match(resolved_slug):
        raise ValueError("Slug must use lowercase letters, digits, and hyphens.")

    existing = await session.execute(select(Project).where(Project.slug == resolved_slug))
    if existing.scalar_one_or_none() is not None:
        raise ValueError(f"Project slug already exists: {resolved_slug}")

    client = client or gitea_client(runtime)
    # Local single-user instance: repositories are public by default.
    repo = await client.create_repo(
        resolved_slug, description=description, private=False, auto_init=True
    )
    repo_name = _owner_and_repo(runtime, resolved_slug, repo)
    base_url = str(runtime.get("gitea_url") or "").rstrip("/")
    clone_url = str(repo.get("clone_url") or f"{base_url}/{owner}/{repo_name}.git")

    bundle = builder.private_bundles_dir / resolved_slug
    bundle_created = False
    seed_root = Path(tempfile.mkdtemp(prefix=f"aura-harness-{resolved_slug}-"))
    try:
        builder.create(
            name=resolved_slug,
            template=template,
            description=description or None,
            version=version,
            target=target,
            # A project may materialize a built-in recipe under its own name;
            # the private bundle then shadows the built-in recipe.
            allow_builtin_shadow=True,
        )
        bundle_created = True

        workspace = GitWorkspace(root=seed_root)
        clone = await workspace.prepare(
            clone_url,
            "main",
            f"seed-{uuid.uuid4().hex[:12]}",
            token=token,
            username=username,
        )
        shutil.copytree(bundle, clone, dirs_exist_ok=True, ignore=COPY_IGNORE)
        await workspace.commit_all(clone, "chore: initialize harness project with Aura")
        await workspace.push(clone, "main", token=token, username=username)
        await client.set_default_branch(owner, repo_name, "main")

        # Replace the unversioned staging bundle with the actual clone.
        shutil.rmtree(bundle)
        shutil.move(str(clone), str(bundle))
    except (GitError, OSError, shutil.Error) as exc:
        if bundle_created:
            shutil.rmtree(bundle, ignore_errors=True)
        with contextlib.suppress(GiteaError):
            await client.delete_repo(owner, repo_name)
        raise HarnessProjectError(
            f"Harness repository was created but seeding failed: {exc}"
        ) from exc
    except Exception:
        if bundle_created:
            shutil.rmtree(bundle, ignore_errors=True)
        with contextlib.suppress(GiteaError):
            await client.delete_repo(owner, repo_name)
        raise
    finally:
        shutil.rmtree(seed_root, ignore_errors=True)

    project = Project(
        name=name,
        slug=resolved_slug,
        description=description,
        repo_owner=owner,
        repo_name=repo_name,
        default_branch="main",
        template=template,
        kind="harness",
        pipeline_template="harness-builder",
    )
    session.add(project)
    try:
        await session.commit()
        await session.refresh(project)
    except Exception:
        await session.rollback()
        shutil.rmtree(bundle, ignore_errors=True)
        with contextlib.suppress(GiteaError):
            await client.delete_repo(owner, repo_name)
        raise
    return project


async def _harness_project(session: AsyncSession, name: str) -> Project | None:
    result = await session.execute(
        select(Project).where(Project.kind == "harness", Project.slug == name)
    )
    return result.scalar_one_or_none()


async def sync_harness_project(
    session: AsyncSession,
    name: str,
    message: str,
    *,
    builder: HarnessBuilderService | None = None,
) -> str | None:
    """Commit and push the working copy, returning the new commit or None.

    Harnesses created outside the project flow have no project row or Git
    working copy; those remain local only.
    """
    project = await _harness_project(session, name)
    if project is None:
        return None
    builder = builder or HarnessBuilderService()
    root = builder.private_bundles_dir / name
    if not (root / ".git").is_dir():
        return None

    runtime = await SettingsService.effective_raw(session)
    _, token, username = _runtime_credentials(runtime)
    workspace = GitWorkspace(root=root.parent)
    try:
        sha = await workspace.commit_all(root, message)
        if sha is None:
            return None
        await workspace.push(root, project.default_branch, token=token, username=username)
    except GitError as exc:
        raise HarnessProjectError(f"harness repository sync failed: {exc}") from exc
    return sha


async def harness_project_view(
    session: AsyncSession, name: str
) -> dict[str, Any]:
    """Return the project id and repository URL for a harness detail page."""
    project = await _harness_project(session, name)
    if project is None:
        return {}
    runtime = await SettingsService.effective_raw(session)
    return {
        "project_id": project.id,
        "repo_url": repo_url(runtime, project.repo_owner, project.repo_name),
    }


async def harness_project_map(session: AsyncSession) -> dict[str, dict[str, Any]]:
    """Map harness names to their project metadata for a list response."""
    rows = (
        await session.execute(select(Project).where(Project.kind == "harness"))
    ).scalars().all()
    if not rows:
        return {}
    runtime = await SettingsService.effective_raw(session)
    return {
        row.slug: {
            "project_id": row.id,
            "repo_url": repo_url(runtime, row.repo_owner, row.repo_name),
        }
        for row in rows
    }


__all__ = [
    "HarnessProjectError",
    "create_harness_project",
    "harness_project_map",
    "harness_project_view",
    "sync_harness_project",
]
