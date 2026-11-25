#!/usr/bin/env bash
# Compute every host-published port Aura uses.
#
# AURA_PORT_OFFSET (default 100) is added to the classic local port of every
# service: the API, the Vite dev server, Postgres, and Gitea. Container-
# internal ports never change, so service-to-service URLs such as gitea:3000
# stay intact.
#
# Source this file from shell scripts and Makefile recipes:
#   source "$ROOT/scripts/ports.sh"
# or read one value:
#   ./scripts/ports.sh --get AURA_BACKEND_PORT
#   ./scripts/ports.sh --print
#
# The offset comes from the shell environment first, then from
# $AURA_PORTS_ENV_FILE (default: <repo>/.env), then from the default 100.

_aura_ports_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
_aura_ports_env_file="${AURA_PORTS_ENV_FILE:-$_aura_ports_root/.env}"

_aura_ports_executed=0
if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  _aura_ports_executed=1
fi

_aura_ports_fail() {
  echo "$*" >&2
  if (( _aura_ports_executed )); then
    exit 2
  fi
  return 2
}

if [[ -z "${AURA_PORT_OFFSET:-}" && -f "$_aura_ports_env_file" ]]; then
  _aura_offset_line="$(
    grep -E '^[[:space:]]*(export[[:space:]]+)?AURA_PORT_OFFSET[[:space:]]*=' \
      "$_aura_ports_env_file" | tail -n 1 || true
  )"
  if [[ -n "$_aura_offset_line" ]]; then
    _aura_offset_value="${_aura_offset_line#*=}"
    _aura_offset_value="${_aura_offset_value%%#*}"
    _aura_offset_value="$(printf '%s' "$_aura_offset_value" | tr -d '[:space:]')"
    _aura_offset_value="${_aura_offset_value%\"}"
    _aura_offset_value="${_aura_offset_value#\"}"
    _aura_offset_value="${_aura_offset_value%\'}"
    _aura_offset_value="${_aura_offset_value#\'}"
    AURA_PORT_OFFSET="$_aura_offset_value"
  fi
fi

AURA_PORT_OFFSET="${AURA_PORT_OFFSET:-100}"
if [[ ! "$AURA_PORT_OFFSET" =~ ^[0-9]+$ ]]; then
  _aura_ports_fail "AURA_PORT_OFFSET must be a non-negative integer (got: $AURA_PORT_OFFSET)"
fi
AURA_PORT_OFFSET=$((10#$AURA_PORT_OFFSET))
if (( AURA_PORT_OFFSET > 40000 )); then
  _aura_ports_fail "AURA_PORT_OFFSET must be between 0 and 40000 (got: $AURA_PORT_OFFSET)"
fi
export AURA_PORT_OFFSET

# Aura application hosts.
export AURA_BACKEND_PORT=$((8000 + AURA_PORT_OFFSET))
export AURA_FRONTEND_PORT=$((5173 + AURA_PORT_OFFSET))
export AURA_POSTGRES_PORT=$((5433 + AURA_PORT_OFFSET))
export AURA_DB_ADMIN_PORT=$((8081 + AURA_PORT_OFFSET))
export AURA_GITEA_HTTP_PORT=$((3000 + AURA_PORT_OFFSET))
export AURA_GITEA_SSH_PORT=$((2222 + AURA_PORT_OFFSET))

_AURA_PORT_VARS=(
  AURA_BACKEND_PORT
  AURA_FRONTEND_PORT
  AURA_POSTGRES_PORT
  AURA_DB_ADMIN_PORT
  AURA_GITEA_HTTP_PORT
  AURA_GITEA_SSH_PORT
)

if (( _aura_ports_executed )); then
  case "${1:-}" in
    --get)
      _aura_key="${2:-}"
      _aura_known=" AURA_PORT_OFFSET ${_AURA_PORT_VARS[*]} "
      if [[ -z "$_aura_key" || "$_aura_known" != *" $_aura_key "* ]]; then
        _aura_ports_fail "unknown port key: ${_aura_key:-<empty>}"
      fi
      eval "printf '%s\n' \"\${$_aura_key}\""
      ;;
    --print)
      printf 'AURA_PORT_OFFSET=%s\n' "$AURA_PORT_OFFSET"
      for _aura_key in "${_AURA_PORT_VARS[@]}"; do
        eval "printf '%s=%s\n' \"$_aura_key\" \"\${$_aura_key}\""
      done
      ;;
    --help | -h | "")
      echo "Usage: $0 [--get KEY | --print]"
      echo "Host ports are the classic port plus AURA_PORT_OFFSET (default 100)."
      ;;
    *)
      _aura_ports_fail "unknown argument: $1 (try --help)"
      ;;
  esac
fi
