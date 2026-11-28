#!/usr/bin/env bash
# Idempotent local bootstrap for Aura.
#
#   ./scripts/bootstrap.sh
#
# Creates .env when missing, starts PostgreSQL and Gitea, creates the Gitea
# admin user, generates an API token, and starts the core containers.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

ENV_FILE="$ROOT/.env"

log() { printf '[aura] %s\n' "$*"; }
fail() { printf '[aura] ERROR: %s\n' "$*" >&2; exit 1; }

random_secret() {
  openssl rand -hex 24
}

set_env_value() {
  local key="$1" value="$2"
  if grep -qE "^${key}=" "$ENV_FILE" 2>/dev/null; then
    # Portable in-place replacement without requiring GNU sed flags.
    local tmp
    tmp="$(mktemp)"
    awk -v k="$key" -v v="$value" 'BEGIN{FS=OFS="="} $1==k{print k"="v; next} {print}' "$ENV_FILE" > "$tmp"
    mv "$tmp" "$ENV_FILE"
  else
    printf '%s=%s\n' "$key" "$value" >> "$ENV_FILE"
  fi
}

get_env_value() {
  local key="$1"
  grep -E "^${key}=" "$ENV_FILE" 2>/dev/null | head -1 | cut -d= -f2- || true
}

# 1. Create .env with one generated identity.
if [[ ! -f "$ENV_FILE" ]]; then
  log "creating .env from .env.example"
  cp "$ROOT/.env.example" "$ENV_FILE"
  chmod 600 "$ENV_FILE"
  set_env_value AURA_USERNAME "${AURA_USERNAME:-${USERNAME:-$(id -un)}}"
  set_env_value AURA_PASSWORD "$(random_secret)"
fi
chmod 600 "$ENV_FILE"

# Migrate a pre-identity .env: adopt the existing values so a running stack
# keeps working, then drop the per-service keys in favour of the identity.
if [[ -z "$(get_env_value AURA_USERNAME)" ]]; then
  ADOPT_USER="$(get_env_value AURA_GITEA_USER)"
  [[ -n "$ADOPT_USER" ]] || ADOPT_USER="$(get_env_value AURA_POSTGRES_USER)"
  [[ -n "$ADOPT_USER" ]] || ADOPT_USER="${USERNAME:-$(id -un)}"
  ADOPT_PASSWORD="$(get_env_value AURA_POSTGRES_PASSWORD)"
  [[ -n "$ADOPT_PASSWORD" ]] || ADOPT_PASSWORD="$(get_env_value AURA_GITEA_PASSWORD)"
  log "adopting existing credentials as the single identity (user: $ADOPT_USER)"
  set_env_value AURA_USERNAME "$ADOPT_USER"
  set_env_value AURA_PASSWORD "$ADOPT_PASSWORD"
fi

# Full name and email for the identity: explicit AURA_FULL_NAME/AURA_EMAIL
# win; otherwise pin the global git identity so later runs are stable.
if [[ -z "$(get_env_value AURA_FULL_NAME)" ]]; then
  GIT_NAME="$(git config --get user.name 2>/dev/null || true)"
  [[ -n "$GIT_NAME" ]] && set_env_value AURA_FULL_NAME "$GIT_NAME"
fi
if [[ -z "$(get_env_value AURA_EMAIL)" ]]; then
  GIT_EMAIL="$(git config --get user.email 2>/dev/null || true)"
  [[ -n "$GIT_EMAIL" ]] && set_env_value AURA_EMAIL "$GIT_EMAIL"
fi

# Keep an explicit offset in .env so every later make target agrees.
if [[ -z "$(get_env_value AURA_PORT_OFFSET)" ]]; then
  set_env_value AURA_PORT_OFFSET "${AURA_PORT_OFFSET:-100}"
fi

# shellcheck source=ports.sh
source "$ROOT/scripts/ports.sh"
COMPOSE=("$ROOT/scripts/compose.sh" aura)
GITEA_URL="http://127.0.0.1:$AURA_GITEA_HTTP_PORT"

IDENTITY_USER="$(get_env_value AURA_USERNAME)"
IDENTITY_PASSWORD="$(get_env_value AURA_PASSWORD)"
GITEA_USER="$IDENTITY_USER"
GITEA_PASSWORD="$IDENTITY_PASSWORD"
PG_USER="$(get_env_value AURA_POSTGRES_USER)"
[[ -n "$PG_USER" ]] || PG_USER="$IDENTITY_USER"
PG_PASSWORD="$(get_env_value AURA_POSTGRES_PASSWORD)"
[[ -n "$PG_PASSWORD" ]] || PG_PASSWORD="$IDENTITY_PASSWORD"

# 2. Start the database and Gitea.
log "starting PostgreSQL and Gitea"
"${COMPOSE[@]}" up -d db gitea

log "waiting for Gitea"
for _ in $(seq 1 90); do
  if curl -fsS "$GITEA_URL/api/v1/version" >/dev/null 2>&1; then
    break
  fi
  sleep 2
