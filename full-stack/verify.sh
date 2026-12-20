#!/usr/bin/env bash
# Validate internal service reachability and qBittorrent authentication. No
# downloads are submitted and no app settings are changed.
set -euo pipefail
STACK_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
dc() { bash "$STACK_DIR/compose.sh" "$@"; }
dc ps
dc exec -T torrent_getter python - <<'PY'
import os
import sys
import requests

checks = {
    'Jellyfin': 'http://jellyfin:8096/health',
    'Seerr': 'http://jellyseerr:5055/',
    'Torrent Getter': 'http://torrent_getter:5000/',
    'Torrent Getter RSS': 'http://torrent_getter:5000/rss/movies.xml',
    'Radarr': 'http://radarr:7878/',
    'Sonarr': 'http://sonarr:8989/',
    'Prowlarr': 'http://prowlarr:9696/',
    'iQbit': 'http://iqbit:8081/',
    'Bazarr': 'http://bazarr:6767/',
    'Uptime Kuma': 'http://uptime-kuma:3001/',
    'FastChannels': 'http://fastchannels:5523/admin/',
}
failed = False
for app, url in checks.items():
    try:
        r = requests.get(url, timeout=10, allow_redirects=False)
        if r.status_code >= 500 or r.status_code == 404:
            raise RuntimeError(f'HTTP {r.status_code}')
        print(f'PASS {app}: HTTP {r.status_code}')
    except (requests.RequestException, RuntimeError):
        print(f'FAIL {app}: not ready or unreachable')
        failed = True

root = os.environ.get('QBIT_URL', '').rstrip('/')
password = os.environ.get('QBIT_PASSWORD', '')
if not root or not password or len(os.environ.get('APP_SECRET_KEY', '')) < 32:
    print('FAIL Torrent Getter: configure QBIT_URL, QBIT_PASSWORD and a strong APP_SECRET_KEY')
    failed = True
else:
    try:
        with requests.Session() as client:
            client.trust_env = False
            headers = {'Origin': root, 'Referer': root + '/'}
            r = client.post(root + '/api/v2/auth/login', headers=headers, data={
                'username': os.environ.get('QBIT_USERNAME', 'admin'), 'password': password
            }, timeout=10, allow_redirects=False)
            if not (r.status_code == 204 or (r.status_code == 200 and r.text.strip() == 'Ok.')):
                raise RuntimeError('login failed')
            r = client.get(root + '/api/v2/torrents/categories', headers=headers, timeout=10, allow_redirects=False)
            r.raise_for_status()
            categories = r.json()
            category = os.environ.get('QBIT_MOVIES_CATEGORY', 'MOVIES')
            if category not in categories:
                raise RuntimeError('movie category missing')
            print('PASS Torrent Getter: qBittorrent login and movie category')
    except (requests.RequestException, RuntimeError, ValueError):
        print('FAIL Torrent Getter: verify qBittorrent credentials, category and WebUI settings')
        failed = True
sys.exit(int(failed))
PY

if dc config --services | grep -qx eztv_getter; then
  dc exec -T eztv_getter python - <<'PY'
import os
import requests
import sys

try:
    r = requests.get('http://127.0.0.1:5000/', timeout=10)
    r.raise_for_status()
    root = os.environ['QBIT_URL'].rstrip('/')
    password = os.environ.get('QBIT_PASSWORD', '')
    if not password:
        raise RuntimeError()
    with requests.Session() as client:
        client.trust_env = False
        headers = {'Origin': root, 'Referer': root + '/'}
        r = client.post(root + '/api/v2/auth/login', headers=headers, data={
            'username': os.environ.get('QBIT_USERNAME', 'admin'), 'password': password
        }, timeout=10, allow_redirects=False)
        if not (r.status_code == 204 or (r.status_code == 200 and r.text.strip() == 'Ok.')):
            raise RuntimeError()
        r = client.get(root + '/api/v2/torrents/categories', headers=headers, timeout=10, allow_redirects=False)
        r.raise_for_status()
        if os.environ.get('QBIT_CATEGORY', 'TV SHOWS') not in r.json():
            raise RuntimeError()
    print('PASS EZTV Getter: dashboard, qBittorrent login and TV category')
except (KeyError, requests.RequestException, ValueError, RuntimeError):
    print('FAIL EZTV Getter: verify dashboard readiness, qBittorrent password and TV SHOWS category')
    sys.exit(1)
PY
fi
