#!/bin/sh
set -eu
CLOUDFLARE_API_TOKEN="$(cat /run/secrets/jellyfin_cloudflare_token)"
test -n "$CLOUDFLARE_API_TOKEN"
export CLOUDFLARE_API_TOKEN
exec caddy run --config /etc/caddy/Caddyfile --adapter caddyfile
