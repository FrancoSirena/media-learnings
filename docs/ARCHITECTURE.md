# Streamnico — Architecture & Design Notes

> A self-hosted, VPN-protected, "local Netflix" on a $150 mini PC.
> Written as engineering documentation: what each piece does, how it fits together, and why it was built that way.

---

## 1. Vision

One private streaming platform that behaves like Netflix but is fully self-hosted:

- **Playback** — Jellyfin (movies, TV, music) + Moonfin (Netflix-style UI).
- **Acquisition** — Sonarr/Radarr/Lidarr (automation) + qBittorrent (downloads) behind a ProtonVPN tunnel.
- **Discovery** — a recommendation engine that learns taste from thumbs + watch history and auto-fills the library.
- **Requests** — Seerr for "I want this".
- **Subtitles** — Bazarr (EN + PT-BR).
- **Single pane** — Homepage dashboard + a mobile web app.
- **Self-healing** — a nightly "cleanup" job that de-dupes, re-searches missing items, and reclaims space from watched content.

Design principle throughout: **compose small, single-purpose containers; glue them with HTTP APIs; make the failure modes visible and auto-recoverable.**

---

## 2. Hardware & Topology

| Item | Detail |
|---|---|
| Machine | GMKtec G3 Plus (`streamnico`), Intel Twin Lake (GPU `8086:46d4`) |
| OS | Ubuntu 24.04, HWE kernel `7.0.0-44` (needed for Twin Lake iGPU) |
| LAN | Static IP `192.168.68.81` (netplan), mDNS `streamnico.local` |
| Storage | 5 TB WD Passport (`WD50NDZW`), ext4, mounted `/mnt/media` |
| VPN | ProtonVPN (Netherlands, WireGuard, **port forwarding on**) |
| Remote | Tailscale (host network mode, `100.84.193.57`) |

The box has an Intel iGPU that does **QSV hardware transcoding** (verified via `/dev/dri/renderD128`), so playback is transcoded on-GPU for any client.

---

## 3. High-level architecture

```mermaid
flowchart LR
  subgraph LAN
    U[User] -->|play| JF[Jellyfin :8096]
    U -->|Netflix UI| MO[Moonfin /Moonfin/Web]
    U -->|dashboard| HP[Homepage :3000]
    U -->|rate/manage| RW[recs-web :8090]
  end

  subgraph Automation
    SE[Seerr :5055] --> RA[Radarr :7878]
    SE --> SO[Sonarr :8989]
    SE --> LI[Lidarr :8686]
    RA --> PR[Prowlarr :9696]
    SO --> PR
    LI --> PR
    PR -->|indexers| IDX[(1337x via Byparr, TPB, YTS, Nyaa, BeTor)]
  end

  subgraph Downloads
    RA --> QB[qBittorrent]
    SO --> QB
    LI --> QB
    QB --> GL[Gluetun VPN]
    GL -->|WireGuard NL| NET((Internet))
  end

  RA --> M[/mnt/media/movies/]
  SO --> M2[/mnt/media/tv/]
  LI --> M3[/mnt/media/music/]
  JF --> M
  JF --> M2
  JF --> M3
  BA[Bazarr :6767] --> JF
```

Every `*arr` speaks HTTP/JSON to the next hop. There is **no shared filesystem protocol between containers** — they only agree on paths under `/data` (which is `/mnt/media` on the host).

---

## 4. Services, one by one

