# Aura — Project Instructions for AI Agents

Aura is a local, single-user AI-native development center. It orchestrates
Claude Code agent processes around Gitea with a FastAPI backend and a React
frontend.

## Non-negotiable rules

- Keep the product UI bilingual: English and Simplified Chinese. Every
  user-visible string goes through `t()` and both locale files.
- The human owner is the only actor who may merge a pull request. Never add
  auto-merge.
- There is one human user. Do not add authentication, human roles, permissions,
  or multi-tenancy.
- Bind local services to `127.0.0.1`. Do not expose them on the network.
- Every host-published port is its classic port plus `AURA_PORT_OFFSET`
  (default `100`). `scripts/ports.sh` is the single source, `scripts/compose.sh`
  wraps Docker Compose, and `Settings`/`SettingsService` rebase local URLs at
  read time. New make targets and container commands must use them; never
  hard-code a host port.
- Any LLM inference goes through cliver-core. Never add a direct provider SDK.

## Architecture map

- `backend/src/aura/main.py` — FastAPI app factory, lifespan, routers.
- `backend/src/aura/models.py` — SQLAlchemy models (projects, requirements,
  versions, artifacts, agents, pipelines, stages, runs, events, skills, MCP,
  pipeline templates, settings).
- `backend/src/aura/db/` — `base.py` (declarative Base + deterministic naming
  convention), `session.py` (async engine, session factory, request
  dependency), `testing.py` (create/drop helpers for tests only).
- `backend/src/aura/alembic/` — Alembic environment and the single migration
  chain (`versions/0001_initial.py`, `versions/0002_skill_pipelines.py`,
  `versions/0003_pipeline_template_yaml.py`,
  `versions/0004_export_bundles.py`).
  `backend/alembic.ini` is for authoring; `backend/src/aura/migrate.py` is the
  programmatic CLI.
- `backend/src/aura/services/onboarding.py`, `backend/src/aura/api/onboarding.py`
  — first-run identity setup: OS defaults, Gitea account, SSH key, Git config,
  and the dashboard gate.
- `backend/src/aura/services/` — the control plane:
  - `claude_runner.py` — Claude Code subprocess, stream-json parsing, cancellation.
  - `run_events.py` — event persistence and noise filtering.
  - `event_bus.py` — in-process live event fan-out.
  - `pipeline.py` — stage orchestration and Gitea/Git side effects.
  - `git_workspace.py` — per-run clones, commits, credential-safe pushes.
  - `gitea.py` — Gitea REST client.
  - `projects.py`, `requirements.py` — repository seeding and versioning.
  - `skills_service.py`, `mcp_service.py` — skills and MCP materialization.
    Skill roots, highest precedence first: project `.claude/skills` (read-only),
    user `~/.claude/skills` (read-only), built-in `skills/` (editable).
  - `settings_service.py` — environment/database settings precedence.
  - `pipeline_templates.py` — template parsing/validation/serialization,
    the `pipeline_templates` table (canonical YAML), and startup seeding from
    Markdown files under `pipelines/`.
  - `skill_pipelines.py` — cliver-core `SkillPipeline` execution: workspace,
    MCP, per-step artifacts, budget, commit, cancellation.
  - `skill_packages.py` — harness export recipes, deterministic package
    assembly, packaged-checker and secret validation, and `export_bundles`
    recording.
  - `llm_binding.py` — resolves `cliver_*` settings into a cliver-core
    `ModelBinding`; the only path to in-process model calls.
- `backend/src/aura/api/pipeline_templates.py` — template list/get/create/update.
- `backend/src/aura/api/exports.py` — export recipe listing, bundle history,
  creation, and zip download.
- `backend/src/aura/prompts/stages.py` — English stage prompts and deliverables.
- `frontend/src/pages/` — Onboarding, Dashboard, Projects, Project detail,
  Requirement detail, Agents, Skills, Pipelines, MCP, Runs, Exports, Settings.
- `frontend/src/pages/ExportsPage.tsx` — harness recipe cards, export history,
  checksum, and download on `/exports`.
