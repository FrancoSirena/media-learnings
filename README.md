# Streamnico — self-hosted "local Netflix"

A self-hosted media server on a GMKtec G3 Plus mini PC: VPN-protected torrenting, Jellyfin + Moonfin playback, Seerr requests, automatic discovery with taste-based recommendations, subtitles (EN + PT-BR), a single-pane dashboard, and a music stack (Lidarr + Finamp).

## Read the full design

- **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)** — extensive engineering notes: every service, every data flow, the recommendation engine, the self-healing automation, storage/hardlinks, networking, security, and the hard-won gotchas.
- **[docs/MUSIC-APP.md](docs/MUSIC-APP.md)** — the private music app: profiles, recommendations, album requests (Lidarr + Soulseek), playlists and smart mixes, Spotify import, podcasts; its files, data and API.
- **[docs/PLAYBACK-STABILITY.md](docs/PLAYBACK-STABILITY.md)** — why the Samsung TV stalled mid-movie and the measured fixes (subtitle prewarm, torrent guard, BBR/pacing, 4K size caps, HEVC hardware decode, image subtitles).
- **[MINI-PC-SETUP.md](MINI-PC-SETUP.md)** — the step-by-step build playbook.
- **[index.html](index.html)** — the original checklist/plan (rendered playbook).

## Code

All custom code lives in [`code/`](code/) — redacted of secrets:

| File | Purpose |
|---|---|
| `code/docker-compose.yml` | the entire 15-service stack |
| `code/recs/recs.py` | cron auto-fill: taste → TMDB discover → Radarr |
| `code/recs/recs_web.py` | mobile web app: rate / manage / re-download (PWA) |
| `code/recs/cleanup_report.py` | nightly self-healing (dedupe, auto-search, watched-delete…) |
| `code/port-sync.sh` | gluetun VPN port → qBittorrent |
| `code/homepage/*.yaml` | dashboard layout |
| `code/byparr-proxy/*` | Cloudflare-solving indexer proxy (1337x) |
| `code/ops/playback_guard.py` | throttles qBittorrent while anyone watches (systemd service) |
| `code/ops/prewarm_subs.py` | nightly subtitle pre-extraction so play starts instantly |
| `code/ops/download_doctor.py` | every 15 min: fixes stuck imports/stalled downloads, re-searches requests, emails "ready to watch" + health alerts |
| `code/ops/tvwatch.py` | debug logger: TV ping + server Mbit/s + playback position |
| `code/ops/CHANGELOG-server.md` | every server change with evidence and rollback |
| `code/watchdog.sh` | health-check + two-strike restart of Jellyfin / recs-web |
| `code/system/*` | systemd units, sysctl (BBR), netplan, crontab |

> ⚠️ **Secrets are redacted** — replace `<REDACTED_*>` with real values to run. Keep this repo **private** if you ever add real keys back.
