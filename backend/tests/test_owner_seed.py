"""Tests for the local convenience owner account seeding."""

from __future__ import annotations

import pytest

from aura.models import AppSetting
from aura.services import seed as seed_module
from aura.services.seed import seed_owner_account


class _FakeResult:
    def __init__(self, rows: list) -> None:
        self._rows = rows

    def scalar_one(self):
        row = self._rows[0]
        return row[0] if isinstance(row, tuple) else row

    def __iter__(self):
        return iter(self._rows)


class _FakeSession:
    """Session double: keyed AppSetting rows + captured execute calls."""

    def __init__(self, select_rows: list | None = None) -> None:
        self.rows: dict = {}
        self.added: list = []
        self.commits = 0
        self.select_rows = list(select_rows or [])

    async def execute(self, statement):  # noqa: ANN001
        return _FakeResult(self.select_rows)

    async def get(self, model, key):  # noqa: ANN001
        return self.rows.get(key)

    def add(self, row) -> None:  # noqa: ANN001
        self.added.append(row)
        if hasattr(row, "key"):
            self.rows[row.key] = row

    async def commit(self) -> None:
        self.commits += 1


class _FakeUser:
    def __init__(self, username: str, password_hash: str = "hash(old)") -> None:
        self.id = 7
        self.username = username
        self.password_hash = password_hash


@pytest.fixture
def owner_settings(monkeypatch):
    def configure(password: str, username: str = "") -> None:
        fake = type(
            "S",
            (),
            {"password": password, "username": username, "full_name": "Lin Gao", "email": "owner@example.test"},
        )()
        monkeypatch.setattr(seed_module, "get_settings", lambda: fake)

    return configure


async def test_seeding_is_disabled_without_a_password(owner_settings, monkeypatch) -> None:
    owner_settings("")
    called = []
    monkeypatch.setattr(
        "cliver_playbook.app.user.services.users.get_user_by_username",
        lambda session, username: called.append(username) or _async_none(),
    )
    session = _FakeSession()
    await seed_owner_account(session)
    assert called == []
    assert session.commits == 0


def _async_none():
    async def _inner():
        return None

    return _inner()


async def test_missing_account_is_created_with_admin_role(owner_settings, monkeypatch) -> None:
    owner_settings("secret-password", username="lgao")
    created: dict = {}
    monkeypatch.setattr(
        "cliver_playbook.app.user.services.users.get_user_by_username",
        lambda session, username: _async_none(),
    )

    async def fake_create(session, **kwargs):  # noqa: ANN001
        created.update(kwargs)
        return _FakeUser(kwargs["username"])

    monkeypatch.setattr(
        "cliver_playbook.app.user.services.users.create_user", fake_create
    )

    async def fake_hash(plain):  # noqa: ANN001
        return f"hashed({plain})"

    monkeypatch.setattr(
        "cliver_playbook.app.user.auth.passwords.ahash_password", fake_hash
    )

    session = _FakeSession(select_rows=[(1,)])
    await seed_owner_account(session)

    assert created["username"] == "lgao"
    assert created["password_hash"] == "hashed(secret-password)"
    assert created["role_ids"] == [1]
    assert created["must_change_password"] is False
    marker = session.rows.get("owner_account_configured")
    assert marker is not None and marker.value is True
    assert session.commits == 1


async def test_existing_account_password_is_resynced(owner_settings, monkeypatch) -> None:
    owner_settings("new-secret")
    user = _FakeUser("lgao")
    monkeypatch.setattr(
        "cliver_playbook.app.user.services.users.get_user_by_username",
        lambda session, username: _async_return(user),
    )
    recorded: dict = {}

    async def fake_set_password(session, target, password_hash):  # noqa: ANN001
        recorded["hash"] = password_hash
        target.password_hash = password_hash

    async def fake_hash(plain):  # noqa: ANN001
        return f"hashed({plain})"

    async def fake_verify(plain, stored):  # noqa: ANN001
        return False

    monkeypatch.setattr(
        "cliver_playbook.app.user.services.users.set_password", fake_set_password
    )
    monkeypatch.setattr(
        "cliver_playbook.app.user.auth.passwords.ahash_password", fake_hash
    )
    monkeypatch.setattr(
        "cliver_playbook.app.user.auth.passwords.averify_password", fake_verify
    )

    session = _FakeSession(select_rows=[(1,), (2,)])
    await seed_owner_account(session)

    assert recorded["hash"] == "hashed(new-secret)"
    assert user.password_hash == "hashed(new-secret)"
    marker = session.rows.get("owner_account_configured")
    assert marker is not None and marker.value is True


async def test_matching_password_writes_nothing(owner_settings, monkeypatch) -> None:
    owner_settings("same-secret", username="lgao")
    user = _FakeUser("lgao")
    monkeypatch.setattr(
        "cliver_playbook.app.user.services.users.get_user_by_username",
        lambda session, username: _async_return(user),
    )

    async def fake_verify(plain, stored):  # noqa: ANN001
        return True

    monkeypatch.setattr(
        "cliver_playbook.app.user.auth.passwords.averify_password", fake_verify
    )
    set_calls: list = []
    monkeypatch.setattr(
        "cliver_playbook.app.user.services.users.set_password",
        lambda *args: set_calls.append(args) or _async_none(),
    )

    session = _FakeSession(select_rows=[(1,), (2,)])
    session.rows["owner_account_configured"] = AppSetting(key="owner_account_configured", value=True)
    await seed_owner_account(session)

    assert set_calls == []
    assert session.added == []
    assert session.commits == 1  # the marker path still commits once


def _async_return(value):  # noqa: ANN001
    async def _inner():
        return value

    return _inner()