- `frontend/src/locales/en.json`, `zh.json` — UI translations.
- `skills/` — built-in `SKILL.md` library. Skills installed by `npx skills`
  under `.claude/skills/` or `~/.claude/skills/` are discovered automatically,
  take precedence over built-in skills with the same name, and must remain
  read-only in the API and UI.
- `pipelines/` — built-in `pipelines/<name>/PIPELINE.md` template seeds, parsed
  and seeded into the database as YAML at startup. The database is
  authoritative; editing a template in the UI does not rewrite the seed file.
- `bundles/` — built-in harness export recipes (`bundles/<name>/recipe.json`)
  with their skill, evals, and optional recipe-local knowledge. Owner-private
  recipes live under `var/bundles/<name>/` and override a built-in recipe with
  the same name.
- `knowledge/` — shared knowledge datasets (`knowledge/<name>/`) copied into
  harness packages. Owner-private datasets live under `var/knowledge/<name>/`
  and take precedence over shared and recipe-local copies.
- `docker-compose.yml` — PostgreSQL, Gitea, optional runner.
- `infra/ragflow/` — RAGFlow v1.0.0-rc2 stack (Go backend, amd64 under
  emulation on macOS). `make rag-up` starts it; the onboarding wizard and
  Settings store `ragflow_url`/`ragflow_api_key` in the database.
- `backend/src/aura/services/ragflow.py`, `backend/src/aura/api/knowledge.py`
  — RAGFlow health, API-key provisioning, and dataset listing.
- `frontend/src/pages/KnowledgePage.tsx` — knowledge-base status and datasets.
- `scripts/ports.sh` — single source of host ports (`base + AURA_PORT_OFFSET`).
- `scripts/compose.sh` — Docker Compose wrapper for the Aura and RAGFlow stacks.
- `scripts/bootstrap.sh` — secrets, containers, Gitea admin, API token.
- `scripts/dev.sh` — start/stop/status for backend and frontend.

## Commands

```sh
make bootstrap          # one-time local infrastructure bootstrap
make migrate            # apply database migrations
make up                 # background backend + frontend + Actions runner (migrates first)
make down               # stop app processes
make status             # process and container status
make ports              # print every effective host port (base + offset)
make check              # backend lint/tests + frontend typecheck/build
make rag-up             # start the RAGFlow v1.0.0-rc2 stack
make rag-down           # stop RAGFlow (volumes persist)
make rag-logs           # follow RAGFlow server logs
make actions-up         # start/restart the Gitea Actions runner (also started by make up)
```

Backend: `cd backend && uv run pytest -q` and `uv run ruff check src tests`.
Frontend: `cd frontend && pnpm typecheck && pnpm lint && pnpm build`.

## Pipeline contract

The default stage order is:

```
refine -> spec -> challenge -> consolidate -> implement -> verify -> code_review
```

- `challenge` fans out to three reviewer agents in parallel and commits their
  reports in one commit.
- `implement` creates branch `feature/REQ-###`, pushes it, and creates a pull
  request through the Gitea API.
- `verify` writes a report and posts a Gitea commit status whose target URL is
  the requirement page.
- `code_review` posts the review as a pull request comment.
- Re-running `implement` on a `verification_failed` requirement injects the
  failed verification report into the prompt as the repair work list; the next
  `verify` regenerates the report. Implement re-runs reuse the requirement's
  open pull request instead of opening a duplicate.
- After `code_review`, the pipeline must stop at `awaiting_merge`.
- A stage succeeds only when its postcondition file exists and is meaningful,
  even if the Claude process exits zero.

## Skill pipeline contract

Skill pipelines run cliver-core in-process; they never spawn Claude Code and
never modify the coding pipeline in `services/pipeline.py`.

- Templates are authored with the Pipelines form builder and stored as
  canonical YAML in `pipeline_templates`; built-in seeds remain Markdown
  (`pipelines/<name>/PIPELINE.md`) and are converted when seeded. Templates are
  validated on save/seeding. Steps run strictly in order; each step is one
  skill from the filesystem skill roots.
