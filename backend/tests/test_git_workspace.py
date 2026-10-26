import pytest

from aura.services.git_workspace import GitError, _git, ensure_agent_excludes


async def test_git_error_does_not_include_token(tmp_path) -> None:
    with pytest.raises(GitError) as exc:
        await _git(
            tmp_path,
            "not-a-real-command",
            "http://user:secret-token@example/repo.git",
            token="secret-token",
        )
    message = str(exc.value)
    assert "secret-token" not in message
    assert "***" in message


def test_ensure_agent_excludes_adds_agent_paths(tmp_path) -> None:
    (tmp_path / ".git" / "info").mkdir(parents=True)
    exclude = tmp_path / ".git" / "info" / "exclude"
    exclude.write_text("existing\n", encoding="utf-8")
    ensure_agent_excludes(tmp_path)
    text = exclude.read_text(encoding="utf-8")
    assert "existing" in text
    assert ".claude/" in text
    assert ".mcp.json" in text
    assert ".aura/" in text


def test_ensure_agent_excludes_is_idempotent(tmp_path) -> None:
    (tmp_path / ".git" / "info").mkdir(parents=True)
    exclude = tmp_path / ".git" / "info" / "exclude"
    exclude.write_text("", encoding="utf-8")
    ensure_agent_excludes(tmp_path)
    first = exclude.read_text(encoding="utf-8")
    ensure_agent_excludes(tmp_path)
    assert exclude.read_text(encoding="utf-8") == first


async def _init_repo(path) -> None:  # noqa: ANN001
    await _git(path, "init")
    await _git(path, "config", "user.email", "test@example.com")
    await _git(path, "config", "user.name", "Test")
    (path / "report.md").write_text("v1", encoding="utf-8")
    (path / "other.md").write_text("other", encoding="utf-8")
    await _git(path, "add", ".")
    await _git(path, "commit", "-m", "initial")


async def test_commit_paths_commits_only_named_files(tmp_path) -> None:
    from aura.services.git_workspace import GitWorkspace

    await _init_repo(tmp_path)
    (tmp_path / "report.md").write_text("v2", encoding="utf-8")
    (tmp_path / "other.md").write_text("changed", encoding="utf-8")

    sha = await GitWorkspace().commit_paths(tmp_path, ["report.md"], "report")

    assert sha is not None
    _, head, _ = await _git(tmp_path, "rev-parse", "HEAD")
    assert sha == head.strip()
    _, names, _ = await _git(tmp_path, "show", "--pretty=", "--name-only", "HEAD")
    assert names.strip() == "report.md"
    _, status, _ = await _git(tmp_path, "status", "--porcelain")
    assert "other.md" in status


async def test_commit_paths_returns_none_when_unchanged(tmp_path) -> None:
    from aura.services.git_workspace import GitWorkspace

    await _init_repo(tmp_path)
    (tmp_path / "other.md").write_text("changed", encoding="utf-8")

    assert await GitWorkspace().commit_paths(tmp_path, ["report.md"], "report") is None


@pytest.mark.parametrize("bad", ["/tmp/report.md", "../report.md", "docs/../../report.md"])
async def test_commit_paths_rejects_unsafe_paths(tmp_path, bad: str) -> None:
    from aura.services.git_workspace import GitWorkspace

    await _init_repo(tmp_path)
    with pytest.raises(ValueError):
        await GitWorkspace().commit_paths(tmp_path, [bad], "report")
