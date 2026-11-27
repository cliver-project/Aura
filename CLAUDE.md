# Aura — Project Instructions for AI Agents

Aura is a local, single-user AI-native development center. It orchestrates
cliver agent processes around Gitea with a FastAPI backend and a React
frontend, composed on the cliver-playbook `rag` profile (basic + user + rag).

## Non-negotiable rules

- Keep the product UI bilingual: English and Simplified Chinese. Every
  user-visible string goes through `t()` and both locale files.
- The human owner is the only actor who may merge a pull request. Never add
  auto-merge.
- There is one human owner, served by the composed identity stack. Do not
  add sign-up flows or multi-tenancy. The admin role holds `*`. Two accounts
  may exist for the same owner: the `admin` account seeded by the user
  package's migration (one-time printed password; the onboarding wizard sets
  the real one), and an optional local convenience account (`AURA_OWNER_*
  in `.env`: username defaults to the OS user, password synced from the
  environment at startup, admin role, no forced password change). The
  owner-password values are env-only and must never surface through the
  settings API.
- Pin one cliver-playbook release everywhere: backend `==0.3.1`, frontend
  git refs `#0.3.1`, `project-manifest.yaml` revision `0.3.1`. Never depend
  on `main` or a branch. Never edit an installed package — go through its
  seams or fix upstream.
- Bind local services to `127.0.0.1`. Do not expose them on the network.
- Every host-published port is its classic port plus `AURA_PORT_OFFSET`
  (default `100`). `scripts/ports.sh` is the single source, `scripts/compose.sh`
  wraps Docker Compose, and `Settings`/`SettingsService` rebase local URLs at
  read time. New make targets and container commands must use them; never
  hard-code a host port.
- Any LLM inference goes through cliver-core. Never add a direct provider SDK.
  The coding pipeline's agent subprocess is the `cliver` CLI; skill pipelines
  run cliver-core in-process.

## Architecture map

- `project-manifest.yaml` — the composed package set, the pinned playbook
  revision, and the decisions behind every reuse/configure/create choice.
- `backend/src/aura/main.py` — FastAPI app factory: binds the playbook
  runtime once, includes the basic/user/rag package routers, then Aura's
  routers. `RequestMetaMiddleware` wraps every request; OAuth 2.1 is off.
- `backend/src/aura/config.py` — `Settings` subclasses the rag package's
  `Settings` (user -> basic underneath). Owns the `rag:` block defaults
  (local `bge-m3` embedder, `bge-reranker-v2-m3` reranker, `pgvector-hybrid`
  retriever, `cliver-core` chat LLM) and mirrors the `cliver_*` provider
  fields into the RAG chat binding.
- The composed knowledge base lives in the playbook `rag` package:
  `GET /api/v1/rag/*` (documents, search, chat, stages) plus the RAG pages
  under `/rag/documents`, `/rag/chat`, and `/admin/rag`. Aura owns no RAG
  tables; the package's migration chain (version table `alembic_version_rag`)
  runs before Aura's chain.
- The identity stack lives in the playbook `user` package: `/api/v1/auth`,
  `/api/v1/admin`. The migration seed creates the `admin` account with a
  generated one-time password; onboarding sets the real one.
- `backend/src/aura/models.py` — SQLAlchemy models (projects, requirements,
  versions, artifacts, agents, pipelines, stages, runs, events, skills, MCP,
  pipeline templates, settings).
- `backend/src/aura/db/` — `base.py` (declarative Base + deterministic naming
  convention), `session.py` (async engine, session factory, request
  dependency), `testing.py` (create/drop helpers for tests only).
- `backend/src/aura/alembic/` — Alembic environment and Aura's migration
  chain (`versions/0001_initial.py` .. `versions/0007_rename_aura_settings.py`).
  `backend/alembic.ini` is for authoring; `backend/src/aura/migrate.py` is the
  programmatic CLI. `upgrade head` runs Aura's chain FIRST (0007 renames
  Aura's legacy `app_settings` out of the way before the basic package creates
  its own), then the playbook chains (basic -> user -> rag, each with its own
  version table). The chains share no foreign keys; keep Aura first.
