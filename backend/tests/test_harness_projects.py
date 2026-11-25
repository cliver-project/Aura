"""Gitea-backed harness project tests.

Harness projects keep the builder working copy under ``var/bundles`` as a
clone of the project repository, so every save can be committed and the
export can pin a commit. These tests use a local bare repository in place of
Gitea.
"""

from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from aura.models import Project
from aura.services import harness_projects
from aura.services.git_workspace import GitWorkspace
from aura.services.harness_builder import HarnessBuilderService
from aura.services.settings_service import SettingsService
from aura.services.skill_packages import SkillPackagesService

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = "image-cutout-white-background"


def _git(cwd: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )
    return completed.stdout.strip()


@pytest.fixture
def remote(tmp_path: Path) -> Path:
    """A bare repository that behaves like Gitea after auto_init."""
    bare = tmp_path / "remote.git"
    _git(tmp_path, "init", "--bare", "--initial-branch=main", str(bare))
    seed = tmp_path / "seed"
    _git(tmp_path, "init", "--initial-branch=main", str(seed))
    (seed / "README.md").write_text("# seeded\n", encoding="utf-8")
    _git(seed, "add", ".")
    _git(
        seed,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.com",
        "commit",
        "-m",
        "init",
    )
    _git(seed, "remote", "add", "origin", str(bare))
    _git(seed, "push", "origin", "main")
    return bare


class FakeGitea:
    def __init__(self, clone_url: str) -> None:
        self.clone_url = clone_url
        self.created: list[str] = []
        self.deleted: list[str] = []
        self.defaults: list[tuple[str, str, str]] = []

    async def create_repo(
        self,
        name: str,
        description: str = "",
        private: bool = False,
        auto_init: bool = True,
    ) -> dict[str, Any]:
        self.created.append(name)
        return {"name": name, "clone_url": self.clone_url}

    async def set_default_branch(self, owner: str, name: str, branch: str) -> None:
        self.defaults.append((owner, name, branch))

    async def delete_repo(self, owner: str, name: str) -> None:
        self.deleted.append(name)


class FakeResult:
    def __init__(self, value: Any) -> None:
        self.value = value

    def scalar_one_or_none(self) -> Any:
        return self.value

    def scalars(self) -> FakeResult:
        return self

    def all(self) -> list[Any]:
        return self.value if isinstance(self.value, list) else []


class FakeSession:
    def __init__(self, project: Any = None) -> None:
        self.project = project
        self.added: list[Any] = []
        self.committed = False
        self.rolled_back = False

    async def execute(self, statement: Any) -> FakeResult:  # noqa: ANN001
        return FakeResult(self.project)

    def add(self, row: Any) -> None:
        self.added.append(row)

    async def commit(self) -> None:
        self.committed = True

    async def refresh(self, row: Any) -> None:
        return None

    async def rollback(self) -> None:
        self.rolled_back = True


def make_builder(tmp_path: Path) -> HarnessBuilderService:
    packages = SkillPackagesService(
        bundles_dir=REPO_ROOT / "bundles",
        private_bundles_dir=tmp_path / "private-bundles",
        knowledge_dir=REPO_ROOT / "knowledge",
        private_knowledge_dir=tmp_path / "private-knowledge",
        exports_dir=tmp_path / "exports",
    )
    return HarnessBuilderService(packages)


