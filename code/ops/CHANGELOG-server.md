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

## 2026-12-16: HDR tone mapping (Intel VPP/VAAPI) + resume threshold
Evidence: Michael (Dolby Vision P7 / HDR10 base) re-encoded to 1440p looked grey: tone mapping was off. OpenCL tone mapping is unavailable in this container ("No such device"), VPP works. Live after enabling: tonemap_vaapi in the filter chain, transcode speed 2.72x.
Change: EnableVppTonemapping = true (Dashboard > Playback > Transcoding). MinResumePct 5 -> 1 (Michael stopped at 4:38 = 3.6% of 128.7 min, so Jellyfin did not save a resume point).
Rollback: untick "Enable VPP Tone mapping"; set "Minimum resume percentage" back to 5 (Dashboard > Playback > Resume).
Note: picking an embedded PGS (image) subtitle makes Jellyfin read the whole file to extract it; for Oppenheimer (66 GB) it hit Jellyfin's 30-minute extraction timeout and failed. Use the external SRT tracks.

## 2026-12-16: no full-file subtitle reads at play time, including image (PGS/DVD) subs
Evidence: Moonfin requested Stream.pgssub for Oppenheimer's PGS track -> Jellyfin read the whole 66 GB file and hit its 30-min timeout. Survey via PlaybackInfo: with SubtitleMode=Default, 6 Dune: Prophecy episodes auto-selected a "Forced - Czech - PGSSUB" track on play.
Change 1: user danico SubtitleMode Default -> Smart, AudioLanguagePreference/SubtitleLanguagePreference = eng (subs auto-on only when audio isn't English; Czech forced track no longer chosen). Remaining image auto-selects: The Godfather (forced English DVDSUB for Italian dialogue) and Interstellar (default English PGS, already cached).
Change 2: ops/prewarm_subs.py also pre-extracts the image track Jellyfin would auto-select (DefaultSubtitleStreamIndex from PlaybackInfo), requested as Stream.<codec> like Moonfin does. `--dry-run` lists what it would do.
Rollback: user config backup ops/jellyfin-user-config.bak-2026-12-16.json (POST to /Users/{id}/Configuration) or Moonfin/Jellyfin subtitle settings; prewarm_subs.py.bak-2026-12-16.

## 2026-12-16: every title gets English text subs (Bazarr language profiles)
Evidence: library scan found 19 items without an English text subtitle. Cause: Bazarr only searches titles with a language profile; 12/70 movies and 2/10 series (Castlevania, Why Women Kill) had none, because "default profile for new movies" was off (it was on for series).
Change: Bazarr movie_default_enabled=true, movie_default_profile=1 ("Danico": en, pt, pt-BR); profile 1 assigned to the 14 titles; searched + manual best-score fallback. Result: 262/263 items have English text subs (Hansel & Gretel's Halloween: none exist at opensubtitles.com/subdl); 18/18 Portuguese-audio items have Portuguese text subs. Marighella's English sub is a low-score match (51) - timing may be off.
Rollback: Bazarr > Settings > Languages > default settings for movies (untick); per-title profile in Bazarr.

## 2026-12-16: all torrent-site traffic through the VPN + qBittorrent hardening
Evidence: audit showed qBittorrent behind Gluetun (VPN IP, kill switch, no IPv6, DoT DNS) but Prowlarr, FlareSolverr, Byparr and both byparr-proxies reached torrent sites from the HOME IP.
Change:
- prowlarr, flaresolverr, byparr, byparr-proxy, byparr-proxy-eztv now `network_mode: service:gluetun`; their host ports (9696, 8191, 8192, 8888, 8889) are published on gluetun, so Sonarr/Radarr/Lidarr URLs (streamnico.local:9696) are unchanged.
- Byparr listens on 8192 inside the namespace (PORT env); proxies use BYPARR=http://127.0.0.1:8192/v1, eztv proxy PORT=8889.
- Prowlarr: 1337x baseUrl http://127.0.0.1:8888, FlareSolverr proxy host http://127.0.0.1:8191/.
- 1337x upstream 1337x.st -> 1337x.to: .st returns Cloudflare "Access denied" to the ProtonVPN range; .to and 1337xx.to work.
- qBittorrent: bound to tun0, anonymous mode on, encryption required (was "prefer").
Verified: all five services + qBittorrent exit via VPN; indexer tests 6/6 OK; search "dune prophecy" 220 results (80 from 1337x) = same as baseline, 62s vs 110s; Sonarr/Radarr testall OK.
Kill-switch test: `ip link set tun0 down` in gluetun -> prowlarr/byparr/qbittorrent had NO internet (no fallback to home IP); Gluetun self-healed in ~20s; port forwarding got a new port, port-sync.sh (cron */5) applies it.
Rollback: docker-compose.yml.bak-before-vpn-search-2026-12-16 + `docker compose up -d`; Prowlarr URLs back to http://byparr-proxy:8888 and http://flaresolverr:8191/; qbit prefs in ops/qbit-prefs.bak-2026-12-16.json.

## 2026-12-16: download doctor (ops/download_doctor.py, cron every 15 min)
Why: problems found by hand today - Radarr imports blocked ("matched by ID, Manual Import required"), stale queue entries, requests (One Piece) that sat with nothing downloading - would otherwise wait for someone to look.
What it does: imports blocked downloads when Radarr/Sonarr identified every file; clears stale entries; blocklists failed downloads or ones with no progress for 6h so Radarr/Sonarr grab another release; re-searches approved Seerr requests with nothing downloading after 2h (max every 12h); emails "Ready to watch: X" when a request becomes available; emails once per 24h about VPN/qBittorrent disconnected or firewalled >1h, Prowlarr indexers disabled, low disk (<25 GB system, <150 GB media). Max 10 actions per run, lock against overlap, `--dry-run`, thresholds overridable via DOCTOR_* env vars for testing.
Verified: dry runs with forced thresholds flagged the 3 real requests with nothing downloading (Harry Potter, Frisco King, Digger) and correctly left the progressing One Piece download alone; test email delivered via notify.py.
Rollback: remove the download_doctor line from `crontab -e`.

## 2026-12-16: Seerr requests use "4K preferred"; "HD-1080p (no Remux)" profile removed
Seerr default Radarr profile was "HD-1080p (no Remux)" (id 7) while 87/89 movies, recs.py and the nightly enforce job use "4K preferred" (id 8). Seerr default -> 8, the one movie on 7 moved to 8, profile 7 deleted. 4K size is still capped at ~20 Mbit/s by the quality definitions.
Rollback: ops/seerr-settings.bak-2026-12-16.json; recreate the profile in Radarr > Settings > Profiles.
Also moved to profile 8 before the delete: import list "TMDB Popular" and 7 (unmonitored) Radarr collections.

## 2026-12-16: recs-web (music app) playback + rating fixes
- Audio proxy dropped the query string, so `?static=true` never reached Jellyfin: every song was transcoded to AAC on the fly, with no seeking (Accept-Ranges: none). Now passes the full path: original MP3, HTTP 206 range requests work.
- Proxy read the whole file before sending: a 67 MB song took 26 s to start. Now streams in 64 KB chunks: first byte < 0.03 s.
- 👍/👎 sent the Radarr id (library) or 0 (suggestions/shows) instead of the TMDB id; ratings.json had "78" (= Fantastic 4, read as TMDB 78 Blade Runner) and "0". Buttons now send TMDB id / "tv:<tvdb>"; server ignores empty/0; "78" migrated to 617126, "0" dropped.
Rollback: recs/recs_web.py.bak-2026-12-16, recs/ratings.json.bak-2026-12-16; `docker restart recs-web`.

## 2026-12-16: new music app (music-app/, container `music`, :8091)
Why: the old /music page in recs-web was one 982-line file; it didn't learn from listening (0 plays recorded), ➕ added whole discographies, the home showed 50 of 1160 songs, and albums/covers were wrong.
What: separate service (python:3.12-slim, stdlib) + vanilla JS front end (music-app/static). Home (mixes, artist radio, top artists), Discover (Deezer related artists, 30 s previews, "albums from artists you love"), Search (library + online), Library (playlists incl. Liked songs, songs by genre, albums, artists, requests), full-screen player with queue/shuffle/repeat, lock-screen controls.
Learning: every play/skip -> music-app-data/plays.jsonl (+ marked played in Jellyfin). Taste = plays (45-day half-life) + thumbs + Spotify snapshot fading with a 90-day half-life. Discover recomputes every 6 h or after 25 plays.
Album requests: "Get" adds the artist to Lidarr with monitor=none, then monitors + searches only that album (background worker, every 60 s). Status in Library > Requests.
Also: /music on :8090 now redirects to :8091; watchdog checks the music app; old playlists/ratings migrated.
Library: Lidarr renameTracks=true, RenameFiles moved all 1160 files into Artist/Album (Year)/ (map: ops/music-rename-map-2026-12-16.json; naming backup ops/lidarr-naming.bak-2026-12-16.json). Jellyfin: 16 -> 97 albums, covers fixed.
Lidarr profile 3 "Standard": Lossless allowed as least-preferred fallback (backup ops/lidarr-profile3.bak-2026-12-16.json).
Brazilian albums: 80 single-album requests from the Spotify history. Finding: public indexers (1337x/TPB/Nyaa) have almost none of it (10/14 sampled albums: zero releases; rest 0 seeders).
Rollback: docker compose stop music; remove the `music:` block (backup docker-compose.yml.bak-before-music-2026-12-16); recs_web.py.bak-2026-12-16; watchdog.sh.bak-2026-12-16.

## 2026-12-16: Soulseek (slskd) for music the torrent sites don't have
Why: Brazilian albums from the Spotify history had zero torrents (10/14 sampled) or 0 seeders; Soulseek had them (e.g. Acabou Chorare: 158 users).
What: container `slskd` inside the gluetun VPN namespace (web UI :5030 on gluetun), config slskd/slskd.yml (random Soulseek account, creds in .slskd_secret.json, 600). Shares the music library read-only (3 upload slots, 2 MB/s). Downloads to /mnt/media/complete/slskd, kept 7 days.
Bridge (music-app/server.py, slsk_step): a request with no torrent grab 15 min after Lidarr's search -> Soulseek search -> pick one folder whose name contains the album title, track count fits, MP3 >=192k (320 preferred) or FLAC, free upload slot -> download -> Lidarr ManualImport of files it matched to that album (>=75%, no rejections). Failed/stalled (30 min)/wrong files -> next source, max 3; max 4 at a time.
Fixes found on the way: Lidarr's DownloadedAlbumsScan refuses files not from its own clients ("Failed to import") -> ManualImport; matching is accent-insensitive (Tábua == Tabua); self-titled albums need the folder named after the album.
Note: recreating gluetun (new port) cuts the network of every container in its namespace: `docker compose up -d --force-recreate qbittorrent prowlarr flaresolverr byparr byparr-proxy byparr-proxy-eztv` then ./port-sync.sh.
Still unavailable: ~17 requests are compilations/live/EPs or credited to another artist, which Lidarr's metadata profile (Album/Studio/Official only) doesn't list.
Also in the app: "Only in my library" switch (Home/Search/artist pages), "Up next" in the player + toast on start, two-way artist radio + genre-word fallback, Deezer covers for albums Jellyfin has none for.
Rollback: docker compose stop slskd; remove the `slskd:` block and the 5030 port (backup docker-compose.yml.bak-before-slskd-2026-12-16).

## 2026-12-16 20:20: TV lag during Dune, caused by the music app
Evidence: Dune (1080p, 16.8 Mbit/s, DirectPlay) lagged; server idle otherwise. Jellyfin log: 26 full library scans 18:50-19:44, one per album the music app imported (39 Soulseek/Lidarr imports moving files on the same USB SMR disk), plus audio image extraction.
Fix (music-app/server.py): someone_watching() checks Jellyfin sessions (cached 30 s); while a video plays, no new Soulseek downloads, no imports, no rescans. Rescans are of the music library only, batched, after playback ends.

## 2026-12-16: TV Wi-Fi health monitor (ops/tv_wifi_monitor.py, systemd streamnico-wifi-monitor)
Why: 20:10 lag during Dune (1080p 16.8 Mbit/s DirectPlay) with the server idle: ping to TV 26-99 ms (normally 2-8), 4135 TCP retransmits on the stream, router ping 1.6 ms -> Wi-Fi to the TV, not the server. Recovered by itself (~10 ms).
What: while a video plays, every 10 s logs ping avg/max/loss to the playing device + server out Mbit/s, disk busy %, qBittorrent speed to ops/tv_wifi.log ("<< WIFI BAD" when avg > 30 ms or loss > 10%). After 1 min bad: email (max every 2 h) saying whether the server was calm. Logs recovery.
Options not taken yet: TV bitrate cap via Jellyfin remote limit (costs quality always); light ~8 Mbit/s copies of heavy movies.
Rollback: sudo systemctl disable --now streamnico-wifi-monitor.

## 2026-12-16: 15 Mbit/s cap for the TV ("Netflix budget")
Why: tv_wifi.log showed TV ping rising with the stream's own bursts (15-19 Mbit/s -> ~20 ms; 27-34 Mbit/s -> 50-60 ms) and 3.5 MB queued on the server: tonight the Wi-Fi to the TV tops out ~30 Mbit/s, Dune's peaks reach it.
What: Jellyfin only limits "remote" clients. network LocalNetworkSubnets = 192.168.68.0/22 minus 192.168.68.59 (13 CIDRs) + 10/8, 172.16/12, 127/8; system RemoteClientBitrateLimit = 15000000. So the TV (and Tailscale clients) get max 15 Mbit/s; anything above is transcoded (QSV). Other LAN devices unchanged.
Caveat: tied to the TV's IP; tv_wifi_monitor emails if the TV appears at another address. Reserve 192.168.68.59 in the router.
Rollback: restore ops/jellyfin-network.xml.bak-2026-12-16 and set RemoteClientBitrateLimit 0 (backup ops/jellyfin-system.xml.bak-before-cap-2026-12-16), or via Dashboard > Networking / Playback.

## 2026-12-16: Watch tab in the music app + hearts count as likes
tracker.py: IsFavorite (heart) now treated like thumbs up (collections / all seasons). Backup recs/tracker.py.bak-2026-12-16.
music app Watch tab (/#/watch): seeds = Jellyfin movies/shows you liked/hearted (w3), watched (1.5, 120-day half-life), partly watched, plus thumbs in the app. For the top 16 seeds asks Seerr /recommendations (TMDB), keeps vote>=6 & >=150 votes, scores by seed weight x rank x rating. Rows: Ready to watch tonight (already in library), Top picks (2+ seeds agree), Because you liked/watched X, Shows for you. Recomputed every 6 h -> music-app-data/watch.json. Get it = Seerr request (shows: season 1; tracker brings the next). Thumbs down hides it for good.
compose: music mounts ./seerr/settings.json:/secrets/seerr.json:ro (API key). Backup docker-compose.yml.bak-before-watch-2026-12-16.

## 2026-12-17: Watch moved out of the music app
Watch next is now its own service (container watch, port 8092, code/watch-app). Music app is back to playing music only. Watchdog checks the new service.
New LV ubuntu-vg/fast (200G, ext4, /mnt/fast, fstab nofail; fstab backup /etc/fstab.bak-2026-12-17). qbittorrent and slskd mount /mnt/fast/incomplete over /data/incomplete, so their config is unchanged: pieces are written to the SSD, the finished file is moved to the Passport in one sequential write. Compose backup docker-compose.yml.bak-before-fast-2026-12-17. Watch free space: Grafana "Disk space used %" (/mnt/fast).

## 2026-12-17: monitoring (OpenTelemetry)
otelcol (contrib 0.167.0, host network): host_metrics (cpu, load, memory, disks sda/nvme0n1/dm-0/dm-1, filesystems, enp3s0/tailscale0), docker_stats; file_log for every container (via /var/log/streamnico-containers/<name>.log symlinks, refreshed each minute by streamnico-container-logs.timer) and ops/*.log + recs/*.log (own timestamps). Metrics -> Prometheus 3.17 OTLP receiver (127.0.0.1:9090, 30 days), logs -> Loki 3.7 OTLP (127.0.0.1:3100, 14 days, label container_name). Grafana 13.4 on :3001, anonymous read-only; admin password in ~/streamnico/.grafana_admin. Dashboard generated by monitoring/make_dashboard.py. All data under /mnt/fast/monitoring. Collector self-metrics off (host port 8888 taken). Compose backup docker-compose.yml.bak-before-monitoring-2026-12-17.

## 2026-12-18: playback guard also stops unfinished downloads
Found via Grafana: since in-progress downloads live on the SSD, a finishing torrent is copied to the Passport at ~70 MB/s (02:51 and 07:23: 2-3 min at 99% busy). The guard only throttled to 3 MB/s, so a download could finish mid-movie. Now while watching it also stops every unfinished torrent (seeding continues), keeps their hashes in ops/.guard_stopped.json and restarts them 5 min after playback ends. Backup ops/playback_guard.py.bak-2026-12-18.

## 2026-12-18: Passport space in Grafana
ops/disk_usage.py hourly -> ops/disk_usage.log -> Loki -> Grafana section "WD Passport (media disk): space".

## 2026-12-21: Brazilian music: indexers tested, request worker fixed
Question: are there good indexers for Brazilian music?
Measured (22 Brazilian albums, classic MPB to recent): torrent indexers (TPB, LimeTorrents, 1337x) had seeded releases for 13/22, none for newer artists (BaianaSystem, Liniker, Anavitória, Tim Bernardes, Marília Mendonça...). Soulseek had 21/22, usually from 40-260 users. Tried adding Knaben + TorrentDownload: 0 extra albums, removed. Torrent Downloads, Uindex, NoNaMe Club, kickass: Cloudflare-blocked (not added). LimeTorrents can't sync to Lidarr (Lidarr's test needs RSS results in music categories; it has none).
Conclusion: Soulseek is the right source; the failures were in the request worker, not the indexers.
Real causes (state.json, 98 requests: 25 not_found, 16 stuck):
- A torrent Lidarr downloaded but couldn't import (e.g. "78% vs 80% match", "missing tracks") stays in Lidarr's queue, and the worker skipped Soulseek while the album was in the queue: Clube da Esquina and Lô Borges stuck 5 days.
- Artist chosen by name: "Rodríguez" matched a folk-rock band with 0 albums (stuck forever); Banda Eddie "no artist".
- Metadata profile "Standard" lists only studio albums: compilations, EPs, live, soundtracks could never match (15 "Lidarr doesn't list this album").
Fix (music-app/server.py, backup server.py.bak-2026-12-21, state backup music-app-data/state.json.bak-2026-12-21):
- Artist from the album: Lidarr album lookup "artist album" -> MusicBrainz artist id; existing artist by id, else added by id (folder "Name (disambiguation)" if the name is taken). Falls back to the old name match.
- New Lidarr metadata profile 3 "Requests (everything)": Album+EP; Studio, Compilation, Soundtrack, Live, Remix, Mixtape, Demo; Official only (backup ops/lidarr-metadataprofiles.bak-2026-12-21.json). If a requested album isn't listed after 15 min, the artist is switched to it and refreshed.
- Followed artists (monitorNewItems=all): after widening, sweep_widened() un-monitors every newly listed album except requested ones, for 30 min. Verified: Sepultura 27, Novos Baianos 8, Nação Zumbi 3 un-monitored; nothing extra queued.
- Queue items in importFailed/failed, or torrents stalled 3 h: one ManualImport try, else removed + blocklisted, then Soulseek.
- Album choice prefers the exact MusicBrainz release, then plain studio album over compilation/single of the same name.
Also: deleted Lidarr artist 1 (wrong Rodriguez, 0 files); re-queued 22+8 requests.
Verified within 40 min: Clube da Esquina (21/21) and C.S.N.Z. imported, BaianaSystem imported, Banda Eddie x2 downloading, Rodríguez now Sixto Rodriguez, Sepultura/Novos Baianos compilations matched and searching.
Not solvable automatically: MusicBrainz credits "Da Lama ao Caos" to Nação Zumbi (request said Chico Science); request it from Nação Zumbi.

## 2026-12-21: music watchers (doctor + AI tie-breaker) and wrong-language guard
Asked: the same watchers as for movies for music, fixing stuck torrents and finding better name matches; AI (DeepSeek) only if needed.
Reality check: the movie watcher (download_doctor.py) is fully rule-based; it never renames, it re-searches. Same approach here, AI only as last resort.
download_doctor.py (backup download_doctor.py.bak-2026-12-21):
- Lidarr queue now handled too: download Lidarr couldn't import -> ManualImport if every file matched, else blocklist + search another release; failed/stalled 6h -> blocklist (same rules as movies). Dry run: would retry Kairos ("missing tracks").
- 1b. Wrong audio language: newly imported (7 days) movie/episode files whose mediaInfo.audioLanguages has none of the title's original language -> blocklist the release (history/failed), delete file, search again, email. "und"/untagged never triggers. Full-library dry run: 0 hits (Grifters already fixed).
Grifters (Brazilian, Netflix): release "Grifters S01 1080p NF WEB DL HE AAC5 1 H 265 HEVC" had no language tag, so Sonarr assumed Portuguese; content was the Czech dub "Podvodníci" (audio cze only). Marked failed (blocklisted), 8 files deleted, season search grabbed 8x "1080p WEB h264-EDITH".
Music app (music-app/server.py):
- Track-list match (rules): if the album name doesn't match exactly, compare the Deezer track list of the request with each album Lidarr lists; >=60% same songs = match.
- AI (DeepSeek deepseek-chat, temperature 0, JSON) only after that fails: picks a number from real MusicBrainz candidates or null. Its pick is verified by track list once the album is in Lidarr: <50% same songs -> rejected. Test: Chico Science "Da Lama ao Caos" -> Nação Zumbi (92% verified); Erasmo 80 -> AI wrongly said "Erasmo Carlos convida" with confidence; track check 20% -> rejected. So the AI never decides alone.
- Loose name matches ("Erasmo" for "Erasmo 80", "Só morto" for the EP "Só Morto / Burning Night") no longer accepted directly: widen -> track list -> AI.
- Soulseek: if rules reject every folder, DeepSeek picks one from the real folder list (with expected track titles); track count/bitrate re-checked; Lidarr's file matching (>=75%) still gates the import. Max 3 AI calls per request.
- Soulseek query: repeated words removed ("Lô Borges Lô Borges"), retried without accents if 0 results.
- Every AI call logged to music-app-data/ai_decisions.jsonl (prompt, answer, tokens). Key: ~/streamnico/.deepseek_key (600), mounted read-only (compose backup docker-compose.yml.bak-before-music-ai-2026-12-21).
Open: Silo and Clayface have Italian flagged as the default audio track and Jellyfin's PlayDefaultAudioTrack=true; fixing the flags means editing files that are still seeding.

## 2026-12-21: original-language audio track made the default (after seeding)
Why: multi-language releases flag a dub as the default track (Silo: Italian default, English not; Castlevania S2: Portuguese; Frisco King: Italian; One Piece S1: French). Jellyfin user setting PlayDefaultAudioTrack=true, so the TV played the dub.
What: ops/fix_default_audio.py, cron 03:15 UTC (04:15 Amsterdam), log ops/fix_default_audio.log. For MKV movie/episode files with 2+ audio tracks, a track in the title's original language (Radarr/Sonarr originalLanguage) and a different first default track: mkvpropedit sets flag-default on the original track only (header edit, size unchanged), then POST /Library/Media/Updated so Jellyfin re-reads it. Skips files still seeding (hardlinked inode belongs to a torrent not in stoppedUP/pausedUP); a torrent that finished seeding is removed from qBittorrent (files kept) before the edit. Never runs while someone watches; max 60 per run; --dry-run. Installed mkvtoolnix (apt).
Dry run: 24 fixable now (Silo S2, Castlevania S2, Frisco King, Permafrost, Proxies), 23 waiting for seeding (Silo S1, One Piece S1, Iron Man, Ray Gunn, End of Oak Street, Avatar Aang). Test on Silo S02E01: flags flipped, Jellyfin showed eng default within a minute.
Note: qBittorrent allows 3 active uploads and stops seeds at ratio 1 or 24 h; 121 torrents are queuedUP, so "after seeding" can take weeks for some.

## 2026-12-21: qBittorrent seeding/queue limits
Why: files can only get their default audio fixed after seeding, and 121 torrents sat "queuedUP" behind 3 upload slots (weeks). User: "lower seeding time limit", "download more torrents at same time".
- Seeding time limit 24 h -> 2 h (ratio 1 kept, action: stop). Effect within a minute: 44 torrents past 2 h stopped and were cleared by Radarr/Sonarr/Lidarr (library files are hardlinks, kept). Remaining seeding ~1.4 days of slot time.
- Queue: active torrents 8 -> 25, active downloads 20 -> 15 (the 8-total cap was the real limit), active uploads 3 -> 10, "don't count slow torrents" on (stalled ones no longer block slots). Result: 25 active instead of 8.
Backups: ops/qbit-seeding-limits.bak-2026-12-21.json, ops/qbit-queue-limits.bak-2026-12-21.json. The playback guard still stops unfinished downloads and throttles while someone watches.
Note: the qBittorrent API returned 403 on the first setPreferences calls with a fresh login; a new login (204) then worked.

## 2026-12-22 Music requests: never a live recording for a studio request

Problem: "Os Replicantes - Os Replicantes" arrived as a live show (Soulseek folder "Replicantes_Os-Ao_Vivo_2-Live-BR-2000").
Two mistakes stacked up:
1. Album match: the request (Deezer: 1999 RCA compilation, 20 tracks) was matched by title to the MusicBrainz album
   "Os Replicantes" (1996), which is a *Live* album (secondary type Live). Same title, overlapping songs.
2. Folder pick: the rules only gave live folders a -3 score penalty, and the DeepSeek folder pick saw "Ao Vivo 2000"
   and still chose it because the song list matched (a live album has the same song names as the studio one).

Fix (music-app/server.py, backup server.py.bak-2026-12-22, state.json.bak-2026-12-22):
- LIVE_RX = live | ao vivo | en vivo | unplugged | concert. A request whose own title matches it is a live request
  and is left alone.
- is_live_folder(): a Soulseek folder whose path, or most of whose file names ("Song (Live)"), match LIVE_RX is
  skipped completely: not scored, and not shown to the AI. The AI prompt also says never to pick a live recording.
- live_mismatch(): MusicBrainz albums with secondary type Live are dropped from album_candidates, pick_album,
  the track-list match and the AI album candidates.
- Policy: the studio album is just harder to find; keep looking (6 h Soulseek retries) instead of taking a live one.
Tests: 8 folder-name cases (incl. "Alive", "Delivery Man", a request titled "Ao Vivo No Rio") and 5 album-type cases pass.

One-off: deleted the 18 live files (Lidarr trackfile bulk delete, album 860), unmonitored 860, monitored
859 "HOT 20 Os Replicantes" (1999 compilation = the Deezer album), retargeted the request to it; Soulseek
folder "Os Replicantes - 1999 - Hot 20" (20 files) queued. Audit: no other request was matched to a Live album.

## 2026-12-22 Secrets scan of the public repo; TMDB token moved out of the code

- Tailscale: the setup key was revoked in the admin console, so the TS_AUTHKEY line was removed from docker-compose.yml
  (backup docker-compose.yml.bak-before-authkey-removal-2026-12-22). The node keeps its saved login in ./tailscale.
- Scan: 46 real secret values taken from the server (Arr API keys, Jellyfin tokens, qBittorrent, slskd, Seerr, Bazarr,
  Grafana, Gmail, DeepSeek, VPN key, Tailscale key, home public IP, email) were matched against every commit of this
  repo, plus pattern checks (JWT, sk-, gh*_, AKIA, private keys, user:pass@ URLs, long hex strings, emails).
  Result: one leak. The TMDB API read token was in code/recs/tracker.py from commit 88f9f03 (2026-12-16) on.
- Fix: recs.py, tracker.py, recs_profile.py and recs_web.py now read the token from $TMDB_TOKEN or
  recs/.tmdb_token (mode 600, not in the repo). To rotate it, regenerate it on TMDB and replace that one file.

## 2026-12-22 Security scan and hardening

Scan (nothing reachable from the internet: no router forwards incl. UPnP, no public IPv6, Tailscale Funnel off,
no subnet routes/exit node, no Tailscale SSH, no private SSH keys on the server). Found on the LAN/tailnet:
Lidarr and Bazarr had no login and put their API keys in the page; Grafana guests could read all container logs;
SSH accepted passwords. Trivy (CRITICAL/HIGH, fixed-only) on 21 images: FlareSolverr's Chromium 152 had
code-execution bugs (fix in 156); Lidarr bundles .NET 8.0.27 (ASP.NET bypass/tampering; newest image ls53 still
has it); Seerr's is Windows-only; the rest is library noise. Reports in /tmp/trivy/*.json on the server.

Changes (backups *.bak-before-hardening-2026-12-22 / *.bak-before-login-2026-12-22):
1. FlareSolverr removed: unused (1 request in 3 days, Prowlarr's ping; its Prowlarr proxy had no tags, so no
   indexer used it; Byparr does the work). Container, image, compose block and Prowlarr indexer proxy deleted.
   Prowlarr test-all: all 6 indexers OK.
2. Lidarr: Forms login. The Sonarr user row (same Servarr PBKDF2 format) was copied into lidarr.db, so the login
   is the same as Sonarr's. Page no longer contains the API key; API without key 401; music app (key) 200.
3. Bazarr: form login, user danico, generated password in ~/streamnico/.bazarr_login (600). Wrong password 403,
   right one 204; API key access (Sonarr/Radarr) still 200.
4. Grafana: GF_AUTH_ANONYMOUS_ENABLED false (set in docker-compose.yml; the monitoring file was merged into it,
   editing monitoring/compose-monitoring.yml alone does nothing). Without login: 401 / redirect to /login.
   Admin login: user admin, password in ~/streamnico/.grafana_admin (sudo cat).
5. SSH: /etc/ssh/sshd_config.d/01-hardening.conf: no passwords, no keyboard-interactive, root key-only, no X11.
   Checked key-only login first; afterwards key works and password login is refused.
Still open by choice: the music (8091), Watch (8092), recs (8090) apps and homepage (3000) have no login (LAN/tailnet only).

## 2026-12-23 Jellyfin playlists from the Spotify taste snapshot

ops/playlists/jflib.py exports the music library (Jellyfin API, token read from docker-compose.yml at runtime)
to /tmp/jflib.json; ops/playlists/make_playlists.py builds the lists (dry run; the create step was a one-off
POST /Playlists per list, then read back to check count and order).
Song choice per artist: Spotify top tracks (recs/spotify_history.json, 2026-12-13) first, then the artist's Deezer
top songs (public API, only artist names sent), then other studio tracks. Live, demo, remix and "edit" versions are
skipped; of duplicates the studio/oldest version wins. Lists take turns between artists (never one artist twice in a
row); each artist is in one genre list only (Spotify Favourites is the cross-section).
Created: Spotify Favourites 60, Manguebeat & Nordeste 40, Brasil Psicodélico 70s 45, MPB & Samba Soul 50,
Classic & Prog Rock 50, Heavy 40, Alt, Punk & Indie 40, Latin Grooves 30 (355 songs, 313 different).
Spotify artists not in the library yet: Jorge Drexler, Ten Years After, Silvana Estrada, Tom Ribeira, Polyphia,
Glass Beams, Banda Eddie, Khruangbin, CCR, Focus, Black Sabbath, Edu Falaschi, Cuba Vista, Dire Straits, The Doors,
The Rolling Stones, Fabrizio, ELP, Santana, Lô Borges, Paul McCartney, Love.

## 2026-12-23 Playlists v2: split by scene (feedback: Led Zeppelin + Beatles never together)

The 8 lists were replaced by 13, each artist in one list:
BR Metal (Sepultura, Angra) · Hard & Heavy (SOAD, RATM, AC/DC) · Blues, Hard & Prog Rock (Led Zeppelin, Jethro Tull,
Canned Heat, Pink Floyd, Wolfmother) · Songwriters & Folk Rock (Beatles, Rodriguez, Neil Young, J.J. Cale) ·
Tropicália (Mutantes, Gil, Tom Zé, Novos Baianos, Macalé) · MPB (Milton, Belchior, Chico Buarque, João Bosco,
Sérgio Sampaio, Erasmo) · Samba & Samba Rock (Cartola, Jorge Ben Jor, Clube do Balanço, Los Sebosos Postizos) ·
Soul & Groove BR (Tim Maia, Di Melo, João Donato, Guilherme Lamounier, Criolo) · Rock Psicodélico BR 70s (Secos &
Molhados, Arnaldo Baptista, Casa das Máquinas, Ave Sangria, Flaviola, Marconi Notaro) · Manguebeat & Nordeste ·
Alt, Punk & Indie · Latin Grooves · Spotify Favourites. 520 songs; back-to-back check uses normalised artist names
(the library spells some artists several ways).

## 2026-12-23 BR Metal bands requested; playlists update themselves nightly

- Requested via the music app: Viper (Soldiers of Sunrise, Theatre of Fate), Shaman (Ritual, Reason, the latter not
  on Deezer), Andre Matos (Time to Be Free), Edu Falaschi (Vera Cruz), Soulfly (Soulfly, Primitive), Cavalera
  Conspiracy (Inflikted). BR Metal list now: Sepultura, Angra, Viper, Shaman, Andre Matos, Edu Falaschi, Soulfly,
  Cavalera Conspiracy (each joins when its music is in the library).
- music-app fix (backup server.py.bak-2026-12-23): Edu Falaschi was "not found" because MusicBrainz calls him
  "Eduardo Falaschi". names_match() in album_candidates now also accepts word-by-word short forms (same word
  count, each word a prefix, one word equal), only together with an exact album-title match. Note: the app's norm()
  removes spaces, so the word check must use the raw names (the first version compared normed strings and failed).
- ops/playlists/sync_playlists.py, cron 45 3 * * * (04:45 Amsterdam), log ops/playlists/sync.log: exports the
  library, rebuilds the 13 lists, writes them to Jellyfin and the music app (which has its own playlists, keyed by
  Jellyfin ids). Keeps hand edits: songs you add are appended, generated songs you remove stay out (state.json
  holds the last generated list). Tested: removed Toxicity + added a Green Day song by hand, sync kept both edits;
  reverted, sync restored the generated list. Deezer top songs cached 30 days.

## 2026-12-23 — Music app: Back always works, and play on speakers

**Back button.** The old Back called `history.back()` only if `history.length > 1`. That count also includes forward pages and ignores what the browser can actually go back to, so on some paths nothing happened. I couldn't reproduce it in Chromium or WebKit. So instead of guessing the trigger, I made Back not depend on it:
- Every page gets an index in `history.state`, and the app keeps its own list of pages in `sessionStorage`.
- Back uses the browser's history when it can. If the page hasn't changed after 400 ms, it goes to the previous page itself.
- With no history at all (the app opened straight onto a page), it goes to the tab you were last on.
- Search keeps the query and the online results ("Find new music") for the session, so coming back shows them instantly, at the same scroll position.
- Tested in WebKit (iPhone 13 profile): search → artist → album → back → back; a broken `history.back`; opening straight onto an artist page; a page reload.

**Play on other devices.**
- Network scan: Google Cast on the Nest Mini ("bedroom speaker"), Nest Hub ("Living Room Display") and the Samsung Q700B soundbar. AirPlay on the Samsung TV, the soundbar and the MacBook.
- New `cast` service (`cast/caster.py`, pychromecast 14.1.1):
  - Runs on the host network, because finding speakers needs mDNS.
  - Its API is on :8094, guarded by a token in `.cast_token` (mode 600); requests without it get 403.
  - Only the music app calls it, through `host.docker.internal`.
  - The queue lives on the server, so it keeps playing when the phone sleeps.
  - Finished and skipped songs are logged to `/api/play` like phone plays (`why: cast-*`).
- Music app:
  - New endpoints `/api/cast/{devices,status,queue,cmd}`.
  - `/stream/<id>?mp3=1` has Jellyfin make an MP3. It's used for the 23 ALAC songs, which Cast can't play. The library is 2023 MP3, 218 FLAC, 23 AAC and 23 ALAC.
- Phone:
  - Now Playing has a speaker button: This device, the Cast devices, and AirPlay (Safari's own picker).
  - While casting, the mini player says "On <device>". Play, pause, next, previous, seek and queue changes all go to the speaker, and there's a volume slider.
  - Choosing "This device" stops the speaker and carries on locally at the same spot.
- Tested on the Nest Hub at low volume, then the volume was restored:
  - the queue moved to the next song by itself;
  - the ALAC song played through the MP3 fallback;
  - pause, seek, next and stop all worked, from the API and from the phone screens in WebKit.
  - Test plays were removed from plays.jsonl.
- Known limits:
  - Seeking doesn't work in the 23 ALAC songs, because the transcoded stream has no byte ranges.
  - Repeat isn't applied while casting.
  - Phone lock-screen controls don't control the speaker.

## 2026-12-23 — Music app home: playlists first, Top played, "On its way" moved down

- New order: quick tiles → **Your playlists** → Your mixes → **Top played** → top artists → Made for you → Recently added → On its way.
- Your playlists are big cards: a 2×2 collage of album covers, the first three artists, the song count, and a shuffle button.
- Top played (`top_played()` in server.py) replaces "On repeat" and holds 40 songs. Its score combines:
  - the Spotify top-50 tracks, matched to your library by artist and title (the original album is preferred). This part fades with a 90-day half-life from the snapshot date, like `taste()`;
  - plays in this app of 30 s or more (45-day half-life);
  - plays from other Jellyfin apps.

  "Play all" plays it in order.
- Fixed a bug: `taste()` read the Spotify keys `tracks_*_term`, but the snapshot only has `tracks_long`. Spotify top tracks were never counted in taste before.
- Checked in WebKit: section order, Play all (40 songs), the playlist shuffle button, and a tap on song 9 under "more" (it plays song 9).

## 2026-12-23 — Log noise cleanup

- **Jellyfin cover errors** (about 120 a day): the 12 tracks of Jorge Ben Jor's *Samba Esquema Novo* had JPEG covers labelled `image/png`, so Jellyfin's ffmpeg failed on every scan.
  - `ops/fix_cover_mime.py` (mutagen 1.47, run in a throwaway python:3.12-slim container) scanned all 2,253 MP3/FLAC files. Only these 12 were bad.
  - Fixed with `--fix`, which only rewrites the MIME label; file sizes are unchanged and the audio decodes cleanly.
  - Backup in /mnt/fast/backups/samba-esquema-novo-2026-12-23.
  - After a Jellyfin album refresh: 12/12 tracks have covers, and the error is gone.
- **Prowlarr sync errors** (every 6 h): LimeTorrents was pushed to Radarr and Lidarr, and BeTor to Lidarr, and those apps rejected them ("no results in configured categories").
  - New tags: `to-radarr` on 1337x, BeTor, Nyaa, TPB and YTS; `to-lidarr` on 1337x, Nyaa and TPB. The Radarr and Lidarr app entries carry those tags. Sonarr is untagged, so it still gets everything.
  - Each app keeps the same sources it had. A fresh sync logged 0 errors.
  - The settings before the change are in ops/prowlarr-tags-before-2026-12-23.json.
- **Grafana Problems panel**: now excludes `trivy` and Docker's auto-named `adjective_noun` containers. Yesterday's Trivy report had put 366 lines there. No real container uses an underscore. Name future scan containers `--name trivy`.

## 2026-12-23 — Size caps, Lidarr image, Docker cleanup

- The 4K caps were already in place (all *-2160p qualities max 150 MB/min, set 2026-12-17). The biggest files were grabbed before that: Michael (Remux, 89 GB), Oppenheimer (67), Home Alone 2 (38), Fight Club (35), Home Alone (31).
- Radarr Bluray-1080p (was unlimited) and Remux-1080p (was 200) are now max 150 / preferred 140 MB/min, the same as 4K. The bulk `PUT /qualitydefinition/update` returned OK but changed nothing; a PUT per id worked. Backup: ops/radarr_qualitydefinition.backup-2026-12-23.json.
- Lidarr was recreated on the pulled image (840da67c4cb3, Lidarr 3.1.6.5079). Login redirect, API key and no-key 401 all checked. Trivy still finds 10 CRITICAL and 171 HIGH fixable issues in it (.NET), waiting on a LinuxServer update.
- `docker image prune -a`: removed trivy, jellyseerr, overseerr, qb-port-sync and the old Lidarr image. The root filesystem went from 41 GB to 37 GB used. Docker's "12.5 GB reclaimable" figure was wrong. All 23 containers are running.
- System disk: ubuntu-vg is on the 474 GB internal NVMe. ubuntu-lv uses 100 GB and fast uses 200 GB, which leaves 174 GB unallocated. The root filesystem can be grown online with `lvextend -r`.

## 2026-12-24: TV Wi-Fi monitor knows there are two TVs
Why: a false "the TV changed address" email. The house has two Samsung TVs: TV 1 at 192.168.68.59 (the one with the 15 Mbit/s cap) and TV 2 at 192.168.68.68 (different MAC, first seen 2026-12-24 00:00). The monitor assumed one TV and also only looked at the first playing session.
What: tv_wifi_monitor.py has KNOWN_TVS {.59: TV 1 (cap), .68: TV 2 (no cap)}. The address email fires only for a Samsung at an address not in that list (once per address). Every playing session is now pinged and tracked separately, so the Wi-Fi alert names which TV struggles. TV 2 is not capped (it is inside LocalNetworkSubnets); its first night: 29 of 286 samples slow, 10.7 Mbit/s average.
Tested offline with simulated sessions (two TVs + an unknown one) before installing. Backup: ops/tv_wifi_monitor.py.bak-2026-12-24.
Rollback: restore the backup, sudo systemctl restart streamnico-wifi-monitor.

## 2026-12-24: 15 Mbit/s cap for TV 2 too; ping chart per TV; album torrent re-search fixed; 4K swap done
- TV 2 cap: Jellyfin LocalNetworkSubnets now also leaves out 192.168.68.68 (192.168.68.64/26 split into 64/30, 69/32, 70/31, 72/29, 80/28, 96/27; checked in code that only .68 left the LAN set). Jellyfin restarted while nothing played; its log shows the new "Used LAN subnets". Both TVs are now "remote" -> RemoteClientBitrateLimit 15 Mbit/s. Reserve both .59 and .68 in the router. Backup ops/jellyfin-network.xml.bak-2026-12-24. KNOWN_TVS labels and the unknown-address email updated.
- Grafana: "TV Wi-Fi ping" stat and chart are grouped by TV (the IP in each tv_wifi.log line mapped to "TV 1 (capped)" / "TV 2 (capped)" with label_format). Query tested against Loki first; Grafana API confirms both panels. Backup monitoring/make_dashboard.py.bak-2026-12-24.
- Music app album requests: once a request reached the Soulseek retry phase, the 12-hourly torrent re-search never ran (the Soulseek branch always `continue`d first), so 5 requests had one torrent search 65-188 h ago. Now, every 12 h with no Soulseek download active, it falls through to Lidarr AlbumSearch again (logged "asking the torrent indexers again"). Verified on restart: all 5 re-searched. Of those, 4 have no torrent on any indexer; Lô Borges (1972) had a correct FLAC that Lidarr rejected at 78% vs 80% match (composer names in file titles) and was then blocklisted; unblocked and re-grabbed (0 seeders connected at the time). Backup music-app/server.py.bak-2026-12-24.
- 4K swap (approved; Oppenheimer kept): ran 2026-12-23 22:40 UTC once playback stopped. Michael 89.2 -> 12.1 GB (iT WEB-DL Atmos), Home Alone 2 38.1 -> 12.4 GB, Fight Club 35.4 -> 18.2 GB (HDR10), Home Alone 30.7 -> 13.5 GB (Tigole HDR10, replaces an AI upscale). All imported by 00:27, English audio. /mnt/media 1.2T -> 1.1T used.

## 2026-12-24: album import retry accepts Lidarr's "match not close enough" when the files fit the requested album
Why: Lô Borges (1972) downloaded twice and was thrown away twice. Lidarr scored the right files 78 % vs its 80 % bar (composer names in the titles). The app's manual-import retry skipped every file with any rejection, so it imported 0, and since it remembers each tried queue id, the second time it removed and blocklisted the download without retrying.
What: lidarr_manual_import() now also takes files whose only rejection is "Album match is not close enough", still only when Lidarr matched them to exactly the requested album and tracks, and still with the 75 %-of-files rule. Checked offline with Lidarr-shaped data: 15 right files with only that complaint -> imported; wrong album, any other rejection, or 67 % matched -> nothing. Cleared that request's mi_tried, unblocked and re-grabbed the FLAC; at the time of writing its 2 seeders were not connected (the app gives a torrent with no progress 3 h, then goes back to Soulseek). Backup music-app/server.py.bak-2026-12-24b.

## 2026-12-25: manual download hold ("I am using the internet")
What: while ops/.downloads_hold exists, playback_guard behaves as during playback: every unfinished torrent is stopped (new grabs within 15 s), hashes kept in .guard_stopped.json, alternative speed limits on (upload ~100 KB/s). Deleting the file restarts the held downloads on the next 15 s tick and turns the limits off.
download_doctor: a torrent held by the guard (in .guard_stopped.json) no longer counts as stalled, and its 6 h stall clock restarts, so a long hold (or a long movie) can't get a good release blocklisted.
Hold on:  date > ~/streamnico/ops/.downloads_hold      Hold off: rm ~/streamnico/ops/.downloads_hold
Not covered: Soulseek album downloads by the music app (small, through the VPN like torrents).
Backups: ops/playback_guard.py.bak-2026-12-25, ops/download_doctor.py.bak-2026-12-25.

## 2026-12-26: one new show a day (Watch app), unstarted picks removed after 30 days
Why: movies get 1-4 new titles a day from Radarr's TMDB Popular list; Sonarr had no list, so series only came from manual requests (14 shows). The Watch app already ranked ~40 show ideas from your seeds but only as suggestions.
What (watch-app/server.py): auto_loop() runs every 10 min; once a day after 10:00 Amsterdam it recomputes the picks and requests (Seerr, season 1 only, same as "Get it") the best-ranked show that is not in the library/requested, rated >= 7.0 with >= 300 votes, not Kids/News/Soap/Talk, not thumbed down, never picked before. It avoids the "because" seed of the last 3 picks so it's not Silo-alike every day. Picks are kept in watch-app-data/state.json "auto_shows"; new row "New shows added for you" (last 14 days) in the app (index.html shows it from 1 item). Next seasons: tracker.py, when you finish one.
Cleanup (recs/cleanup_report.py, 07:30 daily): auto_remove_unstarted_picks(30) deletes from Sonarr (with files) a pick not started 30 days after it was picked (no played or in-progress episode). Dry run against the real library: a watched show kept, an unstarted one would be deleted, a missing one skipped.
Tested offline (filters, 1/day, seed rotation, nothing-qualifies). First live pick: House of Cards (2013), Sonarr S1 of 6 monitored, profile HD-1080p, S01 pack downloading.
Storage: about 10-20 GB per pick, ~1 a day at most -> about +0.4 TB/month before the 30-day removals and the watched-season deletions.
Config: AUTO_SHOWS_PER_DAY / AUTO_HOUR / AUTO_MIN_VOTE(S) / AUTO_SKIP_GENRES at the top of the daily-pick section. Off: AUTO_SHOWS_PER_DAY = 0.
Backups: watch-app/server.py.bak-2026-12-26, watch-app/static/index.html.bak-2026-12-26, recs/cleanup_report.py.bak-2026-12-26.

## 2026-12-26 (later): never delete downloaded series; all owned shows are taste seeds
On request ("do not delete any of the ones downloaded; use those as basis for my taste; I like all of those"):
- recs/cleanup_report.py: both series deletions are off: auto_remove_unstarted_picks(30) (added earlier today, never ran) and auto_delete_watched_seasons(3) (older; cleanup.log shows it never deleted anything). Watched MOVIE files are still removed 3 days after watching (unchanged).
- watch-app/server.py: every show in Jellyfin is a seed (weight at least 1.0, even unwatched), seeds are de-duplicated per title, and up to 30 seeds are used (was 16). The 14 shows in the library were given a thumbs-up in the Watch app (watch_ratings), so they count as liked. Result: 22 seeds, 68 distinct show suggestions (was ~40, mostly via Silo); "Top picks for you" is 14 shows out of 15.
- Silo and the other shows were never touched: the earlier "would delete Silo" was a dry run with DELETE intercepted.
Backups: watch-app/server.py.bak-2026-12-26, recs/cleanup_report.py.bak-2026-12-26 (from before today's changes).

## 2026-12-26 (later): daily show pick is a 2-episode trial; the rest of season 1 only if you watch
Why: a full season pack is 10-50+ GB (House of Cards S1 was 52.5 GB). Space should only go to shows actually watched.
What (watch-app/server.py):
- trial_add(): the daily pick is added straight to Sonarr (not Seerr) with monitor none + monitorNewItems none, then only S1E1-E2 are monitored and searched (EpisodeSearch). Before committing it checks Sonarr has an approved, seeded release for S01E01 on its own (old shows are often packs only); if not, the series is removed again (no files) and the next candidate is tried (max 6 a day; skipped shows are remembered in auto_skipped).
- trial_watch() every 2 min: once any episode of a trial is played or 10+ minutes in (Jellyfin), all of S1 is monitored, season 1 + monitorNewItems=all set, and a SeasonSearch runs. Next seasons: tracker.py as before.
- App row "New shows added for you" shows a "Try 2 episodes" badge while a pick is a trial.
- docker-compose: watch gets ./sonarr/config.xml read-only (API key). Backup docker-compose.yml.bak-before-trials-2026-12-26.
Sonarr note: setting a season unmonitored via PUT /series also unmonitors its episodes, so episode monitoring must be set after any series PUT.
House of Cards converted: removed the 52.5 GB S01 pack at 3% (not blocklisted), S1E1-E2 monitored only: E01 2.4 GB + E02 2.1 GB (1080p NF WEB-DL) downloading.
Tested offline with fake Sonarr/Seerr/Jellyfin: no single-episode release -> skipped and removed; available -> E1-E2 monitored + searched; not watching -> nothing; watching -> S1 monitored + SeasonSearch once.

## 2026-12-27: TV 1 uncapped again (automatic quality), TV 2 keeps the 15 Mbit/s cap
Why: to see whether TV 1 can do better without the server-side cap (Moonfin/Jellyfin decide automatically).
What: Jellyfin LocalNetworkSubnets 192.168.68.58/32 -> 192.168.68.58/31, so 192.168.68.59 (TV 1) is "local" again and RemoteClientBitrateLimit (15 Mbit/s) no longer applies to it. Checked in code that only .59 was added; .68 (TV 2) is still the only non-local address in 192.168.68.0/24. Jellyfin restarted while nothing played; log "Used LAN subnets" shows 192.168.68.58/31.
Labels: tv_wifi_monitor KNOWN_TVS "TV 1 (no cap, since 2026-12-27)", Grafana legend "TV 1" / "TV 2 (capped)".
Not a limit: streamnico-pacing (fq maxrate 120 Mbit/s per flow) is above the largest file (92 Mbit/s); left as is.
To judge it: Grafana "TV Wi-Fi ping" per TV and ops/tv_wifi.log (PlayMethod, ping, server out Mbit/s).
Rollback: restore ops/jellyfin-network.xml.bak-2026-12-27 to jellyfin/network.xml, docker restart jellyfin (when nothing plays).

## 2026-12-27 (evening): TV 1 capped again at 15 Mbit/s: uncapped it lagged
Evidence (ops/tv_wifi.log, I Play Rocky, DirectStream, uncapped): server out ~21 Mbit/s average, 25.8 peak; whenever the stream pushed past ~20 Mbit/s the TV's ping went from 7 ms to 100-540 ms (186 of 400 samples bad), "degraded" alert at 18:50; server idle (disk 0-6 %, qBittorrent 0). So TV 1's Wi-Fi tops out around 20 Mbit/s; the old 15 Mbit/s cap (not 20) was restored, since 20 would sit right at the lag point.
What: LocalNetworkSubnets back to 192.168.68.58/32 (TV 1 at .59 remote again -> RemoteClientBitrateLimit 15 Mbit/s; TV 2 unchanged). Jellyfin restarted during playback on request (stream stops ~10 s; the cap only applies to newly started streams anyway). Labels back to "TV 1 (15 Mbit/s cap)" / "TV 1 (capped)".
Backup of the uncapped state: ops/jellyfin-network.xml.bak-2026-12-27b.

## 2026-12-27: Android Auto app for the music app ("Streamnico Music")
Why: play the music app in the car through Android Auto. Android Auto shows sideloaded media apps once "Unknown sources" is on in Android Auto's developer settings (tap the version 10x).
What: native Android app (Kotlin, Media3 1.5.1 MediaLibraryService + ExoPlayer), source in code/android-auto/ (built in ~/projects/streamnico-auto on the Mac). The car draws the screens; the app supplies:
- tabs Playlists / Mixes (Top played + genre mixes) / Recent (albums) / Artists (artist -> albums -> songs); every list starts with "Shuffle"; tapping a song queues the whole list from it
- search button and voice ("play BR Metal on Streamnico": playlist/mix by name, then artist, album, song)
- covers via a content:// provider (Android Auto doesn't load http): /img/<id> or /dzcover (Deezer keys are already URL-encoded; the http->https redirect to Deezer's CDN is followed by hand, 300x300)
- streams /stream/<id> (range requests, seeking works); plays logged to /api/play with why "android-auto" (>= 1 s), like the web app
- server: http://streamnico:8091 (Tailscale MagicDNS, works anywhere with Tailscale on), fallback http://192.168.68.81:8091; library cached on the phone
- targetSdk 34 on purpose: with 35 Android 15 denies audio focus to background apps ("Focus request DENIED"), and a car player starts in the background
Tested in an Android 15 emulator (instrumented test CarFlowTest driving it like Android Auto, via a MediaBrowser, against the real music app through an SSH tunnel): 4 tabs, 14 playlists, 9 mixes, 40 recent albums, 66 artists; Deezer cover 43 KB; tap song 4 of BR Metal -> queue 50 from index 3, playing; next, seek to 60 s; search "angra" 56 results; voice "br metal" playing; plays logged. Test plays removed from plays.jsonl afterwards. Not tested: a real car / Android Auto's own Desktop Head Unit (needs the Android Auto app signed in).
APK: http://192.168.68.81:8091/android/StreamnicoMusic-1.0.apk (music-app/static/android/), sha256 01334fa48149df973e379b672a4cae0ee97bedfe98b3bc10e4e2638fbb73cedc. Build: JAVA_HOME=$(brew --prefix openjdk@17) ./gradlew assembleRelease.