- `backend/src/aura/services/onboarding.py`, `backend/src/aura/api/onboarding.py`
  — first-run setup: OS defaults, the owner login password (`/owner-account`),
  Gitea account, SSH key, Git config, and the dashboard gate.
- `backend/src/aura/services/` — the control plane:
  - `cliver_runner.py` — cliver CLI subprocess: one `-y` task per run, stderr
    `[tool]` lines surfaced as events, cancellation. Accepted gaps: no
    stream-json, no usage/cost, no session id, no MCP servers, no budget flag
    (recorded in the project manifest for the upstream loop).
  - `cliver_env.py` — CLIVER_* environment mapping from the `cliver_*` and
    `system_one_*` settings, plus per-agent overrides and secret masking.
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
  - `skill_packages.py` — harness export recipes, bundled and generated local
    MCP server packaging, deterministic package assembly, packaged-checker and
    secret validation, and `export_bundles` recording.
  - `harness_builder.py` — the owner-private harness builder: clone a built-in
    recipe, edit contracts/skill/server/evals in place, record `builder.json`,
    run static validation with a tree fingerprint, and execute the harness eval
    runner with `last_eval_run` recorded against the same fingerprint.
  - `harness_projects.py` — creates a harness project as a Gitea repository,
    seeds it with the private recipe, and commits/pushes builder edits,
    validations, and eval runs from the cloned `var/bundles/<slug>` working copy.
  - `harness_mcp.py` — subprocess introspection of a harness's bundled MCP
    servers (tools, resources, prompts) plus the client integration view used by
    `GET /api/harnesses/{name}/mcp`.
  - `mcp_integrations.py` — WorkBuddy, Codex, and generic streamable HTTP
    client snippets. Servers carry no auth; the snippets use a bearer-token
    environment variable as a placeholder.
  - `project_pipelines.py` — the project pipeline registry (`code-default`,
    `harness-builder`), kind validation, and the default pipeline per kind.
  - `llm_binding.py` — resolves `cliver_*` settings into a cliver-core
    `ModelBinding`; the only path to in-process model calls.
  - `settings_service.py` — runtime settings precedence for Aura's own keys
    (environment > database > defaults). The playbook packages' runtime
    settings have their own admin surface at `/api/v1/admin/settings`.
- `backend/src/aura/api/pipeline_templates.py` — template list/get/create/update.
- `backend/src/aura/api/exports.py` — export recipe listing, bundle history,
  creation, and zip download.
- `backend/src/aura/api/harnesses.py` — harness list, detail, create, edit,
  validate, eval-run, and MCP introspection endpoints under `/api/harnesses`.
- `backend/src/aura/api/project_pipelines.py` — project pipeline listing under
  `/api/project-pipelines`, filtered by kind.
- `backend/src/aura/prompts/stages.py` — English stage prompts and deliverables.
- `frontend/src/pages/` — Onboarding, Dashboard, Projects, Project detail,
  Requirement detail, Agents, Skills, Pipelines, MCP, Runs, Harnesses, Settings.
- `frontend/src/routes.tsx`, `frontend/src/App.tsx` — the composed shell:
  playbook `AuthAppLayout` + `basicRoutes`/`userRoutes`/`ragRoutes` plus Aura's
  pages; the user package's admin settings page is remapped to
  `/admin-settings` so Aura's settings page owns `/settings`.
- `frontend/pnpm-workspace.yaml`, `frontend/.npmrc` — git-tag dependency
  overrides (all four playbook packages) and `node-linker=hoisted` for
  Tailwind's `@source` scanner.
- `frontend/src/pages/ProjectsPage.tsx` — project list with All/Code/Harness
  filters, kind and project-pipeline selection on creation, and harness cards
  routed to `/harness/:name`.
- `frontend/src/pages/ProjectDetailPage.tsx` — code project detail; harness
  projects redirect to their harness page.
- `frontend/src/pages/ExportsPage.tsx` — harness project cards, export history,
  checksum, and download on `/harness`. Recipes are joined only for metadata;
  built-in recipes are not listed in the UI.
- `frontend/src/pages/HarnessDetailPage.tsx` — harness detail tabs, step
  progress, validation, eval runs, runtime contract, server source, and export
  history on `/harness/:name`.