@pytest.fixture
def runtime(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    values = {
        "gitea_url": "http://gitea.local",
        "gitea_owner": "owner",
        "gitea_user": "owner",
        "gitea_token": "",
    }

    async def fake_effective(session: Any) -> dict[str, str]:  # noqa: ANN001
        return values

    monkeypatch.setattr(
        SettingsService, "effective_raw", staticmethod(fake_effective)
    )
    return values


async def test_create_harness_project_seeds_and_clones_the_repository(
    tmp_path: Path,
    remote: Path,
    runtime: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = FakeSession()
    builder = make_builder(tmp_path)
    client = FakeGitea(str(remote))
    monkeypatch.setattr(harness_projects, "gitea_client", lambda settings: client)

    project = await harness_projects.create_harness_project(
        session,
        name="Storefront cutout",
        slug="my-cutout",
        description="Cut products out for our storefront.",
        template=TEMPLATE,
        builder=builder,
    )

    assert project.kind == "harness"
    assert project.pipeline_template == "harness-builder"
    assert project.template == TEMPLATE
    assert project.slug == "my-cutout"
    assert project.repo_owner == "owner"
    assert session.added == [project]
    assert session.committed is True
    assert client.created == ["my-cutout"]
    assert client.defaults == [("owner", "my-cutout", "main")]

    bundle = tmp_path / "private-bundles" / "my-cutout"
    assert (bundle / ".git").is_dir()
    assert (bundle / "recipe.json").is_file()
    assert (bundle / "builder.json").is_file()

    committed = json.loads(_git(remote, "show", "main:recipe.json"))
    assert committed["name"] == "my-cutout"
    assert _git(remote, "show", "main:builder.json")


async def test_create_harness_project_can_materialize_a_builtin_template(
    tmp_path: Path,
    remote: Path,
    runtime: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = FakeSession()
    builder = make_builder(tmp_path)
    client = FakeGitea(str(remote))
    monkeypatch.setattr(harness_projects, "gitea_client", lambda settings: client)

    project = await harness_projects.create_harness_project(
        session,
        name="Image Cutout White Background",
        slug=TEMPLATE,
        description="",
        template=TEMPLATE,
        builder=builder,
    )

    assert project.slug == TEMPLATE
    assert project.kind == "harness"
    assert project.template == TEMPLATE
    assert client.created == [TEMPLATE]
    bundle = tmp_path / "private-bundles" / TEMPLATE
    assert (bundle / ".git").is_dir()
    committed = json.loads(_git(remote, "show", "main:recipe.json"))
    assert committed["name"] == TEMPLATE


async def test_create_harness_project_rejects_a_used_slug(
    tmp_path: Path,
    remote: Path,
    runtime: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = FakeSession(project=Project(name="Existing", slug="my-cutout"))
    client = FakeGitea(str(remote))
    monkeypatch.setattr(harness_projects, "gitea_client", lambda settings: client)

    with pytest.raises(ValueError):
        await harness_projects.create_harness_project(
            session,
            name="Storefront cutout",
            slug="my-cutout",
            description="",
            template=TEMPLATE,
            builder=make_builder(tmp_path),
        )

    assert client.created == []
    assert not (tmp_path / "private-bundles" / "my-cutout").exists()


async def test_sync_commits_and_pushes_builder_changes(
    tmp_path: Path,
    remote: Path,
    runtime: dict[str, str],
) -> None:
    project = Project(
        id="project-1",
        name="Storefront cutout",
        slug="my-cutout",
        description="",
        repo_owner="owner",
        repo_name="my-cutout",
        default_branch="main",
        kind="harness",
        pipeline_template="harness-builder",
        template=TEMPLATE,
        status="active",
        ragflow_dataset_ids=[],
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    session = FakeSession(project=project)
    bundle = tmp_path / "private-bundles" / "my-cutout"
    workspace = GitWorkspace(root=bundle.parent)
    await workspace.prepare(str(remote), "main", "my-cutout")
    (bundle / "notes.md").write_text("new evidence\n", encoding="utf-8")

    sha = await harness_projects.sync_harness_project(
        session,
        "my-cutout",
        "docs: record an edit",
        builder=make_builder(tmp_path),
    )

    assert sha
    assert _git(remote, "rev-parse", "main") == sha
    assert _git(remote, "show", "main:notes.md") == "new evidence"


async def test_sync_is_a_noop_without_a_harness_project(
    tmp_path: Path,
    runtime: dict[str, str],
) -> None:
    session = FakeSession(project=None)
    assert (
        await harness_projects.sync_harness_project(
            session, "my-cutout", "docs: record an edit"
        )
        is None
    )


async def test_project_view_exposes_the_repository(
    tmp_path: Path,
    runtime: dict[str, str],
) -> None:
    project = Project(
        id="project-1",
        name="Storefront cutout",
        slug="my-cutout",
        description="",
        repo_owner="owner",
        repo_name="my-cutout",
        default_branch="main",
        kind="harness",
        pipeline_template="harness-builder",
        template=TEMPLATE,
        status="active",
        ragflow_dataset_ids=[],
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    view = await harness_projects.harness_project_view(
        FakeSession(project=project), "my-cutout"
    )
    assert view == {
        "project_id": "project-1",
        "repo_url": "http://gitea.local/owner/my-cutout",
    }
    assert await harness_projects.harness_project_view(FakeSession(), "other") == {}
