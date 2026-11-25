# Aura

Aura is a local, single-user development center for the super-individual era.
It turns a one-sentence idea into a versioned requirement, a technical
specification, adversarial reviews, an implementation, a verified pull request,
and a code review — then waits for the human to merge.

Aura orchestrates a team of role-based [Claude Code](https://claude.com/claude-code)
processes around self-hosted [Gitea](https://github.com/go-gitea/gitea), with a
unified web UI for projects, requirements, agents, skills, MCP servers, runs, and
global settings.

Aura is also a **harness builder**: it packages a skill, its MCP servers,
knowledge datasets, contracts, and golden evaluation cases into a
self-contained harness, exported as a deterministic, statically validated zip.

## What it does

1. Create a project. Aura creates a public Gitea repository on the local-only
   instance, with a documented
   layout and, optionally, a small Python web starter.
2. Describe a requirement in plain language. Aura writes version 1 of the
   requirement into Git and records it in PostgreSQL.
3. Run the pipeline:
   - **refine** — a Business Analyst agent rewrites the idea into a structured,
     testable requirement.
   - **spec** — an Architect agent writes an implementation-ready technical
     specification.
   - **challenge** — risk, test, and architecture reviewers attack the spec in
     parallel and produce severity-ranked findings with concrete test data.
   - **consolidate** — the Architect resolves or records every finding.
   - **implement** — a Developer agent implements the change on a feature branch;
     Aura pushes it and opens a pull request.
   - **verify** — a Quality Engineer agent runs the tests and a live smoke check,
     writes a report, and Aura posts a Gitea commit status.
   - **code_review** — a Code Reviewer agent reviews the diff; Aura posts the
     review as a pull request comment.
4. Aura pauses at **awaiting merge**. The human reviews the pull request, CI
   status, and code review, then merges or rejects. Nothing is auto-merged.
   Merging marks the requirement **done**; that delivery cycle is terminal.
   Create a new requirement for follow-up work.

Every agent run is a separate Claude Code process. Its structured events are
streamed to the UI and persisted, with the exit code, session ID, cost, and
per-model token usage. Model prices are configured in **Settings → Model
pricing** (USD per 1M tokens); configured prices override the cost reported by
Claude Code. The requirement page shows the total cost and tokens for the
pipeline run, plus per-stage costs.

The stage order is fixed for the coding pipeline. You can run a single stage
from the requirement page, cancel a running pipeline, or cancel an individual
agent run from **Runs**. A requirement can instead run a skill pipeline
template that produces a report without code; see **Pipeline templates**.
Pause/resume is not implemented.

## Architecture

```
React 19 + Vite + TypeScript
        |
        | REST /api/* + WebSocket /api/ws/*
        v
FastAPI (Python 3.12)
  |-- PostgreSQL (projects, requirements, versions, runs, events, settings)
  |-- Gitea API (repositories, pull requests, comments, commit statuses)
  |-- Claude Code CLI subprocesses (one per agent run)
  |-- per-run Git clones under var/workspaces
  |-- skill library under skills/ and ~/.claude/skills/
  v
Docker Compose
  |-- PostgreSQL 16 (pgvector image)
  |-- Gitea
  |-- Gitea Actions runner (profile "actions", started by make up)
  |-- RAGFlow v1.0.0-rc2 (Elasticsearch, MySQL, MinIO, Kvrocks, NATS, ClickHouse)
```

Design and planning notes live in `docs/superpowers/`, which is intentionally
gitignored: they are local working documents, not part of the product history.

## Prerequisites

- macOS or Linux with Docker Desktop / Docker Engine
- Python 3.12 (managed through `uv`)
- Node.js 20+ and `pnpm`
- Claude Code CLI installed and authenticated (`claude -p "hello"` must work)
- Git

## Quick start

```sh
make bootstrap   # generate .env, start PostgreSQL + Gitea, create admin + token
make up          # start backend, frontend, and the Gitea Actions runner
```

Open <http://127.0.0.1:5273>.

Aura adds `AURA_PORT_OFFSET` (default `100`) to every host-published port, so
it can run alongside other local stacks that already use 8000, 8080, 5173, and
similar ports. Run `make ports` to print the effective ports. Set
`AURA_PORT_OFFSET=200` in `.env` (or the shell) to shift them again; local URLs
stored in the database follow the offset at read time, so no migration is
needed. Container-internal ports never change.

## First-run onboarding

On the first launch, Aura checks whether your local identity is mapped to
Gitea. Until it is, the dashboard stays locked and a setup wizard is shown:

1. **Gitea identity** — username (defaults to your OS user), full name, and
   primary email. Aura creates or updates the Gitea account.
2. **SSH authentication** — reuse an existing `~/.ssh/*.pub` key or generate an
   ed25519 key, then register it with Gitea.
3. **Git identity** — align the global `git config user.name` and `user.email`
   with the Gitea primary email.
4. **Knowledge base** — point Aura at the local RAGFlow v1.0.0-rc2 API and
   choose one tenant account. The email defaults to your local Git email; the
   password defaults to `AURA_GITEA_PASSWORD` and can be changed later in
   Settings. Leave the API key empty to let Aura log in or register that account
   and create a key, or paste a key created in the RAGFlow UI. Use the same
   account in the RAGFlow UI so the datasets you create there are visible to
   Aura.
5. **Finish** — Aura validates every step, including RAGFlow health, and
   unlocks the dashboard.

The Gitea password is `AURA_GITEA_PASSWORD` in `.env`. It is a random
48-character hex string generated by `openssl rand -hex 24` — plaintext, not a
base64 value or hash. RAGFlow reuses that password for its tenant account by
default. Aura does not keep a separate RAGFlow admin account; it uses the one
tenant account configured in the database. Changing the RAGFlow password in
Aura does not rewrite the password stored inside RAGFlow; update both to the
same value. The wizard can be re-run from **Settings → Onboarding**; this resets
only Aura's onboarding gate, not your Gitea or RAGFlow accounts.

**Gitea and RAGFlow UI languages** can be set under
**Settings → External service languages**. The values come from
`AURA_GITEA_LANGUAGE` and `AURA_RAGFLOW_LANGUAGE` in `.env` as initial defaults
and remain editable. Changing them in Settings updates the configured accounts
immediately; Gitea's instance default (`DEFAULT_LANG`) uses
`AURA_GITEA_LANGUAGE` on container restart.

Useful commands:

| Command | Purpose |
| --- | --- |
| `make up` | Bootstrap and start everything, including the Actions runner, in the background |
| `make down` | Stop backend and frontend (containers keep running) |
| `make containers-down` | Stop all Aura/RAGFlow containers (volumes persist) |
| `make status` | Show process and container status |
| `make ports` | Print every effective host port (base + offset) |
| `make db-admin` | Start the pgweb database browser (default http://127.0.0.1:8181) |
| `make purge-volumes` | Delete all Aura/RAGFlow named volumes (prompts; irreversible) |
| `make migrate` | Apply database migrations |
| `make backend` | Apply migrations, then run the backend with reload |
| `make web` | Run the frontend in the foreground |
| `make infra-down` | Alias of `make containers-down` |
| `make check` | Backend lint + tests, frontend typecheck + build |
| `make rag-up` | Start the RAGFlow v1.0.0-rc2 knowledge base |
| `make rag-down` | Stop RAGFlow (volumes persist) |
| `make rag-logs` | Follow the RAGFlow server logs |
| `make actions-up` | Start/restart the Gitea Actions runner (also started by `make up`) |

## Database migrations

Aura uses Alembic with one linear migration chain. `make up`, `make backend`,
and `scripts/dev.sh` apply pending migrations before starting uvicorn. A
directly launched `uvicorn` does not create tables; if the schema is not at the
current revision, startup fails with a message telling you to run `make migrate`.

```sh
make migrate                                      # upgrade to head
cd backend && uv run python -m aura.migrate current
cd backend && uv run python -m aura.migrate check  # models vs database drift
```

After changing `models.py`, generate and review a migration:

```sh
cd backend
uv run alembic -c alembic.ini revision --autogenerate -m "describe the change"
# review src/aura/alembic/versions/<rev>_<slug>.py
make migrate
```

The chain starts with a baseline `0001_initial` that creates the schema as it
existed at the reset, followed by incremental revisions for later changes
(`0002_skill_pipelines`, `0003_pipeline_template_yaml`, `0004_export_bundles`).
Fresh databases apply them with `upgrade head`. Add a new migration for future
changes instead of editing an applied revision.

## Ports

Every host-published port is its classic base plus `AURA_PORT_OFFSET`
(default `100`). `make ports` prints the effective values, and
`scripts/ports.sh` is the single source of truth for shell scripts and make
targets. Only host mappings move; container-internal ports such as Gitea's
`gitea:3000` or RAGFlow's `es01:1200` stay fixed.

| Service | Base | Default (offset 100) |
| --- | --- | --- |
| Web UI | 5173 | <http://127.0.0.1:5273> |
| Backend | 8000 | <http://127.0.0.1:8100> (OpenAPI at `/docs`) |
| Gitea | 3000 | <http://127.0.0.1:3100> |
| Gitea SSH | 2222 | `ssh://git@127.0.0.1:2322` |
| PostgreSQL | 5433 | `127.0.0.1:5533` |
| Database browser (pgweb) | 8081 | <http://127.0.0.1:8181> |
| RAGFlow UI | 8080 | <http://127.0.0.1:8180> |
| RAGFlow API | 9380 | <http://127.0.0.1:9480> |
| RAGFlow admin | 9381 | <http://127.0.0.1:9481> |
| RAGFlow MCP (SSE) | 9382 | <http://127.0.0.1:9482/sse> |
| RAGFlow MySQL | 3307 | `127.0.0.1:3407` |
| RAGFlow Elasticsearch | 1200 | `127.0.0.1:1300` |
| RAGFlow MinIO | 9000 | `127.0.0.1:9100` (console 9101) |

Use the make targets (or `scripts/compose.sh aura|ragflow`) rather than calling
`docker compose` directly so the Docker stacks and the application agree on the
offset. After changing `AURA_PORT_OFFSET`, run `make up` (or `make bootstrap`)
so Docker recreates the containers with the new host mappings.

## Named volumes and destructive reset

Persistent data lives in named Docker volumes:

- Aura: PostgreSQL (`aura_aura_pg_data`), Gitea (`aura_aura_gitea_data`), and
  the Actions runner (`aura_aura_runner_data`).
- RAGFlow: MySQL, MinIO, Elasticsearch, ClickHouse, Kvrocks, NATS, and the
  optional profile databases, plus `ragflow_logs`.

Configuration files, init SQL, entrypoint scripts, and the Docker socket remain
bind-mounted because they are code/config, not data. `make containers-down`
stops every Aura and RAGFlow container, including optional profiles; all named
volumes survive. `make down` stops only the backend/frontend processes.

`make purge-volumes` stops the app processes and permanently deletes every
Aura/RAGFlow named volume. It lists the exact volumes, warns that the database,
Gitea repositories, RAGFlow datasets, and run data will be lost, and requires
typing `DELETE`. Unrelated Docker volumes on the host are not touched. After it
runs, `make up` recreates empty services and onboarding starts from scratch.

## Database browser

`make db-admin` starts `db-admin`, the open-source
[pgweb](https://github.com/sosedoff/pgweb) PostgreSQL browser, at
<http://127.0.0.1:8181>. It connects to the `aura` database automatically and
supports table listing, row inspection, and SQL queries. The sidebar
**Database** link and **Settings → Database browser** open it in a new tab.

The container is bound to loopback and uses the same
`AURA_POSTGRES_PASSWORD` as the application. It has read/write access, so take a
backup before running destructive SQL.

## First walkthrough

1. Open **Projects** and create a project. Choose the **Python web starter** to
   give agents a runnable FastAPI skeleton, or **Blank** to let the architect
   choose the stack.
2. Open the project, create a requirement, and write the idea in plain language.
   For example: “A public content site with pages and comments stored in the
   database.”
3. On the requirement page, click **Run full pipeline**. Watch the stage
   timeline and open **View logs** to see the Claude Code stream.
4. When the pipeline reaches **Awaiting merge**, open the pull request link,
   inspect the diff and verification report, then click **Merge pull request**
   or **Reject**. Once merged, the requirement is delivered and the page no
   longer offers pipeline runs; create a new requirement for follow-up work.

The same actions are available stage-by-stage with **Run this stage** before
the requirement is delivered.

## Configuration

Aura reads configuration in this order:

1. Process environment variables (`AURA_*`)
2. Values saved in the database from **Settings**
3. `.env` values generated by `make bootstrap`
4. Built-in defaults

`scripts/bootstrap.sh` generates `.env` with random PostgreSQL and Gitea
passwords and a Gitea API token. The file is chmod 600 and gitignored. The
Settings page shows each value's source and refuses to edit values pinned by the
process environment.

Important keys:

| Key | Meaning |
| --- | --- |
| `AURA_PORT_OFFSET` | Added to every host-published port (default `100`; see [Ports](#ports)) |
| `AURA_GITEA_URL` | Gitea base URL (default `http://localhost:3000` + offset) |
| `AURA_GITEA_TOKEN` | API token generated by bootstrap |
| `AURA_DATABASE_URL` | Async PostgreSQL URL (host port 5433 + offset) |
| `AURA_CLAUDE_BIN` / `claude_bin` | Claude Code executable |
| `AURA_DEFAULT_MODEL` / `default_model` | Optional model override for all agents |
| `AURA_PERMISSION_MODE` | Claude Code permission mode |
| `AURA_MAX_CONCURRENT_RUNS` | Parallel agent process limit (default 3) |
| `AURA_MAX_BUDGET_USD` | Per-run budget cap |
| `AURA_WORKSPACE_DIR` | Per-run clone root (`var/workspaces`) |
| `AURA_DATABASE_ADMIN_URL` / `database_admin_url` | pgweb URL shown in the sidebar (default `http://127.0.0.1:8081` + offset) |
| `AURA_GITEA_LANGUAGE` | Initial Gitea UI language (`en-US`, `zh-CN`, `zh-TW`; default `en-US`) |
| `AURA_RAGFLOW_LANGUAGE` | Initial RAGFlow UI language (`en`, `zh-Hans`, `zh-Hant`; default `en`) |
| `AURA_RAGFLOW_URL` | RAGFlow API URL (default `http://127.0.0.1:9380` + offset) |
| `AURA_RAGFLOW_API_KEY` | RAGFlow API key, stored in the database after onboarding |
| `AURA_RAGFLOW_ACCOUNT_EMAIL` / `AURA_RAGFLOW_ACCOUNT_PASSWORD` | Single tenant account used to create the API key (email defaults to the local Git email; password defaults to `AURA_GITEA_PASSWORD`) |
| `AURA_RAGFLOW_MCP_URL` | RAGFlow standalone MCP SSE endpoint (default `http://127.0.0.1:9382/sse` + offset) |
| `AURA_ANTHROPIC_BASE_URL` / `AURA_ANTHROPIC_AUTH_TOKEN` | Optional Claude Code provider endpoint and token |
| `AURA_ANTHROPIC_MODEL` / `AURA_ANTHROPIC_DEFAULT_*_MODEL` | Optional provider model aliases |
| `AURA_CLAUDE_CODE_SUBAGENT_MODEL` / `AURA_CLAUDE_CODE_EFFORT_LEVEL` | Optional Claude Code runtime tuning |

Local URL values may keep their classic ports in `.env` or in the database.
Aura rewrites any URL whose host is `127.0.0.1`, `localhost`, or `::1` onto the
offset port when it reads the setting, so changing `AURA_PORT_OFFSET` never
requires editing stored URLs. Remote URLs are left untouched. Because the
environment and database layers are both rebased, a value saved during
onboarding also follows the offset.

## Skills and MCP

- **Skills** are discovered from three roots, highest precedence first:
  `.claude/skills/<name>/` in the Aura project (project-scoped
  `npx skills add`), `~/.claude/skills/<name>/` (global `npx skills add -g`),
  and `skills/<name>/` (Aura built-in). Built-in skills are editable in the UI.
  Project and user skills installed outside Aura are listed but read-only;
  manage them with `npx skills`:

  ```sh
  npx skills add cliver-project/cliver-playbook --skill <name>
  npx skills add cliver-project/cliver-playbook --skill <name> -g
  ```

  Each agent profile selects the skills it activates; Aura symlinks them into
  the run's `.claude/skills/` directory.
- **MCP servers** are defined in the UI (stdio, HTTP, or SSE). Their settings
  live in the database; placeholders such as `{{ragflow_api_key}}` are resolved
  at run time. Aura writes a temporary config **outside the cloned repository**
  containing only the servers selected on the agent profile, passes it with
  `--mcp-config` and `--strict-mcp-config`, and deletes it after the run.
- **RAGFlow** is a first-class service. `make up` starts the v1.0.0-rc2 stack
  alongside PostgreSQL/Gitea; `make rag-up` starts it alone. The first-run
  wizard creates the tenant account and API key, stores `ragflow_url`,
  `ragflow_api_key`, and `ragflow_account_email` in the database, and the
  Knowledge page lists datasets. Settings also expose `ragflow_mcp_url`.
  RAGFlow v1.0.0-rc2 is a Go backend; on macOS it runs under Docker's amd64
  emulation. With the default offset the RAGFlow UI is at
  <http://127.0.0.1:8180>, the API at <http://127.0.0.1:9480>, and the
  standalone MCP SSE endpoint at <http://127.0.0.1:9482/sse>.
- **Knowledge retrieval** is agent-driven. The built-in `knowledge-base` skill
  and stage prompts tell refine/spec/challenge agents to call
  `ragflow_retrieval`; projects can bind specific datasets, and an empty binding
  lets the agent list and search all datasets visible to the tenant.
- **Model provider** environment values are configured globally in Settings and
  can be overridden per agent with `KEY=VALUE` lines on the agent profile. This
  lets a local DeepSeek/Anthropic-compatible endpoint drive Claude Code without
  changing the shell environment.

## Pipeline templates

Not every requirement needs code. A **pipeline template** runs an ordered list
of skills with cliver-core inside the Aura backend and produces a report — no
branch, pull request, or merge. The seeded `idea-report` template turns a
business idea into `docs/reports/<REQ>/*.md`: market analysis, competitor scan,
unit economics, and a final business report.

- **Authoring format.** Templates are edited with a form on the Pipelines page
  and stored as canonical YAML in the `pipeline_templates` table. A template
  declares `name`, `runner: cliver`, `tools`, `mcp`, `commit`,
  `result_status`, optional `notes`, and an ordered `steps` list. Each step
  names a skill and a deliverable path template. Built-in seed files remain
  Markdown in `pipelines/<name>/PIPELINE.md`; Aura converts them to YAML when
  seeding.
- **Storage and seeding.** Templates are stored in the `pipeline_templates`
  table. On startup, Aura seeds any `pipelines/*/PIPELINE.md` whose name is not
  yet in the database; built-in rows are editable in the UI afterwards. Editing
  a row does not rewrite the Markdown seed. The `0003` data migration converts
  pre-existing Markdown rows to YAML.
- **UI.** The **Pipelines** page lists every template with its source, steps,
  tools, MCP scope, and validation errors. Create and edit use a form builder:
  metadata fields with dropdowns for runner, tools, MCP scope, and result
  status, plus a step editor whose skill field lists enabled skills. Delete,
  rename, reset, and version history are not implemented. **Skills remain
  filesystem-backed**; manage skills with `npx skills` or the built-in
  `skills/` directory.
- **Running.** On a requirement page choose a template in the selector next to
  **Run full pipeline**, or leave it on **Coding pipeline** for the classic
  Claude Code flow. Skill runs show their own stages and per-step outputs; the
  merge/reject actions are code-pipeline only. A requirement with a finished
  skill run ends as **reported**.
- **Outputs.** Every successful step is stored as an Aura artifact (`report`
  for the final step, `pipeline_step` otherwise). With `commit: true`, the
  final report is committed to the project's default branch — there is no pull
  request. The run header links the resulting commit.
- **Search MCP prerequisite.** Research steps get real web search only through
  an MCP server configured on the **MCP** page. There is no hard-coded search
  vendor. `mcp: all` passes every enabled server; naming servers in the
  template restricts the run to those servers and fails fast when one is
  missing or disabled.
- **cliver settings.** Skill-pipeline model calls use cliver-core, never a
  provider SDK. **Settings → Skill pipelines (cliver)** configures a provider
  preset (`deepseek`, `deepseek-anthropic`, `minimax-anthropic`, `glm`,
  `glm-anthropic`), a custom Anthropic/OpenAI endpoint, or Auto to reuse the
  Claude Code Anthropic-compatible credentials. Runs share the max budget,
  concurrency, and timeout settings; cost reporting uses the model pricing
  table.
- **Budget.** The per-run budget is best effort: each step checks the budget
  before it starts, so the final step can overshoot. A model without a
  configured price cannot be budgeted.
- **Transports.** cliver-core supports stdio and streamable HTTP MCP servers.
  RAGFlow's seeded MCP endpoint is SSE, so v1 skill pipelines do not receive
  RAGFlow knowledge; the server is skipped under `mcp: all` and rejected when
  named explicitly.

## Harness builder

Aura is a harness builder. The **Harnesses** page (`/harness`) lists your
harness projects and their export history; each harness is a self-contained,
statically validated package that an enterprise agent can run without Aura
installed. Built-in recipes are internal seeds: the UI lists harness projects,
not built-in recipes, and new projects clone an existing harness project.

- **Harness projects.** A harness is a project kind with its own pipeline.
  Create one from the **Projects** page (**Harness project** kind,
  `harness-builder` pipeline) or from **Create harness** (`/harness/new`).
  Aura initializes a Gitea repository, clones an existing harness project into
  it (or materializes a built-in seed under the project's own name), checks out
  the working copy at `var/bundles/<name>/`, and routes the project to
  `/harness/:name`. Every builder save, validation, and eval run is committed
  and pushed, so the repository records the whole build process and its eval
  data.
- **Build in the UI.** The wizard walks through basics, input and result
  contracts, `SKILL.md`, the harness pipeline, a bundled MCP server, and golden
  evals; each step can be saved and reopened. Validation (`/harness/:name`)
  runs the recipe check and the package checker, shows the result, and marks
  the record stale after external edits. **Run evals** executes the harness's
  `scripts/run_evals.py` and shows passed and failed cases, per-case failures,
  and runner output. The **MCP** tab shows each bundled server's transport,
  endpoint, standalone launch command, tools, resources, and prompts, plus
  copyable WorkBuddy, Codex, and generic streamable HTTP client
  configurations. Built-in seeds stay read-only; a harness project is
  editable.
- **Locations.** Export recipes live under `bundles/<name>/` (built-in) and
  `var/bundles/<name>/` (owner-private, overriding a built-in recipe with the
  same name). Knowledge datasets live under `knowledge/<name>/` (shared) and
  `var/knowledge/<name>/` (owner-private, taking precedence); a recipe may also
  carry recipe-local knowledge under `<recipe>/knowledge/`.
- **What an export contains.** One export copies `SKILL.md`, `mcp.json`,
  scripts, references, contracts, knowledge, eval examples, bundled local MCP
  server source, and `references/provenance.json` into a deterministic zip.
  Generated servers get a stdio launch entry in `mcp.json` and
  `source_type: "generated"` in provenance. Servers that expose a FastAPI
  router also get `integrations/` with WorkBuddy, Codex, and generic HTTP
  configurations. The packaged `scripts/check_package.py` and a secret scan
  validate the package statically.
- **Storage.** Packages are written to `var/exports/<bundle-id>.zip` with a
  `.sha256` sidecar; the export history keeps the checksum and manifest, and
  the same inputs always produce the same checksum.
- **Built-in seeds.** `product-attribute-structuring` pins Docling to local
  conversion (`docling-mcp[local]==2.2.1`) and uses the
  `amazon-us-eu-apparel` knowledge dataset to structure supplier copy or OCR
  text into Amazon apparel product records. `image-cutout-white-background`
  is the end-to-end builder example: its skill asks the user for an image,
  target width and height, and DPI; a self-contained FastAPI MCP server
  (`mcp_servers/image_cutout/`) cuts out the subject and renders an RGB PNG on
  an exact `#FFFFFF` background with no semi-transparent fringe. The server
  exposes a FastAPI router for `include_router`, a standalone app for
  `uvicorn`, and a stdio entry point; authentication belongs to the host app.
  Five golden evals check dimensions, DPI, exact white, and subject pixels.
  Seeds are not listed in the UI; creating a project with a seed's name
  materializes it as a private harness project.
- **Self-validating.** The built-in harness ships `scripts/run_evals.py`.
  Replay mode runs offline: it validates the package, executes every
  deterministic step, replays the expected agent outputs and any recorded
  non-text extraction, validates every step against its contract, compares the
  final record, and verifies evidence quotes against the extracted text or a
  table row and against each attribute's raw text. Live mode delegates agent
  and non-text tool steps to
  owner-supplied runtime commands, replays any step without a matching command,
  and compares the final constraints.
- **Aura never executes the exported flow.** Export only reads recipe, skill,
  and knowledge files, writes the package, and records history; it does not run
  the skill or call MCP tools. The packaged eval runner is run by the owner or
  the enterprise, not by Aura.

## Security posture

- Every service binds to `127.0.0.1`; nothing is exposed to the network.
- There is one human user and no authentication, roles, or permissions. This is
  deliberate.
- Gitea registration is disabled and a single admin account is created locally.
- Secrets stay in `.env` or the database and are masked in API responses and the
  UI. Agent commands and logs redact token values.
- **Agents run with the local user's full privileges** because Claude Code needs
  to execute commands in the workspace. This is acceptable only on a trusted
  single-user machine. Do not run Aura on a shared host or with untrusted
  repository content. Sandboxing is a roadmap item.
- Agents never merge. The human is the only actor who can merge or reject.
- Prompt injection from repository content is possible. Mitigations: fresh clone
  per run, manual diff review, manual merge, and no secret exposure in prompts.

## Troubleshooting

- **Gitea is restarting:** check `./scripts/compose.sh aura logs gitea`. The
  container's system SSH daemon occupies port 22; Aura's built-in Gitea SSH
  server listens on 2223 inside the container and is published on host port
  2222 + `AURA_PORT_OFFSET` (2322 by default).
- **Claude runs fail immediately:** verify `claude -p "reply OK"` works in the
  same shell that starts the backend. The backend inherits its environment.
- **A pipeline is stuck:** use the requirement page's **Cancel pipeline** action.
  On backend restart, stale running rows are reconciled to failed so the
  requirement can be retried.
- **Token generation failed during bootstrap:** run `make ports` to find the
  Gitea port (3100 by default), create a token at
  `/user/settings/applications` there, set `AURA_GITEA_TOKEN` in `.env`, then
  restart the backend.
- **Gitea returns 401 "user does not exist":** the token in `.env` was issued
  by a previous Gitea database, for example after the data volume was
  recreated. `make bootstrap` now checks the stored token and regenerates it
  (and the Actions runner registration token) when Gitea rejects it; restart
  the backend afterwards to reload `.env`.
- **Gitea Actions runs stay "waiting":** the runner is started by `make up`
  (or alone with `make actions-up`) and processes one job at a time. If its
  logs report `runner registration token not found`, the token predates the
  current Gitea database: run `make bootstrap` (which refreshes it when the API
  token is stale) and then `make actions-up` again.
- **Port conflict:** set `AURA_PORT_OFFSET` in `.env` (for example `200`) and
  restart. Every make target, container host mapping, local URL, and the Vite
  dev server follows it; no other file needs editing.
- **Backend says the schema is not managed by Alembic:** run `make migrate`.
  The startup guard refuses to serve traffic against an unmigrated database.

## Development

```sh
make install
make check
```

Backend tests: `cd backend && uv run pytest -q`.
Frontend typecheck/build: `cd frontend && pnpm typecheck && pnpm build`.

## License

Private personal project. See `LICENSE`.
