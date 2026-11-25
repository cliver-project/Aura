#!/usr/bin/env bash
# Run Docker Compose with Aura's host port offset applied.
#
#   ./scripts/compose.sh aura <compose args...>
#
# The offset is read by scripts/ports.sh. Container-internal ports are not
# changed; only the host side of each published port moves.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

# shellcheck source=ports.sh
source "$ROOT/scripts/ports.sh"

target="${1:-}"
if (( $# > 0 )); then
  shift
fi

case "$target" in
  aura)
    exec docker compose "$@"
    ;;
  *)
    echo "usage: $0 {aura} [docker compose args...]" >&2
    exit 2
    ;;
esac
