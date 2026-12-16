# Secure public Jellyfin access (opt-in)

This overlay publishes only the Jellyfin reverse proxy. It does not publish Radarr, Sonarr, Prowlarr, qBittorrent, Jellyseerr or the other management interfaces. It is intended for a home connection with a reachable public IPv4 address and direct router NAT, not CGNAT or a CDN proxy. Certificate issuance and renewal use Cloudflare DNS-01; only public TCP 6969 (mapped to host TCP 443) is needed. Cloudflare must be the authoritative DNS provider, or the challenge must be separately delegated and configured.

## Preflight

- Back up Jellyfin configuration, .env and local Compose overrides. Do not reset or replace the existing .env, media mounts or UID/GID settings. Check the active Compose project files using `docker inspect media-full-stack-jellyfin-1 --format '{{index .Config.Labels "com.docker.compose.project.config_files"}}'`.
- Check that TCP 443 on the LAN address is free, and that the proposed edge subnet does not overlap any existing Docker, LAN or VPN network. Adjust the edge subnet and proxy IP together if necessary.
- Keep direct LAN access to Jellyfin and ensure HOST_BIND_IP is the intended LAN IPv4. Keep all router port forwarding to Jellyfin and management services disabled. Do not enable UPnP or DMZ. Check IPv6 exposure separately; this overlay publishes IPv4 only. Remove stale AAAA records if IPv6 is not configured.
- Check that the router WAN IPv4 is publicly reachable (not CGNAT/private address). Use a VPS/VPN gateway instead if direct inbound connectivity is unavailable. DNS-only A record must resolve to your public IPv4; arrange DDNS if it changes.

Append the following to the existing .env.remote (replace the example domain, bind address and token path):
```dotenv
JELLYFIN_PUBLIC_DOMAIN=media.example.com
JELLYFIN_PROXY_BIND_IP=192.168.1.23
JELLYFIN_EDGE_SUBNET=172.30.97.0/29
JELLYFIN_PROXY_IP=172.30.97.2
JELLYFIN_EDGE_SERVER_IP=172.30.97.3
JELLYFIN_DNS_TOKEN_FILE=/absolute/private/path/cloudflare-token
```

## Cloudflare DNS credential

Verify authoritative DNS first with `dig +short NS your-domain.example`. Use Cloudflare DNS-only A records, not orange-cloud proxying. Create a Cloudflare API token scoped exclusively to the applicable zone with Zone:DNS:Edit and Zone:Zone:Read. Save it as a single line in a local file outside the repository, mode 0600, and make its parent directory private. Do not paste the token into GitHub, chat, Compose YAML, or shell command arguments. The Compose file mounts it as a secret and the container reads it on startup. A host administrator or privileged Docker user can still access it. If another DNS provider is authoritative, do not deploy this configuration until the matching Caddy module and credentials are configured.

## Secure Jellyfin before forwarding

Using the direct LAN URL and an administrator account, open Dashboard > Networking:
- Global remote access: on.
- LAN networks: specify the actual LAN CIDR(s), e.g. 192.168.1.0/24. Do not include the edge network, broad private ranges or all Docker networks. Check other trusted local clients still work.
- Known proxies: add only the configured JELLYFIN_PROXY_IP; do not trust the entire bridge. Restart Jellyfin as required.
- Disable automatic router mapping if present; HTTPS is terminated by Caddy. Leave Base URL empty for a dedicated domain.
- In Dashboard > Users, disable remote connections for every existing internal-only and administrator account. Revoke old remote sessions/tokens; set strong unique passwords; hide users from login selection. Keep at least one functioning local administrator.
- Create distinct remote accounts with remote connections enabled, no admin access, no media deletion or downloading, and only the required libraries. Configure an account lockout threshold (e.g. 5) and suitable remote bitrate/concurrent stream limits. Avoid shared credentials.

See https://jellyfin.org/docs/general/post-install/networking/reverse-proxy/ and https://jellyfin.org/docs/general/post-install/networking/.

## Start the gateway

From full-stack, use all existing Compose files in their original order, adding compose.remote.yml last. The following assumes no local override; if one exists, insert its -f argument before the remote overlay in every command.

```sh
docker compose --env-file .env --env-file .env.remote -f compose.yml -f compose.remote.yml config --quiet
docker compose --env-file .env --env-file .env.remote -f compose.yml -f compose.remote.yml up -d --no-deps jellyfin
docker compose --env-file .env --env-file .env.remote -f compose.yml -f compose.remote.yml up -d --no-deps --build jellyfin-proxy
docker compose --env-file .env --env-file .env.remote -f compose.yml -f compose.remote.yml logs --tail=100 jellyfin-proxy
```