- `frontend/src/pages/HarnessBuilderPage.tsx` — the create and edit wizard on
  `/harness/new` and `/harness/:name/edit`; creation posts a `kind: "harness"`
  project.
- `frontend/src/components/harness/HarnessBits.tsx` — shared harness panels and
  validation cards.
- `frontend/src/components/harness/HarnessMcpTab.tsx` — MCP tab: transport,
  endpoint, standalone command, tools/resources/prompts, and copyable WorkBuddy,
  Codex, and generic client integrations.
- `frontend/src/locales/en.json`, `zh.json` — UI translations.
- `skills/` — built-in `SKILL.md` library. Skills installed by `npx skills`
  under `.claude/skills/` or `~/.claude/skills/` are discovered automatically,
  take precedence over built-in skills with the same name, and must remain
  read-only in the API and UI.
- `pipelines/` — built-in `pipelines/<name>/PIPELINE.md` template seeds, parsed
  and seeded into the database as YAML at startup. The database is
  authoritative; editing a template in the UI does not rewrite the seed file.
- `bundles/` — built-in harness export recipes (`bundles/<name>/recipe.json`)
  with their skill, evals, bundled local MCP server source, and optional
  recipe-local knowledge. Owner-private recipes live under
  `var/bundles/<name>/` and override a built-in recipe with the same name.
  `image-cutout-white-background` is the end-to-end demo: a standalone stdio
  MCP server cuts a subject onto an exact `#FFFFFF` RGB background at a
  requested size and DPI.
- `knowledge/` — shared knowledge datasets (`knowledge/<name>/`) copied into
  harness packages. Owner-private datasets live under `var/knowledge/<name>/`
  and take precedence over shared and recipe-local copies.
- `docker-compose.yml` — PostgreSQL, Gitea, optional runner.
- `docker-compose.yml` — PostgreSQL (pgvector image), Gitea, optional runner.
  The local BGE models download on first use into the HF cache.
- `scripts/ports.sh` — single source of host ports (`base + AURA_PORT_OFFSET`).
- `scripts/compose.sh` — Docker Compose wrapper for the Aura stack.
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
  even if the cliver process exits zero.

## Skill pipeline contract

Skill pipelines run cliver-core in-process; they never spawn the cliver CLI
and never modify the coding pipeline in `services/pipeline.py`.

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
- A bundled MCP server is a self-contained FastAPI module: it exposes
  `router` (`app.include_router(router)`, MCP mounted at `/mcp/`), a standalone
  `app` for `uvicorn`, and an `mcp` SDK server. The stdio entry point remains a
  compatibility path. Authentication and authorization belong to the host
  application; harness server code never reads a token, role, or header.
- Exports of harnesses with router-capable servers include `integrations/`:
  `workbuddy.json`, `codex.toml`, `generic-http.json`, and a README that names
  the standalone launch command and the bearer-token environment variable.
  The snippets contain placeholders only, never credentials.
- The built-in `image-cutout-white-background` harness ships a generated
  FastAPI MCP server under `mcp_servers/image_cutout/` with one tool, two
  contract resources, and one prompt. Export copies the source, writes its
  stdio launch entry into `mcp.json` and its HTTP client snippets into
  `integrations/`, records `source_type: "generated"`, and keeps the server's
  five golden evals with the package. Its output is RGB only, with an exact
  `(255, 255, 255)` background and no semi-transparent fringe; width, height,
  DPI, alpha threshold, and edge erosion are tool arguments.

## Project pipeline contract

Every project has a `kind` (`code` or `harness`) and a `pipeline_template`
chosen at creation. `GET /api/project-pipelines?kind=` lists what is available.

- `code-default` is the coding lifecycle for `code` projects: the stages in
  the pipeline contract above.
- `harness-builder` is the builder flow for `harness` projects: `basics`,
  `input`, `output`, `skill`, `pipeline`, `server`, `evals`, and `review`.
- `POST /api/projects` with `kind: "harness"` creates the Gitea repository,
  seeds it from an existing private harness recipe (or materializes a built-in
  recipe under its own name), clones it to `var/bundles/<slug>`, and records
  the project with the harness pipeline.
