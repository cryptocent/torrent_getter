#!/usr/bin/env bash
# Use the same explicit project and overlays for every operation.
set -euo pipefail
STACK_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
[[ -f "$STACK_DIR/.env" ]] || { echo 'Run bash full-stack/setup.sh --init first.' >&2; exit 1; }
args=(--project-directory "$STACK_DIR" --env-file "$STACK_DIR/.env" -f "$STACK_DIR/compose.yml")
# Retain the local override, including custom hardware options, if supplied.
for f in compose.override.yaml compose.override.yml; do
  if [[ -f "$STACK_DIR/$f" ]]; then
    args+=(-f "$STACK_DIR/$f")
    break
  fi
done
# Only add this built-in overlay when the private repo is configured. Existing
# override definitions remain authoritative for their custom settings.
if [[ -f "$STACK_DIR/../../eztv-torrent-getter/.env" ]]; then
  # Place the built-in extension before the local override.
  args=(--project-directory "$STACK_DIR" --env-file "$STACK_DIR/.env" -f "$STACK_DIR/compose.yml" -f "$STACK_DIR/compose.eztv.yml")
  for f in compose.override.yaml compose.override.yml; do
    if [[ -f "$STACK_DIR/$f" ]]; then args+=(-f "$STACK_DIR/$f"); break; fi
  done
fi
if [[ -f "$STACK_DIR/.env.remote" && "${MEDIA_STACK_DISABLE_REMOTE:-0}" != 1 ]]; then
  args+=(--env-file "$STACK_DIR/.env.remote" -f "$STACK_DIR/compose.remote.yml")
fi
# docker compose config does not require the daemon (useful for CI).
if [[ "${1:-}" == config ]] || docker info >/dev/null 2>&1; then
  exec docker compose "${args[@]}" "$@"
fi
exec sudo docker compose "${args[@]}" "$@"
