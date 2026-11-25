"""Pydantic request and response schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from aura.config import default_ragflow_url
from aura.services.project_pipelines import (
    default_pipeline_for_kind,
    validate_project_pipeline,
)


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# --- health -----------------------------------------------------------------


class ServiceStatus(BaseModel):
    name: str
    status: str
    detail: str = ""
    url: str = ""


class HealthOut(BaseModel):
    status: str
    services: list[ServiceStatus]


# --- projects ---------------------------------------------------------------


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    slug: str = Field(default="", max_length=120)
    description: str = ""
    template: str = "python-web"
    kind: Literal["code", "harness"] = "code"
    pipeline_template: str = ""
    # Harness projects may pin the template version and target at creation;
    # code projects ignore both.
    version: str = Field(default="0.1.0", max_length=40)
    target: dict[str, Any] | None = None

    @model_validator(mode="after")
    def _resolve_pipeline(self) -> ProjectCreate:
        if not self.pipeline_template:
            self.pipeline_template = default_pipeline_for_kind(self.kind)
        validate_project_pipeline(self.kind, self.pipeline_template)
        return self


class ProjectUpdate(BaseModel):
    ragflow_dataset_ids: list[str] | None = None


class ProjectPipelineStepOut(BaseModel):
    id: str
    title: str
    description: str = ""


class ProjectPipelineOut(BaseModel):
    name: str
    title: str
    kind: str
    description: str
    steps: list[ProjectPipelineStepOut] = Field(default_factory=list)


class ProjectOut(ORMModel):
    id: str
    name: str
    slug: str
    description: str
    repo_owner: str
    repo_name: str
    default_branch: str
    template: str
    kind: str = "code"
    pipeline_template: str = "code-default"
    status: str
    ragflow_dataset_ids: list[str] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime
    requirement_count: int = 0
    repo_url: str = ""


# --- requirements -----------------------------------------------------------


class RequirementCreate(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    idea: str = Field(min_length=1)


class RequirementOut(ORMModel):
    id: str
    project_id: str
    key: str
    title: str
    status: str
    initial_idea: str
    current_version: int
    branch_name: str | None = None
    pr_number: int | None = None
    pr_url: str | None = None
    ci_status: str | None = None
    ci_target_url: str | None = None
    created_at: datetime
    updated_at: datetime


class RequirementVersionOut(ORMModel):
    id: str
    requirement_id: str
    version: int
    content_md: str
    source: str
    author: str
    git_commit: str | None = None
    created_at: datetime


class ArtifactOut(ORMModel):
    id: str
    project_id: str
    requirement_id: str
    pipeline_run_id: str | None = None
    kind: str
    title: str
    path: str
    version: int
    content: str
    created_at: datetime


# --- agents -----------------------------------------------------------------


class AgentCreate(BaseModel):
    name: str = Field(min_length=1, max_length=150)
    role_key: str = Field(min_length=1, max_length=80)
    description: str = ""
    system_prompt: str = ""
    model: str = ""
    allowed_tools: list[str] = Field(default_factory=list)
    skill_names: list[str] = Field(default_factory=list)
    mcp_server_ids: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)
    enabled: bool = True


class AgentUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    system_prompt: str | None = None
    model: str | None = None
    allowed_tools: list[str] | None = None
    skill_names: list[str] | None = None
    mcp_server_ids: list[str] | None = None
    env: dict[str, str] | None = None
    enabled: bool | None = None


class AgentOut(ORMModel):
    id: str
    name: str
    role_key: str
    description: str
    system_prompt: str
    model: str
    allowed_tools: list[str]
    skill_names: list[str]
    mcp_server_ids: list[str]
    env: dict[str, str] = Field(default_factory=dict)
    enabled: bool
    is_builtin: bool
    created_at: datetime
    updated_at: datetime


# --- MCP --------------------------------------------------------------------


class McpCreate(BaseModel):
    name: str = Field(min_length=1, max_length=150)
    description: str = ""
    transport: str = "stdio"
    command: str = ""
    args: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)
    url: str = ""
    headers: dict[str, str] = Field(default_factory=dict)
    enabled: bool = True
    source_type: str = ""
    source_url: str = ""
    version: str = ""
    license: str = ""
    health_check: dict[str, Any] = Field(default_factory=dict)


class McpUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    transport: str | None = None
    command: str | None = None
    args: list[str] | None = None
    env: dict[str, str] | None = None
    url: str | None = None
    headers: dict[str, str] | None = None
    enabled: bool | None = None
    source_type: str | None = None
    source_url: str | None = None
    version: str | None = None
    license: str | None = None
    health_check: dict[str, Any] | None = None


class McpOut(ORMModel):
    id: str
    name: str
    description: str
    transport: str
    command: str
    args: list[str]
    env: dict[str, str]
    url: str
    headers: dict[str, str]
    enabled: bool
    source_type: str = ""
    source_url: str = ""
    version: str = ""
    license: str = ""
    health_check: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime


# --- exports ----------------------------------------------------------------


class ExportRecipeOut(BaseModel):
    name: str
    version: str
    description: str = ""
    source: str
    skill_name: str
    target: dict[str, Any]
    mcp_servers: list[str]
    local_mcp_servers: list[str] = Field(default_factory=list)
    knowledge: list[str]
    valid: bool = True
    error: str | None = None


class ExportRequest(BaseModel):
    recipe: str = Field(min_length=1, max_length=64)


class ExportBundleOut(BaseModel):
    id: str
    name: str
    version: str
    status: str
    sha256: str = ""
    download_url: str = ""
    manifest: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None
    created_at: datetime
    finished_at: datetime | None = None


# --- harness builder --------------------------------------------------------


class HarnessSummaryOut(ExportRecipeOut):
    editable: bool = False
    project_id: str | None = None
    repo_url: str = ""


class HarnessValidationRecordOut(BaseModel):
    valid: bool
    error: str | None = None
    checks: list[str] = Field(default_factory=list)
    checked_at: str = ""
    stale: bool = False


class HarnessEvalCaseResultOut(BaseModel):
    name: str = ""
    status: str = ""
    failures: list[str] = Field(default_factory=list)


class HarnessEvalRunOut(BaseModel):
    status: str
    passed: int = 0
    failed: int = 0
    cases: list[HarnessEvalCaseResultOut] = Field(default_factory=list)
    summary: dict[str, Any] | None = None
    error: str | None = None
    checked_at: str = ""
    exit_code: int | None = None
    output: str = ""
    stale: bool = False


class HarnessBuilderOut(BaseModel):
    schema_version: str = "1.0"
    template: str = ""
    created_at: str = ""
    updated_at: str = ""
    last_validation: HarnessValidationRecordOut | None = None
    last_eval_run: HarnessEvalRunOut | None = None


class HarnessServerOut(BaseModel):
    name: str
    directory: str
    entrypoint: str
    source: str = ""
    requirements: str = ""
    readme: str = ""


class HarnessMcpToolOut(BaseModel):
    name: str
    title: str = ""
    description: str = ""
    input_schema: dict[str, Any] = Field(default_factory=dict)


class HarnessMcpResourceOut(BaseModel):
    uri: str
    name: str = ""
    description: str = ""
    mime_type: str = ""


class HarnessMcpPromptOut(BaseModel):
    name: str
    description: str = ""
    arguments: list[str] = Field(default_factory=list)


class HarnessMcpServerInfoOut(BaseModel):
    name: str = ""
    title: str = ""
    version: str = ""
    description: str = ""
    instructions: str = ""


class HarnessMcpServerOut(BaseModel):
    name: str
    directory: str
    entrypoint: str
    transport: str = "stdio"
    port: int = 0
    endpoint: str = ""
    standalone: str = ""
    router: bool = False
    standalone_app: bool = False
    server_info: HarnessMcpServerInfoOut = Field(default_factory=HarnessMcpServerInfoOut)
    tools: list[HarnessMcpToolOut] = Field(default_factory=list)
    resources: list[HarnessMcpResourceOut] = Field(default_factory=list)
    prompts: list[HarnessMcpPromptOut] = Field(default_factory=list)
    error: str | None = None


class HarnessMcpIntegrationOut(BaseModel):
    client: str
    target: str = ""
    language: str = ""
    content: str = ""


class HarnessMcpOut(BaseModel):
    servers: list[HarnessMcpServerOut] = Field(default_factory=list)
    external_servers: list[str] = Field(default_factory=list)
    integrations: list[HarnessMcpIntegrationOut] = Field(default_factory=list)


class HarnessEvalOut(BaseModel):
    name: str
    input: dict[str, Any] = Field(default_factory=dict)
    expected: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None


class HarnessFileOut(BaseModel):
    path: str
    size: int


class HarnessStepOut(BaseModel):
    id: str
    complete: bool


class HarnessDetailOut(ExportRecipeOut):
    editable: bool = False
    project_id: str | None = None
    repo_url: str = ""
    builder: HarnessBuilderOut | None = None
    skill_md: str = ""
    pipeline: dict[str, Any] | None = None
    input_schema: dict[str, Any] | None = None
    result_schema: dict[str, Any] | None = None
    local_servers: list[HarnessServerOut] = Field(default_factory=list)
    evals: list[HarnessEvalOut] = Field(default_factory=list)
    files: list[HarnessFileOut] = Field(default_factory=list)
    steps: list[HarnessStepOut] = Field(default_factory=list)


class HarnessCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=64)
    template: str = Field(min_length=1, max_length=64)
    description: str | None = Field(default=None, max_length=2000)
    version: str = Field(default="0.1.0", min_length=5, max_length=40)
    target: dict[str, Any] | None = None


class HarnessServerUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=64)
    source: str | None = None
    requirements: str | None = None


class HarnessEvalUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=64)
    input: dict[str, Any]
    expected: dict[str, Any]


class HarnessUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: str | None = Field(default=None, max_length=40)
    description: str | None = Field(default=None, max_length=2000)
    target: dict[str, Any] | None = None
    skill_md: str | None = None
    pipeline: dict[str, Any] | None = None
    input_schema: dict[str, Any] | None = None
    result_schema: dict[str, Any] | None = None
    local_servers: list[HarnessServerUpdate] | None = None
    evals: list[HarnessEvalUpdate] | None = None


class HarnessValidationOut(BaseModel):
    valid: bool
    error: str | None = None
    checks: list[str] = Field(default_factory=list)
    checked_at: str = ""
    output: str = ""


# --- skills -----------------------------------------------------------------


class SkillOut(BaseModel):
    name: str
    description: str
    path: str
    source: str
    enabled: bool = True
    read_only: bool = False


class SkillContent(BaseModel):
    content: str


class SkillCreate(SkillContent):
    name: str = Field(min_length=1, max_length=150)


# --- runs -------------------------------------------------------------------


class AgentEventOut(ORMModel):
    id: str
    agent_run_id: str
    seq: int
    type: str
    data: dict[str, Any]
    created_at: datetime


class AgentRunOut(ORMModel):
    id: str
    project_id: str
    requirement_id: str | None = None
    stage_run_id: str | None = None
    agent_profile_id: str | None = None
    stage: str
    status: str
    prompt: str
    system_prompt: str
    command: str
    workspace: str
    pid: int | None = None
    exit_code: int | None = None
    session_id: str | None = None
    cost_usd: float | None = None
    model_usage: dict[str, Any] = Field(default_factory=dict)
    total_tokens: int = 0
    result_text: str | None = None
    error: str | None = None
    log_path: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None


class StageRunOut(ORMModel):
    id: str
    pipeline_run_id: str
    stage: str
    title: str = ""
    status: str
    agent_profile_id: str | None = None
    agent_run_id: str | None = None
    attempt: int
    summary: str | None = None
    error: str | None = None
    cost_usd: float = 0.0
    total_tokens: int = 0
    started_at: datetime | None = None
    finished_at: datetime | None = None


class PipelineRunOut(ORMModel):
    id: str
    project_id: str
    requirement_id: str
    status: str
    current_stage: str | None = None
    kind: str = "code"
    template: str | None = None
    commit_sha: str | None = None
    auto_mode: bool
    error: str | None = None
    total_cost_usd: float = 0.0
    total_tokens: int = 0
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    stages: list[StageRunOut] = Field(default_factory=list)


class SkillPipelineStart(BaseModel):
    template: str = Field(min_length=1, max_length=64)


class PipelineTemplateStepOut(BaseModel):
    name: str
    title: str
    skill: str
    deliverable: str


class PipelineTemplateOut(BaseModel):
    name: str
    description: str = ""
    runner: str = "cliver"
    tools: str = "read-only"
    mcp: str = "none"
    commit: bool = True
    result_status: str = "reported"
    steps: list[PipelineTemplateStepOut] = Field(default_factory=list)
    source: str = "builtin"
    valid: bool = True
    error: str | None = None


class PipelineTemplateDetail(PipelineTemplateOut):
    content: str
    notes: str = ""


class PipelineTemplateStepIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=60)
    title: str = Field(min_length=1, max_length=200)
    skill: str = Field(min_length=1, max_length=150)
    deliverable: str = Field(min_length=1, max_length=300)


class PipelineTemplateDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=64)
    description: str = Field(min_length=1, max_length=1000)
    runner: str = "cliver"
    tools: str = "read-only"
    mcp: str = "none"
    commit: bool = True
    result_status: str = "reported"
    notes: str = Field(default="", max_length=8000)
    steps: list[PipelineTemplateStepIn] = Field(min_length=1, max_length=12)


class PipelineTemplateCreate(PipelineTemplateDefinition):
    pass


class PipelineTemplateUpdate(PipelineTemplateDefinition):
    pass


class PipelineStart(BaseModel):
    start_stage: str | None = None
    auto: bool = True


class RejectRequest(BaseModel):
    reason: str = ""


# --- settings ---------------------------------------------------------------


class SettingsOut(BaseModel):
    values: dict[str, Any]
    sources: dict[str, str]
    warnings: list[str] = Field(default_factory=list)


class SettingsUpdate(BaseModel):
    values: dict[str, Any]


# --- onboarding -------------------------------------------------------------


class OnboardingSuggested(BaseModel):
    username: str
    full_name: str = ""
    email: str = ""


class OnboardingGiteaInfo(BaseModel):
    username: str
    exists: bool = False
    full_name: str = ""
    email: str = ""
    ssh_key_count: int = 0
    error: str = ""


class OnboardingGitInfo(BaseModel):
    user_name: str = ""
    user_email: str = ""
    matches_gitea: bool = False


class OnboardingSshKey(BaseModel):
    path: str
    type: str
    comment: str = ""
    fingerprint: str = ""
    registered: bool = False


class OnboardingSshInfo(BaseModel):
    keys: list[OnboardingSshKey] = Field(default_factory=list)
    any_registered: bool = False


class OnboardingRagflowInfo(BaseModel):
    url: str
    web_url: str = ""
    account_email: str = ""
    account_password_configured: bool = False
    api_key_configured: bool = False
    key_valid: bool = False
    healthy: bool = False
    error: str = ""


class OnboardingStatus(BaseModel):
    completed: bool
    os_user: str
    suggested: OnboardingSuggested
    gitea: OnboardingGiteaInfo
    git: OnboardingGitInfo
    ssh: OnboardingSshInfo
    ragflow: OnboardingRagflowInfo
    missing: list[str] = Field(default_factory=list)


class GiteaIdentityRequest(BaseModel):
    username: str = Field(min_length=1, max_length=39)
    full_name: str = Field(default="", max_length=255)
    email: str = Field(min_length=3, max_length=255)


class SshKeyRequest(BaseModel):
    path: str | None = None


class GenerateSshKeyRequest(BaseModel):
    email: str | None = None


class GitIdentityRequest(BaseModel):
    user_name: str = Field(min_length=1, max_length=255)
    user_email: str = Field(min_length=3, max_length=255)


class RagflowConfigRequest(BaseModel):
    url: str = Field(default_factory=default_ragflow_url, min_length=8, max_length=500)
    api_key: str = ""
    auto_create: bool = True
    account_email: str = ""
    account_password: str = ""


class KnowledgeStatus(BaseModel):
    url: str
    web_url: str
    configured: bool = False
    healthy: bool = False
    key_valid: bool = False
    dataset_count: int = 0
    error: str = ""
