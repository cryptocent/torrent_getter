#!/usr/bin/env bash
# The sister repo is private; never copy its source or credentials into this public repo.
set -euo pipefail
STACK_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
EZTV_DIR="$(realpath -m "$STACK_DIR/../../eztv-torrent-getter")"
if [[ ! -d "$EZTV_DIR" ]]; then
  git clone https://github.com/cryptocent/eztv-torrent-getter.git "$EZTV_DIR"
fi
[[ -f "$EZTV_DIR/Dockerfile" && -f "$EZTV_DIR/.env.example" ]] || { echo "Invalid EZTV checkout: $EZTV_DIR" >&2; exit 1; }
if [[ ! -f "$EZTV_DIR/.env" ]]; then
  umask 077
  cp "$EZTV_DIR/.env.example" "$EZTV_DIR/.env"
  python3 - "$EZTV_DIR/.env" <<'PY'
import pathlib, secrets, sys
p = pathlib.Path(sys.argv[1])
s = p.read_text()
s = s.replace('CHANGE_THIS_TO_A_LONG_RANDOM_SECRET', secrets.token_hex(32))
s = s.replace('CHANGE_THIS_TO_ANOTHER_LONG_RANDOM_SECRET', secrets.token_hex(32))
s = s.replace('CHANGE_THIS_TO_YOUR_QBIT_WEBUI_PASSWORD', '')
p.write_text(s)
PY
  echo "Created private EZTV settings. Set QBIT_PASSWORD in $EZTV_DIR/.env after configuring qBittorrent."
fi
