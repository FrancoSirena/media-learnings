# Streamnico playback-stability changes (2026-12-15)

Goal: hit play on the Samsung TV (Moonfin / Jellyfin for Tizen) and it never stalls.
Every change below was measured before/after; each has a one-line rollback.

| # | Change | Why (evidence) | Rollback |
|---|--------|----------------|----------|
| 1 | TCP BBR on host + inside the jellyfin container (`/etc/sysctl.d/90-streamnico-bbr.conf`, compose `sysctls:`) | CUBIC fills the Wi-Fi AP queue; TV ping went 2-10ms idle -> 95-128ms during playback | delete the sysctl file + compose `sysctls:` block, `docker compose up -d jellyfin` |
| 2 | Per-stream pacing 120 Mbit/s: `streamnico-pacing.service` (`tc qdisc fq maxrate 120mbit` on enp3s0) | Laptop test, full-speed direct-play pull: p90 latency 35ms/max 55ms -> 6.9ms/8.3ms (same as idle). Largest file is 92 Mbit/s | `sudo systemctl disable --now streamnico-pacing` |
| 3 | Nightly subtitle pre-extraction `ops/prewarm_subs.py` (cron 02:30 UTC, 3h budget, pauses while anyone watches) | On first play Jellyfin read the WHOLE file to extract subs: 58s-8.5min, competing with the stream on the USB disk | remove the cron line |
| 4 | Playback guard `streamnico-playback-guard.service` (`ops/playback_guard.py`): throttles qBittorrent (3 MB/s down, 100 KB/s up) while a video plays, releases 5 min after | torrents read/write the same SMR USB disk; old schedule throttled 08-19h and ran FULL SPEED in the evening | `sudo systemctl disable --now streamnico-playback-guard` |
| 5 | qBittorrent: real upload cap 1 MB/s (`up_limit`; old `global_up_limit` was not a valid key), seed until ratio 1.0 or 24h then stop, time scheduler off | 266 GB uploaded in 29h = constant random reads on the media disk | qBittorrent WebUI -> Options -> Speed / BitTorrent |
| 6 | Radarr max size 250 MB/min for 2160p qualities, 200 for Remux-1080p (~33 / 27 Mbit/s) | direct play has no adaptive bitrate; 49-92 Mbit/s disc rips are unsafe over Wi-Fi | restore `ops/radarr_qualitydefinition.backup.json` via PUT /api/v3/qualitydefinition/update |
| 7 | Watchdog: `/health` + 2 consecutive failures before restarting | single 10s timeout could restart Jellyfin mid-movie | `watchdog.sh.bak` |
| 8 | Network: wired only, correct /22 mask; Wi-Fi removed from netplan; cloud-init network config disabled | dual default routes, gateway reached via Wi-Fi (router ping 30ms -> 1.4ms after) | `sudo cp /root/50-cloud-init.yaml.bak-streamnico /etc/netplan/50-cloud-init.yaml && sudo netplan apply` |

Verified NOT the cause: server dropping paused streams (held 5 min pauses on localhost and over Wi-Fi),
USB resets/I-O errors (none since Dec 14 replug), QSV (works), remote bitrate limits (none; LAN detected).

## 2026-12-16: Radarr 4K cap lowered to ~20 Mbit/s
Evidence: the Samsung TV over Wi-Fi only reaches ~35-45 Mbit/s (measured during The Prestige playback, ping 53 ms p50 / 637 ms max while pulling).
Change: all *-2160p quality definitions maxSize 150 / preferredSize 140 MB/min (150 MB/min = 20 Mbit/s). Was 250/245.
Rollback: values before the change are in radarr_qualitydefinition.before-20mbit.json; PUT each back via /api/v3/qualitydefinition/{id}.
Existing files are untouched; only new grabs/upgrades are affected.

## 2026-12-16: HEVC/VP9/AV1 hardware decoding enabled in Jellyfin
Evidence: Oppenheimer (4K60 HEVC 10-bit) transcode to 1440p ran at 0.48x with software HEVC decode; with hevc_qsv decode + scale_qsv + h264_qsv the same encode ran at 1.57x (94 fps).
Change: Dashboard > Playback > Transcoding hardware decoding codecs now h264, hevc, vp9, av1, vc1 (was h264, vc1). Set via /System/Configuration/encoding.
Rollback: encoding.xml.bak-2026-12-16 in this folder, or untick HEVC/VP9/AV1 in the dashboard.

## 2026-12-16: cleanup job removes "missingFiles" torrents (files kept)
Evidence: "A Twelve-Year Night" torrent sat in missingFiles state; recs/cleanup_report.py only removed stalledDL torrents with 0 seeds.
Change: cleanup_report.py also removes missingFiles torrents with deleteFiles=false and lists them under [1b] in the daily report.
Rollback: recs/cleanup_report.py.bak-2026-12-16.

## 2026-12-16: Bazarr ignores image-based embedded subs (PGS/VobSub)
Evidence: Oppenheimer's only English sub was an embedded PGS (Blu-ray picture) track. Bazarr counted it as "English present" so never fetched an .srt; Moonfin doesn't list PGS (or would force a burn-in transcode). Same for Home Alone 2, Spider-Verse, Spirited Away, The Godfather.
Change: Bazarr settings ignore_pgs_subs and ignore_vobsub_subs = true; rescanned + fetched English .srt for those 5 movies (Oppenheimer: IMAX BluRay release from subdl, score 90).
Rollback: ops/bazarr-config.yaml.bak-2026-12-16, or Bazarr > Settings > Subtitles > untick "Ignore Embedded PGS/VobSub".