- A harness project's repository is the record of the builder process: every
  builder edit, validation, and eval run is committed and pushed to it.
- The UI never lists built-in recipes as harnesses or creation templates; new
  harness projects clone an existing harness project.
- `GET /api/projects?kind=harness` filters harness projects; the UI routes
  them to `/harness/:name`.

## Harness builder contract

The builder creates owner-private harnesses by cloning an existing harness
project (or materializing a built-in seed) and edits them on disk. Harness
projects are ordinary `Project` rows with `kind="harness"`; the builder still
owns the recipe files under `var/bundles/<name>/`.

- `POST /api/harnesses` clones a recipe into `var/bundles/<name>/` through a
  staging directory, rewrites identity in the recipe, skill, pipeline, scripts,
  and docs, runs the copied package checker when present, then renames into
  place. Names must not collide with a private recipe; a built-in recipe name
  is rejected unless `allow_builtin_shadow` is set, which the project flow uses
  to materialize a built-in recipe under its own name (the private bundle then
  shadows the built-in). The canonical project creation path is
  `POST /api/projects` with `kind: "harness"`, which adds the Gitea repository
  and project row.
- The editable sections are `basics`, `input`, `output`, `skill`, `pipeline`,
  `server`, and `evals`; the UI adds a final review step. Completion is derived
  from the files themselves, and `validated` requires a fresh recorded
  validation. No parallel progress table is stored.
- `PATCH /api/harnesses/{name}` edits version, description, target, `SKILL.md`,
  `pipeline.json`, input/result contracts, bundled server source and
  requirements, and eval input/expected records. Paths must stay inside the
  harness, symlinks are rejected, and unknown fields are rejected.
- `POST /api/harnesses/{name}/validate` runs recipe resolution and the harness
  package checker. For private harnesses the result and a tree fingerprint are
  recorded in `builder.json`; later external edits make the record stale.
- `POST /api/harnesses/{name}/evals` runs `scripts/run_evals.py` under the
  harness root, normalizes the JSON report to `status`/`passed`/`failed`/
  `cases`, and records `last_eval_run` with the same fingerprint. A nonzero
  exit with a valid report still records the per-case results; a missing
  runner or invalid report fails the request.
- `GET /api/harnesses/{name}/mcp` introspects each bundled server in a
  subprocess and returns its transport, endpoint, standalone launch command,
  tools, resources, prompts, and client integrations. Introspection is best
  effort: a server whose dependencies are missing reports an error instead of
  failing the request. `base_url` rewrites the endpoint origin.
- Every edit clears `last_validation` and `last_eval_run`. Built-in harnesses
  remain read-only.
- The runtime contract of a harness remains its own
  `skill/references/pipeline.json`; the builder is not a pipeline runner.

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
  databases. New tables extend Aura's chain or the playbook's own chain —
  never ALTER a playbook table from Aura's migrations.
- `make migrate`, `make backend`, and `scripts/dev.sh` apply migrations before
  uvicorn starts. A directly launched uvicorn against an unmigrated database
  fails with `Run: make migrate`.
- Keep the existing `String(36)` UUIDs, application-side timestamp defaults,
  and `JSON` columns unless a dedicated data migration is approved.
- First-run onboarding state is the `app_settings.onboarding_completed` row.
  `GET /api/onboarding/status` is the source of truth, and the React gate must
  not render the application until it returns `completed: true`. The status
  includes the owner login password, Gitea, SSH, and Git.
  `POST /api/onboarding/owner-account` sets the owner password on the seeded
  admin account through the user package's `set_password` service.
  `POST /api/onboarding/reset` reopens the wizard; the Settings button uses it.
  Keep every onboarding action idempotent and never return passwords or
  tokens in API responses. The React gate must not render the application
  until onboarding is completed, and the auth layout bounces anonymous
  visitors to `/login`.

## Security

- Never log or return tokens. Redact secrets in commands and errors.
- Agent subprocesses inherit the local user's privileges. Keep the workspace
  clone per run and never point an agent at the Aura repository itself.
- Do not add network-exposed services.
