"""Application settings.

Aura composes the cliver-playbook ``rag`` profile: this Settings subclasses
the rag package's Settings (user -> basic underneath), so the playbook
identity and RAG blocks are configured through the same instance the process
runtime binds. Aura's own fields keep the ``AURA_`` environment prefix and
the repository-root ``.env``; playbook fields accept the same prefix with
``__`` nesting (e.g. ``AURA_RAG__CHUNKER``).

Precedence is environment > .env > database overrides > defaults. The database
layer is applied by SettingsService; this module owns the environment-backed
baseline every other layer is merged over.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit, urlunsplit

from cliver_playbook.app.rag.settings import RagSettings
from cliver_playbook.app.rag.settings import Settings as PlaybookSettings
from pydantic import Field, model_validator
from pydantic_settings import SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

REPO_ROOT = Path(__file__).resolve().parents[3]

# Hostnames Aura considers local. Every local URL is rebased onto the port
# computed from its classic base port plus AURA_PORT_OFFSET.
LOCAL_HOSTNAMES = frozenset({"127.0.0.1", "localhost", "::1"})

# Classic host port of each local URL setting. Database URLs use their own base.
LOCAL_URL_BASE_PORTS: dict[str, int] = {
    "gitea_url": 3000,
    "public_url": 5173,
    "database_admin_url": 8081,
}

DATABASE_BASE_PORT = 5433


def rebase_local_url(value: str, port: int) -> str:
    """Move a local HTTP URL onto ``port``, preserving everything else.

    Remote URLs and values that are not absolute URLs are returned unchanged.
    """
    if not value:
        return value
    try:
        parts = urlsplit(value)
    except ValueError:
        return value
    if parts.hostname not in LOCAL_HOSTNAMES:
        return value
    host = parts.hostname
    if ":" in host:
        host = f"[{host}]"
    userinfo = ""
    if "@" in parts.netloc:
        userinfo = parts.netloc.rsplit("@", 1)[0] + "@"
    return urlunsplit((parts.scheme, f"{userinfo}{host}:{port}", parts.path, parts.query, parts.fragment))


def rebase_local_urls(values: dict[str, str], port_offset: int) -> dict[str, str]:
    """Rebase every known local URL in ``values`` onto the offset ports."""
    result = dict(values)
    for key, base_port in LOCAL_URL_BASE_PORTS.items():
        if key in result:
            result[key] = rebase_local_url(result[key], base_port + port_offset)
    return result


def rebase_database_url(value: str, port: int) -> str:
    """Move a local database URL onto ``port``; remote URLs stay unchanged.

    The userinfo is rebuilt explicitly: SQLAlchemy's parse-then-render round
    trip restores the raw characters (a percent-encoded ``%40`` comes back as
    a literal ``@``), which would silently corrupt credentials containing
    URL special characters in the URL handed to the database driver.
    """
    if not value:
        return value
    try:
        url = make_url(value)
    except ArgumentError:
        return value
    if url.host not in LOCAL_HOSTNAMES:
        return value
    rebased = url.set(port=port)
    userinfo = quote(rebased.username or "", safe="")
    if rebased.password is not None:
        userinfo += f":{quote(rebased.password, safe='')}"
    host = rebased.host or ""
    if ":" in host:
        host = f"[{host}]"
    netloc = f"{userinfo}@{host}:{rebased.port}" if userinfo else f"{host}:{rebased.port}"
    database = f"/{rebased.database.lstrip('/')}" if rebased.database else ""
    return f"{rebased.drivername}://{netloc}{database}"


class Settings(PlaybookSettings):
    model_config = SettingsConfigDict(
        env_prefix="AURA_",
        env_file=str(REPO_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    def __init__(self, **values: Any) -> None:
        # Pin the .env layer to the repository root so the location does not
        # depend on the working directory the process happened to start in.
        values.setdefault("_env_file", str(REPO_ROOT / ".env"))
        super().__init__(**values)

    app_name: str = "Aura"
    # Aura authenticates its single owner through the user package's login;
    # the OAuth 2.1 client surface stays off.
    oauth21_enabled: bool = False

    # The knowledge base runs the local stages: BGE-M3 embeddings and the
    # BGE cross-encoder reranker load in-process through cliver-core's local
    # provider; retrieval is pgvector hybrid search. Chat generation goes
    # through the cliver-core binding mirrored from Aura's cliver_* fields.
    rag: RagSettings = Field(
        default_factory=lambda: RagSettings(
            chunker="recursive",
            embedder="bge-m3",
            retriever="pgvector-hybrid",
            reranker="bge-reranker-v2-m3",
            llm="cliver-core",
        )
    )
    port_offset: int = Field(default=100, ge=0, le=40000)

    # One local identity. ``username``/``password`` (AURA_USERNAME /
    # AURA_PASSWORD in .env) are the single source for the PostgreSQL
    # superuser, the Gitea account, and the Aura owner login.
    # ``full_name``/``email`` (AURA_FULL_NAME / AURA_EMAIL) carry the git
    # identity bootstrap.sh pins from ``git config`` unless set explicitly;
    # onboarding and the Gitea account use them as defaults. These fields
    # are environment-only and never exposed through the settings API.
    username: str = ""
    password: str = ""
    full_name: str = ""
    email: str = ""

    # Per-service fields derive from the identity when empty (see
    # _derive_shared_identity); explicit values win, so a remote database
    # or a differently named Gitea account stays possible.
    database_url: str = ""

    gitea_url: str = "http://localhost:3000"
    gitea_user: str = ""
    gitea_password: str = ""
    gitea_token: str = ""
    gitea_owner: str = ""
    gitea_request_timeout: float = 30.0
    gitea_language: str = "en-US"

    workspace_dir: Path = Field(default=REPO_ROOT / "var" / "workspaces")
    log_dir: Path = Field(default=REPO_ROOT / "var" / "logs")
    skills_dir: Path = Field(default=REPO_ROOT / "skills")
    pipelines_dir: Path = Field(default=REPO_ROOT / "pipelines")
    bundles_dir: Path = Field(default=REPO_ROOT / "bundles")
    private_bundles_dir: Path = Field(default=REPO_ROOT / "var" / "bundles")
    knowledge_dir: Path = Field(default=REPO_ROOT / "knowledge")
    private_knowledge_dir: Path = Field(default=REPO_ROOT / "var" / "knowledge")
    exports_dir: Path = Field(default=REPO_ROOT / "var" / "exports")

    cliver_bin: str = "cliver"
    default_model: str = ""
    max_concurrent_runs: int = 3
    agent_timeout_seconds: int = 3600
    # None means derive from AURA_PORT_OFFSET; an explicit value wins.
    frontend_port: int | None = None
    public_url: str = "http://127.0.0.1:5173"
    database_admin_url: str = "http://127.0.0.1:8081"

    cliver_provider: str = ""
    cliver_protocol: str = "anthropic"
    cliver_base_url: str = ""
    cliver_model: str = ""
    cliver_api_key: str = ""

    # System One decision model for cliver agent runs: the local laya
    # provider filters the tool/skill catalogue when it grows past the CLI's
    # built-in thresholds. The selector is fail-open — a provider error keeps
    # the full catalogue.
    system_one_enabled: bool = False
    system_one_model: str = "auto"
    system_one_device: str = "auto"

    anthropic_base_url: str = ""
    anthropic_auth_token: str = ""
    anthropic_model: str = ""
    model_prices: dict[str, dict[str, float]] = {}

    default_locale: str = "en"
    default_theme: str = "system"
    auto_pipeline: bool = True

    # Empty means derive from frontend_port; an explicit list is respected.
    cors_origins: list[str] = []

    @model_validator(mode="after")
    def _derive_shared_identity(self) -> Settings:
        """One local identity fills every per-service default.

        ``AURA_USERNAME`` / ``AURA_PASSWORD`` in ``.env`` are the single
        source; the per-service fields below stay empty in the common case
        and derive here. Explicit fields always win, so a remote database or
        a differently named Gitea account remains configurable.
        """
        if not self.gitea_user:
            self.gitea_user = self.username or "aura"
        if not self.gitea_owner:
            self.gitea_owner = self.gitea_user
        if not self.gitea_password:
            self.gitea_password = self.password
        if not self.database_url:
            user = self.username or "aura"
            password = quote(self.password or "aura", safe="")
            self.database_url = f"postgresql+asyncpg://{user}:{password}@127.0.0.1:5433/aura"
        return self

    @model_validator(mode="after")
    def _mirror_cliver_binding_into_rag(self) -> Settings:
        """Point the RAG chat binding at Aura's provider settings.

        The owner configures one provider (model, endpoint, key, protocol)
        and the skill-pipeline binding, the cliver CLI, and the RAG chat LLM
        all use it. The resolution chain matches ``services/llm_binding.py``'s
        auto mode: cliver_* first, then the anthropic_* fields, then the
        conventional shell variables. Explicit ``rag.cliver_llm`` fields
        always win, so the admin settings section can still diverge the RAG
        binding at runtime.
        """
        binding = self.rag.cliver_llm
        if not binding.model:
            binding.model = self.cliver_model or self.anthropic_model or os.environ.get("ANTHROPIC_MODEL", "")
        if not binding.base_url:
            binding.base_url = (
                self.cliver_base_url
                or self.anthropic_base_url
                or os.environ.get("ANTHROPIC_BASE_URL", "")
            )
        if not binding.api_key:
            binding.api_key = (
                self.cliver_api_key
                or self.anthropic_auth_token
                or os.environ.get("ANTHROPIC_AUTH_TOKEN", "")
                or os.environ.get("ANTHROPIC_API_KEY", "")
            )
        if binding.provider_name is None:
            provider = self.cliver_provider.strip().lower()
            # "auto" and "custom" resolve through the base_url in Aura's
            # llm_binding service; a named preset is a brand the playbook
            # binding understands directly.
            if provider not in ("", "auto", "custom"):
                binding.provider_name = provider
        if self.cliver_protocol in ("openai", "anthropic"):
            binding.protocol = self.cliver_protocol
        return self

    @model_validator(mode="after")
    def _apply_port_offset(self) -> Settings:
        """Move every Aura-managed local URL onto the offset host ports."""
        self.database_url = rebase_database_url(
            self.database_url, DATABASE_BASE_PORT + self.port_offset
        )
        urls = rebase_local_urls(
            {key: getattr(self, key) for key in LOCAL_URL_BASE_PORTS},
            self.port_offset,
        )
        for key, value in urls.items():
            setattr(self, key, value)
        if self.frontend_port is None:
            self.frontend_port = 5173 + self.port_offset
        if not self.cors_origins:
            self.cors_origins = [
                f"http://127.0.0.1:{self.frontend_port}",
                f"http://localhost:{self.frontend_port}",
            ]
        return self

    @property
    def sync_database_url(self) -> str:
        """The same database URL with the synchronous psycopg driver.

        Alembic uses this URL; the application keeps asyncpg. The password is
        rendered explicitly because SQLAlchemy masks it by default.
        """
        url = make_url(self.database_url)
        if url.get_backend_name() != "postgresql":
            return url.render_as_string(hide_password=False)
        return url.set(drivername="postgresql+psycopg").render_as_string(hide_password=False)

    @property
    def gitea_owner_name(self) -> str:
        return self.gitea_owner or self.gitea_user

    @property
    def gitea_web_url(self) -> str:
        return self.gitea_url.rstrip("/")


@lru_cache
def get_settings() -> Settings:
    return Settings()


def clear_settings_cache() -> None:
    get_settings.cache_clear()