- `mcp: all` uses every enabled usable MCP server; naming servers restricts the
  run and fails fast if one is missing, disabled, or uses SSE (cliver-core
  supports stdio and streamable HTTP only).
- Tools are `read-only` (`Read`, `LS`, `Grep`, `WebFetch`) or `all`. Write
  tools work only inside the per-run workspace.
- A non-empty step output is required. Every successful step is persisted as an
  artifact (`report` for the last step, `pipeline_step` otherwise) and as a
  succeeded stage/agent run with model usage and cost.
- When `commit: true`, only the final report is written and committed to the
  project's default branch. No branch, pull request, CI status, or merge.
- A finished skill run sets the requirement to `result_status` (`reported` for
  the seeded template). The pipeline never enters `awaiting_merge`, and the
  merge/reject endpoints reject skill runs.
- Budgets are best effort: the budget is checked before each step, so the last
  step can overshoot. Cancellation marks the run, its stages, and agent runs
  cancelled.

## Harness export contract

The exported unit is a harness: a self-contained skill package an enterprise
agent can run without Aura installed.

- Recipes live under `bundles/<name>/` (built-in) and `var/bundles/<name>/`
  (owner-private, overriding built-in) and declare the skill source, MCP
  servers, knowledge datasets, evals, and target.
- Knowledge datasets live under `knowledge/<name>/` (shared) and
  `var/knowledge/<name>/` (owner-private); a recipe may also carry its own
  `knowledge/` directory. Resolution is owner, then recipe-local, then shared.
- An export copies the skill, selected MCP servers, knowledge, evals, contracts,
  and provenance into a deterministic zip. It is statically validated by the
  packaged `scripts/check_package.py` and the secret scan, then written to
  `var/exports/<bundle-id>.zip` with a `.sha256` sidecar and recorded in
  `export_bundles`.
- Aura never executes the exported flow: export does not run the skill, call MCP
  tools, or change the recipe or knowledge sources.
- The built-in `product-attribute-structuring` harness pins Docling to local
  conversion (`docling-mcp[local]==2.2.1`) and ships the
  `amazon-us-eu-apparel` knowledge dataset and its eval examples.

## Development conventions

- Python 3.12, FastAPI, SQLAlchemy 2 async, Pydantic v2. Keep services small and
  explicit.
- React 19, TypeScript strict, Tailwind 4, TanStack Query. No new UI framework.
- Use the existing shadcn-style primitives in `frontend/src/components/ui/`.
- Prefer adding a test for every bug fix. Backend tests do not require Docker.
- Do not weaken or delete tests to make a change pass.
- Database schema changes require an Alembic migration. Never edit the live
  schema by hand and never call `create_all` from application startup.
  `create_all` lives only in `aura/db/testing.py` for tests and throwaway
  databases.
- `make migrate`, `make backend`, and `scripts/dev.sh` apply migrations before
  uvicorn starts. A directly launched uvicorn against an unmigrated database
  fails with `Run: make migrate`.
- Keep the existing `String(36)` UUIDs, application-side timestamp defaults,
  and `JSON` columns unless a dedicated data migration is approved.
- First-run onboarding state is the `app_settings.onboarding_completed` row.
  `GET /api/onboarding/status` is the source of truth, and the React gate must
  not render the application until it returns `completed: true`. The status
  includes Gitea, SSH, Git, and RAGFlow; RAGFlow is required and must be
  healthy with a valid API key.
  `POST /api/onboarding/reset` reopens the wizard; the Settings button uses it.
  `POST /api/onboarding/ragflow` creates an API key through the local RAGFlow
  admin when the key field is empty, then stores the URL/key in `app_settings`.
  Keep every onboarding action idempotent and never return passwords or
  tokens in API responses.

## Security

- Never log or return tokens. Redact secrets in commands and errors.
- Agent subprocesses inherit the local user's privileges. Keep the workspace
  clone per run and never point an agent at the Aura repository itself.
- Do not add network-exposed services.