done
curl -fsS "$GITEA_URL/api/v1/version" >/dev/null 2>&1 \
  || fail "Gitea did not become healthy; run: make status"

# 3. Sync the PostgreSQL cluster with the identity (handles pre-existing
# data volumes: the bootstrap superuser and password only apply to a fresh
# volume, so re-align the existing superuser and ensure the gitea database).
log "syncing PostgreSQL cluster with the local identity"
"${COMPOSE[@]}" exec -T db psql -U "$PG_USER" -d aura -v pw="$PG_PASSWORD" \
  -c "ALTER ROLE :current_user WITH PASSWORD :'pw'" >/dev/null 2>&1 \
  || log "WARNING: could not sync the PostgreSQL password; continuing"
"${COMPOSE[@]}" exec -T db psql -U "$PG_USER" -d aura -tc \
  "SELECT 1 FROM pg_database WHERE datname = 'gitea'" 2>/dev/null | grep -q 1 \
  || "${COMPOSE[@]}" exec -T db psql -U "$PG_USER" -d aura \
      -c "CREATE DATABASE gitea OWNER \"${PG_USER}\"" >/dev/null 2>&1 \
  || log "WARNING: could not create the gitea database; continuing"

# 4. Create the Gitea admin user (ignore "already exists").
if [[ -n "$GITEA_PASSWORD" ]]; then
  log "ensuring Gitea admin user '$GITEA_USER'"
  GITEA_EMAIL="$(get_env_value AURA_EMAIL)"
  [[ -n "$GITEA_EMAIL" ]] || GITEA_EMAIL="${GITEA_USER}@aura.local"
  GITEA_FULL_NAME="$(get_env_value AURA_FULL_NAME)"
  GITEA_CREATE_ARGS=(--username "$GITEA_USER" --password "$GITEA_PASSWORD" --email "$GITEA_EMAIL" --admin --must-change-password=false)
  [[ -n "$GITEA_FULL_NAME" ]] && GITEA_CREATE_ARGS+=(--fullname "$GITEA_FULL_NAME")
  "${COMPOSE[@]}" exec -T --user git gitea gitea admin user create \
    "${GITEA_CREATE_ARGS[@]}" >/dev/null 2>&1 || true
fi

# 5. Generate an API token when none exists or the stored one is stale.
# A Gitea data reset removes the token rows while .env keeps the old value, so
# an existing token is only reused when Gitea still accepts it.
TOKEN="$(get_env_value AURA_GITEA_TOKEN)"
if [[ -n "$TOKEN" ]] && ! curl -fsS \
  -H "Authorization: token $TOKEN" \
  "$GITEA_URL/api/v1/user" >/dev/null 2>&1; then
  log "stored Gitea API token is no longer valid; generating a new one"
  TOKEN=""
  # A Gitea data reset also drops the registered runner token, so force a
  # fresh registration token instead of reusing the stale value.
  set_env_value AURA_RUNNER_TOKEN ""
fi
if [[ -z "$TOKEN" ]]; then
  log "generating Gitea API token"
  TOKEN_NAME="aura-api-$(date +%s)"
  TOKEN_OUTPUT="$("${COMPOSE[@]}" exec -T --user git gitea gitea admin user generate-access-token \
    --username "$GITEA_USER" \
    --token-name "$TOKEN_NAME" \
    --scopes all 2>&1 || true)"
  # Gitea prints the token as the last token-shaped word on stdout.
  TOKEN="$(printf '%s\n' "$TOKEN_OUTPUT" | grep -oE '[A-Za-z0-9_-]{30,}' | tail -1 || true)"
  if [[ -n "$TOKEN" ]]; then
    set_env_value AURA_GITEA_TOKEN "$TOKEN"
    log "Gitea API token stored in .env"
  else
    log "WARNING: could not generate an API token automatically."
    log "Create one at $GITEA_URL/user/settings/applications and set AURA_GITEA_TOKEN in .env"
  fi
fi

# 6. Generate a Gitea Actions runner registration token when missing.
RUNNER_TOKEN="$(get_env_value AURA_RUNNER_TOKEN)"
if [[ -z "$RUNNER_TOKEN" ]]; then
  RUNNER_OUTPUT="$("${COMPOSE[@]}" exec -T --user git gitea gitea actions generate-runner-token 2>&1 || true)"
  RUNNER_TOKEN="$(printf '%s\n' "$RUNNER_OUTPUT" | grep -oE '[A-Za-z0-9_-]{30,}' | tail -1 || true)"
  if [[ -n "$RUNNER_TOKEN" ]]; then
    set_env_value AURA_RUNNER_TOKEN "$RUNNER_TOKEN"
    log "Gitea Actions runner token stored in .env"
  fi
fi

# 7. Ensure everything is up.
log "starting core containers"
"${COMPOSE[@]}" up -d

log "ready (port offset $AURA_PORT_OFFSET)"
log "  Gitea:   $GITEA_URL"
log "  Next:    make backend   (terminal 1)"
log "           make web       (terminal 2)"
log "       or  make up        (background)"