### 4.1 Gluetun — the VPN gatekeeper
- **What**: a container that runs a WireGuard tunnel to ProtonVPN and exposes it to other containers via `network_mode: service:gluetun`.
- **Why**: the download client must *only* ever see the VPN egress. If the tunnel drops, gluetun's kill-switch blocks all traffic — no leaks.
- **Key detail**: `VPN_PORT_FORWARDING: on` + `SERVER_COUNTRIES: Netherlands` (NL supports ProtonVPN port-forwarding; it's the closest port-forwarding country to the user).
- The forwarded port changes periodically; `port-sync.sh` (cron every 5 min) reads it from gluetun and pushes it into qBittorrent's listening port so peers can connect back (essential for seeding/health).

### 4.2 qBittorrent — the download engine
- Shares gluetun's network namespace (so it *is* behind the VPN).
- WebUI on `8080` inside the stack, published `8081:8080` on the host for admin.
- Paths: `/data/complete` (finished) and `/data/incomplete` (in-flight), with categories `movies`, `tv`, `music`.
- **Magnet → .torrent trick**: magnet metadata fetch (DHT) is blocked through the VPN, so torrents are added as `.torrent` files fetched via `https://itorrents.org/torrent/{infoHash}.torrent`.

### 4.3 Jellyfin — the media server
- Libraries: `Movies` → `/data/movies`, `Shows` → `/data/tv`, `Music` → `/data/music`.
- **QSV transcoding**: `/dev/dri` passed through + `group_add: "993"` (the `render` group on this box). The HWE kernel was required for the Twin Lake iGPU.
- Auth: `Authorization: MediaBrowser Token="<key>"` (v12.4 dropped the legacy `/emby/` endpoints — which is why Homepage's Jellyfin widget had to go).
- Serves the Moonfin client as a static site under `/Moonfin/Web/`.

### 4.4 Sonarr / Radarr / Lidarr — the automation brain
Three siblings (same codebase family, the "*arr" stack):

| | Media | Root | Port | Quality profile |
|---|---|---|---|---|
| Radarr | Movies | `/data/movies` | 7878 | `8` "4K preferred" |
| Sonarr | TV | `/data/tv` | 8989 | `4` HD-1080p |
| Lidarr | Music | `/data/music` | 8686 | `3` Standard |

**How they work**: each holds a "wanted" list of monitored titles. They poll Prowlarr indexers (via RSS + search), pick releases matching the quality profile, send a magnet/.torrent to qBittorrent, then on completion **import** the file — rename to a canonical folder layout and **hardlink** (see §7) into the library. After import they notify Jellyfin to rescan.

**The "4K preferred" profile** (Radarr id 8) is the crown jewel:
- Allowed, in preference order: `Bluray-2160p → WEB/HDTV-2160p → Remux-1080p → Bluray-1080p → WEB/HDTV-1080p`.
- Excluded: `Remux-2160p` and `BR-DISK` (40–100 GB monsters) and everything below 1080p.
- `upgradeAllowed: true` → existing 1080p files auto-upgrade to 4K when a 4K release appears.

### 4.5 Prowlarr — the indexer manager
- Single source of truth for torrent indexers; syncs them into Radarr/Sonarr/Lidarr with the correct categories (movies `2xxx`, TV `5xxx`, audio `3xxx`).
- Indexers in use: **1337x** (via byparr-proxy), **The Pirate Bay**, **YTS**, **Nyaa**, **BeTor**, **LimeTorrents**.
- Sync is push-based: `ApplicationIndexerSync` command copies indexers into each app.

### 4.6 FlareSolverr + Byparr + byparr-proxy — the Cloudflare arms race
- **FlareSolverr** (`:8191`) is a headless-Chrome service that solves Cloudflare challenges.
- **Byparr** (`:8192`) is a Python HTTP proxy that routes requests through FlareSolverr to defeat Cloudflare.
- **byparr-proxy** (`:8888`) is a thin adapter that exposes a Cardigann-compatible search endpoint backed by Byparr. Prowlarr sees it as a normal indexer at `http://byparr-proxy:8888`.
- **Why not just FlareSolverr in Prowlarr?** Cloudflare fingerprints the *replayed request* (cookies/UA mismatch), so the request must be fully re-issued from inside the solver — hence the proxy chain.

### 4.7 Bazarr — subtitles
- Watches Sonarr/Radarr, downloads subtitles in **English + Portuguese (pt-BR)** from configured providers (OpenSubtitles.com account required).

### 4.8 Seerr — requests
- The Jellyfin-native request manager (chosen over Overseerr which is Plex-only, and Jellyseerr which is deprecated).
- A "request" = add to Radarr/Sonarr + optionally download now.

### 4.9 Moonbase / Moonfin — the Netflix skin
- Moonbase is a Jellyfin **plugin**; Moonfin is its Flutter web client served at `/Moonfin/Web/`.
- Rebranded to "Streamnico": title, PWA manifest name, icons, and accent color were swapped (originals backed up as `.bak`).
- It's a heavy Flutter/WASM app (~33 MB JS + 26 MB WASM + canvas-kit) — first load is slow, then the service worker caches it.

### 4.10 Homepage — the dashboard
- Single pane at `:3000`: Media (Jellyfin, Moonfin, Seerr, Suggestions), Automation (Sonarr, Radarr, Prowlarr, Bazarr), Downloads (qBittorrent, FlareSolverr).
- `HOMEPAGE_ALLOWED_HOSTS` must include every hostname used (LAN IP, mDNS, Tailscale IP) or it returns 400.

### 4.11 Tailscale — remote access
- Container runs in **host network mode** with `TS_USERSPACE=false` (kernel tun) so its tailnet IP `100.84.193.57` is a real interface on the host → all host-published ports are reachable remotely.
- Critical lesson: the default userspace-networking mode creates **no interface**, so the tailnet IP points at nothing. This exact bug cost an hour of debugging.

---

## 5. The recommendations engine (`recs/`)

Three files + one data file:

```
recs/
  recs.py            # cron job (06:00) — auto-adds top N to Radarr
  recs_web.py        # web app (:8090) — rate/manage/re-download UI
  ratings.json       # user feedback: {tmdb_id: +1 | -1}
  taste.json         # Netflix watch-history → genre weights
  cleanup_report.py  # nightly self-healing (see §6)
```

### 5.1 Taste profile
Built from three signals, merged into a `Counter` of genre → weight:

1. **Library** — every movie in Jellyfin contributes `1 + playCount` to each of its genres.
2. **Thumbs** — a 👍 adds `+3` to that movie's genres; a 👎 zeroes it out.
3. **`taste.json`** — the Netflix seed. Every watched title's genres were resolved via TMDB and accumulated with weight `min(watchCount, 15)`.

The top genres are mapped back to TMDB genre IDs (`GENRE_MAP`) and fed to TMDB's `/discover/movie` endpoint (`with_genres=...`).

### 5.2 Candidate scoring
TMDB returns candidates per genre; each is scored:

```
score = (genre_overlap * 2) + (vote_average * 0.1) + (5 if liked)
```

Filtered out: anything already in the library, and anything the user 👎'd.

### 5.3 The web app (`recs_web.py`)
A single-file Python HTTP server (stdlib only) that renders:
- **Movies / Shows** — the library, each with poster, synopsis, genres, 👍/👎 and 🗑 (delete via Radarr/Sonarr `deleteFiles`).
- **♻️ Re-download** — titles that were auto-deleted after watching (unmonitored), with a ⬇ button that re-monitors + re-searches.
- **✨ Suggested for you** — the scored TMDB candidates.
- PWA-ready (manifest + generated PNG icon) so it installs to an iPhone home screen.

### 5.4 Taste seeding from Netflix history
The user's `NetflixViewingHistory.csv` (1,638 rows) was parsed:
- `"Show: Season N: Episode"` → show (episode count = watch weight)
- no colon → movie
- Titles matched to TMDB (307/326), genres aggregated into `taste.json`.

This turns years of watching into a persistent genre fingerprint — no thumbs needed to start.

---

## 6. Self-healing automation (`cleanup_report.py`, cron 07:30)

One script, six jobs, all idempotent:

1. **Stalled torrents** — 0-seed stalled downloads reported (safe to remove).
2. **Missing movies** — monitored but `hasFile:false`.
3. **Missing episodes** — per-series episode deficit.
4. **Duplicate movies** — same title+year appearing twice in Jellyfin.
5. **Auto-dedup** — removes *hardlink duplicates* (same inode as the Radarr-tracked file). Safe: deletes a path, not data.
6. **Auto-fix + auto-search** — enforces quality profile `8`, then fires a `MoviesSearch` for every *released-but-missing* movie. This fixes the classic "*arr adds a movie after release and never searches it" trap.
7. **Auto-delete-watched** — after 3 days:
   - Movies: file deleted, kept in Radarr as **unmonitored** (re-downloadable).
   - TV: a whole **season** is deleted once every episode in it is watched (grace period from the last-watched episode).

Everything it did is appended to `cleanup-report.txt` for auditability.

---

## 7. Storage & hardlinks

```
/mnt/media/
  movies/      # final library
  tv/
  music/
  complete/    # qBittorrent finished downloads
  incomplete/  # in-flight
  torrents/    # .torrent files
```

**Hardlinks are the key storage trick.** When `*arr` imports a finished download, it does *not* copy — it creates a second directory entry pointing to the same inode. The file therefore appears both in `complete/` (for seeding) and in `movies/` (for Jellyfin) **without using double the space**. `du --total` confirmed: movies 312 GB + complete 124 GB = 437 GB actual, not double-counted.

This is why `complete/` and `movies/` must be on the **same filesystem** — hardlinks can't cross filesystems.

---

## 8. Networking cheatsheet

| Service | Port | Notes |
|---|---|---|
| Homepage | 3000 | dashboard |
| Seerr | 5055 | requests |
| Bazarr | 6767 | subtitles |
| Radarr | 7878 | movies |
| recs-web | 8090 | rate/manage app |
| Jellyfin | 8096 | playback (+`/Moonfin/Web`) |
| qBittorrent | 8081 (host) / 8080 (stack) | admin |
| Lidarr | 8686 | music |
| Sonarr | 8989 | TV |
| Prowlarr | 9696 | indexers |
| Tailscale | 100.84.193.57 | remote access |

Internal service names resolve over the Docker network: `radarr`, `sonarr`, `lidarr`, `prowlarr`, `gluetun`, `jellyfin`, `seerr`, `byparr`, `byparr-proxy`.

---

## 9. Security model

- **Everything** sits behind the LAN; only Tailscale exposes it remotely (no port-forwarding on the router for these services).
- Download traffic is VPN-only (gluetun kill-switch).
- **Secrets are environment/injected**, never in committed code. When publishing this repo, all keys/tokens/passwords were redacted to `<REDACTED_*>`.
- ⚠️ **This repo is public** — if you want it private: GitHub → repo → Settings → Danger Zone → *Change visibility → Private*.

---

## 10. Gotchas & hard-won lessons

- `SERVER_REGIONS` is wrong; Gluetun uses `SERVER_COUNTRIES`.
- Jellyfin v12 removed `/emby/` APIs → Homepage's Jellyfin widget breaks.
- qBittorrent host-header validation must be disabled for cross-container calls.
- Magnet metadata fetch fails through VPN (DHT blocked) → use `.torrent` files.
- Cloudflare fingerprints replayed Prowlarr requests → need the Byparr proxy chain.
- Tailscale container defaults to **userspace networking** (no interface) → must set `TS_USERSPACE=false` + host network mode.
- Radarr does **not** search a movie that was added after its release date → the nightly auto-search is mandatory.
- The `PUT`/`DELETE` HTTP methods were silently falling back to `GET` in one helper → actions "did nothing". Always pass `method=` explicitly.
- A global find/replace on Moonfin's `index.html` renamed `window.MoonfinHlsBridge` and broke the whole app — rebrand only *cosmetic* strings.
- qBittorrent silently ignores unknown preference keys (`global_up_limit` "worked" but did nothing) → read settings back after setting them.
- Jellyfin extracts embedded subtitles on first play by reading the whole file → pre-extract nightly (`ops/prewarm_subs.py`).
- Jellyfin "QSV" ≠ everything accelerated: HEVC hardware *decoding* was off (only h264/vc1) → 0.48× transcodes. Enable hevc/vp9/av1 decode.
- A host sysctl (BBR) does not apply inside a container's network namespace → set `sysctls:` in compose.
- The Samsung TV's Wi-Fi tops out ~35–45 Mbit/s; direct play has no adaptive bitrate → cap 4K grabs at ~20 Mbit/s (Radarr 150 MB/min).
- Bazarr counts embedded PGS (image) subs as "English present" → enable "ignore PGS/VobSub" so a text `.srt` is fetched.
- Each embedded **image** subtitle track (PGS/DVD) costs a full-file read when selected; Jellyfin may auto-select forced/default ones → Smart subtitle mode + prewarm the auto-selected image track. 66 GB files hit Jellyfin's 30-min extraction timeout.
- Re-encoding HDR without tone mapping looks grey → enable **VPP** tone mapping (OpenCL isn't in the linuxserver image without a mod).
- Resume points are only saved after `MinResumePct` (default 5%) → lowered to 1%.
- Bazarr ignores any title without a language profile, and "default profile for new movies" was off → 12 movies had no subtitles searched at all. Turn the default on for movies *and* series.
- Only qBittorrent was behind the VPN; Prowlarr/Byparr/FlareSolverr searched torrent sites from the home IP → all now `network_mode: service:gluetun` (ports published on gluetun). Containers sharing one namespace can't share ports → Byparr on 8192, eztv proxy on 8889.
- 1337x.st returns Cloudflare "Access denied" to VPN ranges; 1337x.to works.
- Kill-switch tested by `ip link set tun0 down` inside gluetun: no internet, no home-IP fallback; self-heals in ~20s and port-sync.sh re-applies the new forwarded port.
- Full story: [PLAYBACK-STABILITY.md](PLAYBACK-STABILITY.md).

---

## 11. Code index

Every custom file on the server is in `code/` (secrets replaced by `<REDACTED_*>`; the live copies
read them from env vars or files). Third-party app configs and data are not.

| File | Purpose |
|---|---|
| `code/docker-compose.yml` | the entire stack definition |
| **Music** | see `docs/MUSIC-APP.md` |
| `code/music-app/server.py` | music app (:8091): API, profiles, library, Discover, album requests, Spotify import, likes/delete |
| `code/music-app/smartmix.py` | playlist "Add more like this" + "Suggest more mixes" (SQLite `smartmix.db`) |
| `code/music-app/podcasts.py` | Library › Podcasts (follow, auto-download, suggestions) |
| `code/music-app/static/*` | the web app (vanilla JS single page) |
| `code/cast/*` | Google Cast speaker service (:8094) for the music app |
| `code/android-auto/` | Android Auto client for the music app |
| `code/ops/playlists/*` | nightly generated playlists → Jellyfin + music app |
| **Watching** | |
| `code/watch-app/*` | "Watch next" movie/show picks from Jellyfin likes (:8092), 2-episode trials |
| `code/recs/recs.py` | cron auto-fill (taste → TMDB discover → Radarr) |
| `code/recs/recs_profile.py` | taste profile from seed movies (genres, keywords, directors, actors) |
| `code/recs/recs_web.py` | web app: rate/manage/re-download + PWA (:8090) |
| `code/recs/tracker.py` | follows watched shows and fetches next seasons |
| `code/recs/cleanup_report.py` | nightly self-healing (7 jobs) |
| **Downloads** | |
| `code/port-sync.sh` | gluetun forwarded port → qBittorrent (cron, every 5 min) |
| `code/byparr-proxy/*` | Cloudflare-solving indexer proxy (1337x), its compose file and Prowlarr definition |
| `code/ops/download_doctor.py` | every 15 min: fixes stuck or failed downloads |
| `code/ops/playback_guard.py` | throttles/pauses qBittorrent while someone watches |
| `code/ops/subs_search.py` | paced Bazarr subtitle search with a Redis cache of failures |
| `code/ops/prewarm_subs.py` | pre-extracts embedded subtitles so playback never reads a whole file |
| `code/ops/fix_default_audio.py` | makes the original-language audio track the default |
| `code/ops/fix_cover_mime.py` | fixes wrongly typed embedded cover art |
| **Monitoring** | |
| `code/monitoring/*` | OpenTelemetry collector, Prometheus, Loki, Grafana dashboard (generated by `make_dashboard.py`), container-log links timer |
| `code/ops/tv_wifi_monitor.py` | logs TV Wi-Fi health during playback, emails if it degrades |
| `code/ops/disk_usage.py` | hourly Passport space line for Grafana |
| `code/ops/tvwatch.py` | ad-hoc TV stream debug logger |
| `code/notify.py` | sends alert emails (Gmail; password read from a file) |
| `code/watchdog.sh` | health watchdog |
| `code/homepage/*` | dashboard layout, custom CSS/JS |
| **System** | |
| `code/system/*` | systemd units, BBR sysctl, netplan, crontab, udev rule for the Passport, power-button setting (short press ignored), sudo setup for the agent |
| `code/ops/compose_split.py`, `code/ops/fastmount.py`, `code/monitoring/addcompose.py` | one-off compose edits kept for reference (watch-app split, SSD mount for in-progress downloads, monitoring merge) |

---|---|
| `code/docker-compose.yml` | the entire stack definition |
| `code/recs/recs.py` | cron auto-fill (taste → TMDB discover → Radarr) |
| `code/recs/recs_web.py` | web app: rate/manage/re-download + PWA |
| `code/recs/cleanup_report.py` | nightly self-healing (7 jobs) |
| `code/port-sync.sh` | gluetun port → qBittorrent sync |
| `code/homepage/*.yaml` | dashboard layout |
| `code/byparr-proxy/*` | Cloudflare-solving indexer proxy (1337x) |
| `code/ops/*` | playback guard, subtitle prewarm, TV debug logger, server changelog |
| `code/watchdog.sh`, `code/system/*` | health watchdog, systemd units, BBR sysctl, netplan, crontab |

---

## 12. How to operate (day-to-day)

- **Watch** → Jellyfin app / Moonfin (`http://<ip>:8096/Moonfin/Web/`).
- **Request** → Seerr (`:5055`) or Moonfin's request UI.
- **Rate / prune / re-download** → the app (`:8090`, install to iPhone home screen).
- **Monitor** → Homepage (`:3000`).
- **Remote** → Tailscale IP `100.84.193.57` + the same ports.
- **Every morning** it self-heals: dedupes, searches missing, enforces 4K profile, reclaims watched content after 3 days.
