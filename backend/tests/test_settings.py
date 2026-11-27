from aura.config import (
    Settings,
    clear_settings_cache,
    rebase_local_url,
    rebase_local_urls,
)


def test_defaults() -> None:
    settings = Settings(_env_file=None)
    assert settings.port_offset == 100
    assert settings.gitea_url == "http://localhost:3100"
    assert settings.gitea_user == "aura"
    assert settings.max_concurrent_runs == 3
    assert settings.default_locale == "en"
    assert settings.auto_pipeline is True
    assert settings.public_url == "http://127.0.0.1:5273"
    assert settings.frontend_port == 5273
    assert settings.database_admin_url == "http://127.0.0.1:8181"
    assert settings.database_url == "postgresql+asyncpg://aura:aura@127.0.0.1:5533/aura"


def test_local_urls_follow_custom_offset() -> None:
    settings = Settings(_env_file=None, port_offset=25)
    assert settings.gitea_url == "http://localhost:3025"
    assert settings.public_url == "http://127.0.0.1:5198"
    assert settings.database_admin_url == "http://127.0.0.1:8106"
    assert settings.database_url == "postgresql+asyncpg://aura:aura@127.0.0.1:5458/aura"


def test_local_url_rebase_preserves_path_query_and_remote_hosts() -> None:
    settings = Settings(
        _env_file=None,
        gitea_url="http://localhost:3000/gitea/",
        public_url="https://aura.example.com:5173/app?x=1#top",
    )
    assert settings.gitea_url == "http://localhost:3100/gitea/"
    assert settings.public_url == "https://aura.example.com:5173/app?x=1#top"


def test_local_url_rebase_forces_the_offset_port() -> None:
    settings = Settings(_env_file=None, gitea_url="http://127.0.0.1:3999")
    assert settings.gitea_url == "http://127.0.0.1:3100"


def test_zero_offset_keeps_classic_ports() -> None:
    settings = Settings(_env_file=None, port_offset=0)
    assert settings.gitea_url == "http://localhost:3000"
    assert settings.public_url == "http://127.0.0.1:5173"
    assert settings.database_url == "postgresql+asyncpg://aura:aura@127.0.0.1:5433/aura"


def test_rebase_local_url_handles_ipv6_and_non_urls() -> None:
    assert rebase_local_url("http://[::1]:3000/a?b=1#c", 3100) == "http://[::1]:3100/a?b=1#c"
    assert rebase_local_url("", 3100) == ""
    assert rebase_local_url("not a url", 3100) == "not a url"


def test_rebase_local_urls_ignores_remote_and_unrelated_values() -> None:
    values = {
        "gitea_url": "http://localhost:3000/",
        "public_url": "https://aura.example.com",
        "other": "x",
    }
    assert rebase_local_urls(values, 100) == {
        "gitea_url": "http://localhost:3100/",
        "public_url": "https://aura.example.com",
        "other": "x",
    }


def test_sync_database_url_switches_driver_and_preserves_password() -> None:
    settings = Settings(
        _env_file=None,
        port_offset=0,
        database_url="postgresql+asyncpg://aura:s%40cret@127.0.0.1:5433/aura",
    )
    assert settings.sync_database_url.startswith("postgresql+psycopg://aura:s%40cret@127.0.0.1:5433/aura")


def test_sync_database_url_accepts_plain_postgresql_url() -> None:
    settings = Settings(
        _env_file=None,
        database_url="postgresql://aura:secret@db.local:5432/aura",
    )
    assert settings.sync_database_url.startswith("postgresql+psycopg://aura:secret@db.local:5432/aura")


def test_environment_overrides(monkeypatch) -> None:
    monkeypatch.setenv("AURA_GITEA_URL", "http://gitea.test:3001")
    monkeypatch.setenv("AURA_MAX_CONCURRENT_RUNS", "7")
    monkeypatch.setenv("AURA_AUTO_PIPELINE", "false")
    clear_settings_cache()
    settings = Settings(_env_file=None)
    assert settings.gitea_url == "http://gitea.test:3001"
    assert settings.max_concurrent_runs == 7
    assert settings.auto_pipeline is False


def test_environment_port_offset_applies_to_local_defaults(monkeypatch) -> None:
    monkeypatch.setenv("AURA_PORT_OFFSET", "50")
    monkeypatch.delenv("AURA_GITEA_URL", raising=False)
    clear_settings_cache()
    settings = Settings(_env_file=None)
    assert settings.port_offset == 50
    assert settings.gitea_url == "http://localhost:3050"
    clear_settings_cache()


def test_shared_identity_fills_every_service_default() -> None:
    settings = Settings(_env_file=None, username="lgao", password="secret")
    assert settings.gitea_user == "lgao"
    assert settings.gitea_owner == "lgao"
    assert settings.gitea_password == "secret"
    assert settings.database_url == "postgresql+asyncpg://lgao:secret@127.0.0.1:5533/aura"


def test_explicit_service_fields_win_over_the_shared_identity() -> None:
    settings = Settings(
        _env_file=None,
        username="lgao",
        password="secret",
        database_url="postgresql+asyncpg://other:pw@db.remote.example:5432/aura",
        gitea_user="gitea-bot",
    )
    assert settings.gitea_user == "gitea-bot"
    assert settings.database_url == "postgresql+asyncpg://other:pw@db.remote.example:5432/aura"


def test_shared_identity_password_is_url_encoded_in_the_database_url() -> None:
    settings = Settings(_env_file=None, username="lgao", password="p@ss word")
    assert "p%40ss%20word" in settings.database_url