Jellyfin will briefly restart when it joins the new network. Do not run down or use --remove-orphans. Continue using all Compose files for future stack updates while remote access is enabled. Caddy handles TLS renewal using DNS-01 and WebSockets. The custom image uses the official Caddy builder plus the Cloudflare module; build it locally and review/pin versions for repeatable production builds. No HTTP port is published. Existing Caddy data and config volumes are retained. The gateway's dedicated network contains Jellyfin and Caddy only. Do not use a CDN, another proxy or inbound source-NAT in front of Caddy without reviewing the IP trust and banning design.

## Install host-side Fail2Ban before opening the router

Use the actual host path for the Jellyfin log directory. Inspect the /config mount:
```sh
docker inspect media-full-stack-jellyfin-1 --format '{{range .Mounts}}{{if eq .Destination "/config"}}{{.Source}}{{end}}{{end}}'
```
The log directory is normally that path plus /log. Confirm log files exist and that the log level includes failed authentication.

On an Ubuntu/Debian host using Docker's iptables firewall backend, install fail2ban with apt. Copy the supplied filter and jail template from remote-security/ into /etc/fail2ban/filter.d/jellyfin.conf and /etc/fail2ban/jail.d/jellyfin.local respectively, after reviewing any existing settings and replacing the placeholder log path in the jail. Set ignoreip to your actual trusted LAN, not the reverse proxy or public ranges. Confirm DOCKER-USER exists (`sudo iptables -S DOCKER-USER`); do not use the supplied action unchanged on an nftables-only Docker backend.

Copy the two supplied systemd files into /etc/systemd/system/ after reviewing any existing files. Then:
```sh
sudo fail2ban-client -t
sudo systemctl restart fail2ban
sudo systemctl daemon-reload
sudo systemctl enable --now fail2ban-jellyfin-reload.timer
sudo fail2ban-client status jellyfin
```
The jail reloads daily after log rotation; check the timer's local timezone aligns with Jellyfin logs. Check the regex against the actual log files and confirm an external test ban blocks access from that client, rather than only showing a ban in fail2ban status. Bans apply to TCP 80/443 on Docker-forwarded traffic from the offending IP; other containers on those ports may also be affected. Do not rely solely on UFW INPUT rules for Docker published ports.

## Router and acceptance tests

Only after account and proxy settings are configured and tested, forward external TCP 6969 to TCP 443 on JELLYFIN_PROXY_BIND_IP. Remove prior public TCP 80/443 forwards for this gateway. DNS-01 does not require either public port. Do not forward 8096 or 8920, any other application management ports, or SSH for this setup. UDP 443 is intentionally not published. Caddy can obtain a trusted HTTPS certificate before opening inbound ports, provided DNS credentials and outbound access work. Use https://your-domain.example:6969 for external clients.

Use a cellular connection, not Wi-Fi, to test the public HTTPS URL including :6969:
1. A fresh login with each internal-only/admin account must fail; any previously revoked sessions must remain invalid.
2. A dedicated remote account must be able to log in, browse only its authorised libraries and stream. It must not administer the server, delete media or download files.
3. Confirm Jellyfin logs record the real external client IP, not the Caddy or Docker gateway address. A spoofed X-Forwarded-For header must not cause an external request to be treated as local.
4. Trigger a controlled Fail2Ban test using a disposable user and a non-LAN connection, or manually ban the test IP and verify that HTTPS becomes inaccessible from that IP; unban it after the test. Review logs and fail2ban status.
5. From outside, verify that direct ports 8096/8920 and other service/admin ports are inaccessible. Check IPv6 as well if available.
6. From the LAN, verify direct access by the existing users and administrator and the health of the remaining stack.

If any access-control or ban test fails, remove router forwarding immediately and investigate. HTTPS is not a substitute for patching Jellyfin and Caddy, and public Jellyfin still has an attack surface. Review releases, authentication logs, active sessions and updates regularly; avoid logging raw request URLs containing Jellyfin tokens.

## Rollback

Remove router forwarding first. Stop and remove only jellyfin-proxy using the same combined Compose command with `stop jellyfin-proxy` and `rm -f jellyfin-proxy`. Recreate only jellyfin using the original deployment Compose files (without compose.remote.yml) to detach the extra network. Remove the known proxy entry, disable global remote access if no longer needed, and disable the Fail2Ban jail and reload timer if unused. Preserve all existing application volumes and Caddy certificate volumes. Do not run docker compose down -v.

Cloudflare module: https://github.com/caddy-dns/cloudflare/blob/master/README.md

References: https://jellyfin.org/docs/general/post-install/networking/advanced/fail2ban/ ; https://caddyserver.com/docs/caddyfile/directives/reverse_proxy ; https://docs.docker.com/compose/how-tos/multiple-compose-files/merge/
