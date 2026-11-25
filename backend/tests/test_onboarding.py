from pathlib import Path

import pytest

from aura.services.onboarding import (
    OnboardingError,
    find_key_by_path,
    find_public_keys,
    generate_ssh_key,
    key_body,
    reuse_existing_key,
    validate_email,
    validate_username,
)


def test_validate_username_normalizes_and_rejects_spaces() -> None:
    assert validate_username("LinGao") == "lingao"
    assert validate_username("lgao") == "lgao"
    with pytest.raises(OnboardingError):
        validate_username("lin gao")
    with pytest.raises(OnboardingError):
        validate_username("lin@example.com")


def test_validate_email() -> None:
    assert validate_email("aoingl@gmail.com") == "aoingl@gmail.com"
    with pytest.raises(OnboardingError):
        validate_email("not-an-email")


def test_key_body_ignores_comment() -> None:
    assert key_body("ssh-ed25519 AAAA comment here") == "ssh-ed25519 AAAA"


def test_find_public_keys(tmp_path) -> None:
    ssh_dir = tmp_path / ".ssh"
    ssh_dir.mkdir()
    (ssh_dir / "id_ed25519.pub").write_text(
        "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIExample lgao@host\n",
        encoding="utf-8",
    )
    keys = find_public_keys(tmp_path)
    assert len(keys) == 1
    assert keys[0].type == "ssh-ed25519"
    assert keys[0].comment == "lgao@host"
    assert Path(keys[0].path) == ssh_dir / "id_ed25519.pub"


def test_find_key_by_path_rejects_outside_ssh(tmp_path) -> None:
    outside = tmp_path / "outside.pub"
    outside.write_text("ssh-ed25519 AAAA test", encoding="utf-8")
    with pytest.raises(OnboardingError):
        find_key_by_path(str(outside), tmp_path)


def test_reuse_existing_key_only_for_same_account() -> None:
    assert reuse_existing_key("", "key", "a@b.c", "a@b.c") is True
    assert reuse_existing_key("", "key", "a@b.c", "other@b.c") is False
    assert reuse_existing_key("new", "key", "a@b.c", "a@b.c") is False
    assert reuse_existing_key("", "", "a@b.c", "a@b.c") is False


def test_generate_ssh_key(tmp_path) -> None:
    keys = generate_ssh_key("aoingl@gmail.com", tmp_path)
    assert len(keys) == 1
    assert (tmp_path / ".ssh" / "id_ed25519").exists()
    assert (tmp_path / ".ssh" / "id_ed25519.pub").exists()



class _OwnerFakeSession:
    """Minimal session double: keyed AppSetting rows + a commit counter."""

    def __init__(self, rows: dict | None = None) -> None:
        self.rows = dict(rows or {})
        self.added: list = []
        self.commits = 0

    async def get(self, model, key):  # noqa: ANN001, ANN202
        return self.rows.get(key)

    def add(self, row) -> None:  # noqa: ANN001, ANN202
        self.added.append(row)
        self.rows[row.key] = row

    async def commit(self) -> None:
        self.commits += 1


class _FakeUser:
    def __init__(self) -> None:
        self.id = 1
        self.password_hash = ""
        self.must_change_password = True


def test_configure_owner_account_rejects_completed_onboarding() -> None:
    import asyncio

    from aura.models import AppSetting
    from aura.services import onboarding

    session = _OwnerFakeSession({"onboarding_completed": AppSetting(key="onboarding_completed", value=True)})
    with pytest.raises(onboarding.OnboardingError) as excinfo:
        asyncio.run(onboarding.configure_owner_account(session, type("R", (), {"password": "x" * 12})()))
    assert excinfo.value.status_code == 409


def test_configure_owner_account_sets_password_and_marker(monkeypatch) -> None:
    import asyncio

    from aura.services import onboarding

    user = _FakeUser()
    monkeypatch.setattr(
        "cliver_playbook.app.user.services.users.get_user_by_username",
        lambda session, username: _async_return(user),
    )
    recorded: dict = {}

    async def fake_set_password(session, target, password_hash):  # noqa: ANN001, ANN202
        recorded["target"] = target
        recorded["hash"] = password_hash
        target.password_hash = password_hash
        target.must_change_password = False

    async def fake_hash(plain):  # noqa: ANN001, ANN202
        return f"hashed({plain})"

    monkeypatch.setattr(
        "cliver_playbook.app.user.services.users.set_password", fake_set_password
    )
    monkeypatch.setattr("cliver_playbook.app.user.auth.passwords.ahash_password", fake_hash)

    session = _OwnerFakeSession()
    request = type("R", (), {"password": "owner-secret-1"})()
    # get_status runs after the update; its DB touches are tolerant of fakes.
    monkeypatch.setattr(onboarding, "get_status", _status_stub)
    asyncio.run(onboarding.configure_owner_account(session, request))

    assert user.password_hash == "hashed(owner-secret-1)"
    assert user.must_change_password is False
    marker = session.rows.get("owner_account_configured")
    assert marker is not None and marker.value is True
    assert session.commits == 1


def _async_return(value):  # noqa: ANN001, ANN202
    async def _inner():
        return value

    return _inner()


async def _status_stub(session):  # noqa: ANN001, ANN202
    from aura.schemas import (
        OnboardingGiteaInfo,
        OnboardingGitInfo,
        OnboardingSshInfo,
        OnboardingStatus,
        OnboardingSuggested,
    )

    return OnboardingStatus(
        completed=True,
        os_user="owner",
        suggested=OnboardingSuggested(username="owner"),
        gitea=OnboardingGiteaInfo(username="owner"),
        git=OnboardingGitInfo(user_name="", user_email=""),
        ssh=OnboardingSshInfo(any_registered=True),
        missing=[],
    )
