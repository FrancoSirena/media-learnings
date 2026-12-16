# Playback stability: why the Samsung TV stopped mid-way, and what fixed it

*Diagnosed and fixed 15–16 Dec 2026. The changelog with every command and rollback is in [`code/ops/CHANGELOG-server.md`](../code/ops/CHANGELOG-server.md).*

## The symptom

Pressing play in Moonfin or Jellyfin for Tizen on the Samsung TV worked for a few minutes, then stopped. Sometimes it showed a spinner forever, sometimes "fetching subtitles" took ages. Earlier attempts (pi sessions, 7–15 Dec) guessed at Moonfin, the Tizen app, AVPlay, Wi-Fi and server load, changing things without measuring.

**The approach that worked:** measure first, change one thing, measure again. Every claim below has a number behind it.

## The decisive clue

The same episode (Stranded S04E01), from the same server, over the same Wi-Fi, **played 53 minutes fine in the TV's web browser** but stopped after about 4 minutes in the native app. That rules out "the Wi-Fi is broken", "the disk is dying" and "the file is bad", and points at *what the server was doing at the moment the native app pressed play*.

## Root causes, in the order they were found

### 1. Subtitle extraction on first play

The first time a file with embedded subtitles plays, Jellyfin extracts the subtitle track by **reading the entire file** (several GB) from the USB disk, while the TV is streaming from the same disk.

- Measured: 58 s, 3 min 48 s, 4 min 40 s, 8 min 34 s (Marty Supreme) per file.
- 150 of 261 files have more than 10 embedded subtitle tracks. Only 3 were cached.

**Fix:** `code/ops/prewarm_subs.py` runs nightly (cron 02:30, 3 h budget). It asks Jellyfin to extract every uncached subtitle ahead of time, and pauses whenever someone is watching. The first run processed 209 files. Now: "0 files need extraction".

**Result:** the episode that failed at about 4 minutes played past 12 minutes without a single glitch.

> **Lesson:** "first play is slow, replay is fine" means a cache is being built at play time. Build it ahead of time.

### 2. Torrents competing for the disk

- An earlier "upload cap" used `global_up_limit`, which **isn't a real qBittorrent setting**. qBittorrent silently ignored it: 266 GB were uploaded in 29 h, meaning constant random reads on an SMR USB disk.
- The alternate-speed schedule was backwards: throttled 08–19 on weekdays, **full speed in the evening**, when we watch.

**Fix:**
- `code/ops/playback_guard.py` (systemd `streamnico-playback-guard`) polls Jellyfin `/Sessions` every 15 s. While any video plays, it switches qBittorrent to alt speed (3 MB/s down, 100 KB/s up). It releases 5 min after the last playback ends.
- The real upload cap is now `up_limit` = 1 MB/s.
- Seeding stops at ratio 1.0 or 24 h.

> **Lesson:** after setting a config value through an API, **read it back**. A silently ignored key looks exactly like success.

### 3. Bufferbloat: the server floods the Wi-Fi queue

The server sent as fast as TCP CUBIC allowed, which fills the Wi-Fi access point's queue. The app's small control messages (progress reports, keep-alives) then wait behind seconds of video.

- Laptop test, full-speed pull from Jellyfin:

  | Setup | p90 latency | max latency |
  |---|---|---|
  | CUBIC | 35 ms | 55 ms |
  | BBR | 29–32 ms | 35–38 ms |
  | BBR + `fq maxrate 120mbit` | **6.9 ms** | **8.3 ms**, the same as idle |

**Fix:**
- BBR on the host: `code/system/90-streamnico-bbr.conf`, `bbr.conf`.
- BBR inside the Jellyfin container: compose `sysctls:`, because containers have their own network namespace and **don't inherit the host's congestion control**.
- Per-flow pacing: `streamnico-pacing.service` runs `tc qdisc replace dev enp3s0 root fq maxrate 120mbit`.

> **Lesson:** a sysctl set on the host doesn't reach a container's network namespace. Check from inside: `docker exec jellyfin cat /proc/sys/net/ipv4/tcp_congestion_control`.

### 4. The TV's Wi-Fi is the real ceiling (~35–45 Mbit/s)

Measured live while the TV played The Prestige and Oppenheimer:

- The TV never pulls more than **32–36 Mbit/s**, even when it's hungry. The laptop on the same Wi-Fi pulls 550 Mbit/s.
- The TV's ping is 5 ms between bursts, and 53 ms p50 / 637 ms max while it pulls. That pattern means the link is saturated.

Against that ceiling:

| File | Avg bitrate | Result over TV Wi-Fi |
|---|---|---|
| Normal episodes / 1080p | ~3 Mbit/s (median) | plenty of headroom |
| The Prestige 4K HDR | 26.8 | borderline, but played |
| Oppenheimer 4K **60 fps** AI-upscale | 49.3 | movie advanced 67 s in 117 s, constant spinners |
| Michael (UHD Blu-ray remux, DV P7 + Atmos, 89 GB) | 92.4 | can't play over this Wi-Fi |

Direct play has **no adaptive bitrate**, unlike Netflix. If the file is bigger than the pipe, it stalls.

**Fix:** Radarr 2160p quality definitions are capped at 150 MB/min (≈ 20 Mbit/s). New 4K grabs are Netflix-class (≈ 15–20 Mbit/s); existing files are untouched.

> **Lesson:** `MB/min × 8 / 60 = Mbit/s`. 150 MB/min = 20 Mbit/s, 250 = 33.

### 5. Hardware decoding was only half on (the N150 wasn't the problem)

With Moonfin limited to 20 Mbit/s, Oppenheimer **wouldn't start**. The transcode log showed `speed=0.48x`: the server produced 30 frames/s for a 60 frames/s film.

Jellyfin's `HardwareDecodingCodecs` listed only `h264` and `vc1`. **HEVC was being decoded in software** on the CPU, while the N150's video engine (QSV) was only used for encoding.

- Benchmark on the same file: `hevc_qsv` decode → `scale_qsv` → `h264_qsv` encode = **1.57× (94 fps)**.
- Live after the change: Jellyfin picked `-hwaccel vaapi` + `scale_vaapi` + `h264_qsv` and ran at **1.41×**.

**Fix:** enable HEVC, VP9 and AV1 hardware decoding (Dashboard → Playback → Transcoding; applied live via `POST /System/Configuration/encoding`, no restart).

**Result:** with Moonfin's max bitrate at 20 Mbit/s, Oppenheimer re-encodes to 1440p, the movie advances at exactly real time, and plays "without a glitch".

> **Lesson:** "hardware acceleration: QSV" doesn't mean everything is accelerated. Read the actual ffmpeg command in the Jellyfin log. If there's no `-hwaccel` before `-i`, decoding is happening on the CPU.

## Smaller fixes along the way

- **Watchdog:** it used to restart Jellyfin after one 10 s timeout, which could happen mid-movie. It now checks `/health` and needs **two consecutive failures** (`code/watchdog.sh`).
- **Network:**
  - The box was on cable **and** Wi-Fi, with two default routes and a wrong netmask. Ping to the router was 30 ms.
  - It's now wired-only with the correct /22 (`code/system/50-cloud-init.yaml`), and router ping is 1.4 ms.
  - cloud-init is told not to rewrite netplan (`99-disable-network-config.cfg`).
  - The change was applied with `netplan try`, so it would roll back automatically if SSH dropped.
- **Cleanup job:** torrents in `missingFiles` state are now removed from qBittorrent, keeping their files.
- **No English subtitle on Oppenheimer:**
  - Its only English track was embedded **PGS**: pictures of text, copied from the Blu-ray disc. Moonfin doesn't list it, and showing it would force a burn-in transcode.
  - Bazarr treated it as "English already present", so it never fetched an `.srt`.
  - **Fix:** Bazarr `ignore_pgs_subs` and `ignore_vobsub_subs` turned on; English `.srt` downloaded for Oppenheimer, Home Alone 2, Spider-Verse, Spirited Away and The Godfather.

  > **Lesson:** a subtitle track "existing" isn't the same as the TV app being able to show it. Text formats (SRT) are safe everywhere; image formats (PGS/VobSub) are not.
- **Image subtitles still caused full-file reads at play time:**
  - Selecting Oppenheimer's PGS track made Moonfin request `Stream.pgssub`. Jellyfin read the whole 66 GB file for it, competing with playback, then hit its **30-minute extraction timeout** and saved nothing.
  - Unlike text tracks (one read extracts all of them), **each image track is a separate full read**.
  - A `PlaybackInfo` survey found 6 *Dune: Prophecy* episodes where Jellyfin **automatically** turned on a "Forced – Czech – PGSSUB" track at play.
  - **Fix:**
    - The user's subtitle mode is now **Smart** with English audio and subtitle preference. Subtitles switch on by themselves only when the audio isn't English, so the Czech track isn't chosen.
    - The nightly prewarm also pre-extracts whichever image track Jellyfin would still auto-select: The Godfather's forced English (Italian dialogue) and Interstellar's default English.
- **HDR looked grey when re-encoded:**
  - Michael (Dolby Vision / HDR10) re-encoded without tone mapping came out flat and grey.
  - OpenCL tone mapping isn't available in this container (`No such device`). Intel **VPP** tone mapping is.
  - **Fix:** with VPP enabled, the chain is `scale_vaapi → procamp_vaapi → tonemap_vaapi` and the transcode runs at **2.72×**: free, because it happens on the video engine.
- **"It restarted from the beginning":** Jellyfin only saves a resume point after `MinResumePct` (5%) of the runtime. 4:38 of a 129-minute film is 3.6%, so nothing was saved. Lowered to 1%.

## Ruled out by measurement

- **The server dropping paused streams:** pauses of 10 s to 5 min held fine, locally and over Wi-Fi.
- **USB disk resets or I/O errors:** none since the 14 Dec replug.
- **Jellyfin treating the TV as a remote client:** the LAN subnets include 192.168.0.0/16, and there are no remote bitrate limits.

## How to choose what to play, and settings

| Content | Moonfin max bitrate | Why |
|---|---|---|
| Episodes, 1080p, 4K ≤ ~27 Mbit/s | **Auto / max** | direct play, original quality, fits the Wi-Fi |
| Heavy 4K (Oppenheimer, Home Alone 1–2) | **20 Mbit/s** | server re-encodes to 1440p in real time |
| Michael (92 Mbit/s) | 20 Mbit/s or replace the file | too big even for re-encoding comfort |

**Best upgrade, free:** an Ethernet cable to the TV. Samsung's port is 100 Mbit/s with no Wi-Fi queueing, so everything except Michael would direct-play at full quality.

## Debugging toolkit (reuse these)

- `code/ops/tvwatch.py`: every 10 s, logs server TX Mbit/s, TV ping and Jellyfin session position. Playback position vs. wall clock tells you instantly whether the TV keeps up.
- Jellyfin transcode logs: `/config/log/FFmpeg.Transcode-*.log`. Look at `speed=`; under 1.0× will stall.
- `tc -s qdisc show dev enp3s0`: pacing stats.
- Before/after latency test: pull a big file at full speed while pinging; compare p50/p90/max.

## Keeping downloads healthy without babysitting

`code/ops/download_doctor.py` runs every 15 minutes (cron) and does what was done by hand on 16 Dec:

| Problem | Automatic fix |
|---|---|
| Finished download blocked: "matched by ID, Manual Import required" | imports it when Radarr/Sonarr identified every file; else emails you |
| Queue entry for a movie already in the library | clears the entry |
| Failed download, or no progress for 6 h (dead torrent) | blocklists that release, so Radarr/Sonarr grab another |
| Approved request with nothing downloading after 2 h | searches again (at most every 12 h); emails if nothing after 3 days |
| Request became available | emails **"Ready to watch: …"** |
| VPN/qBittorrent disconnected, port not forwarded > 1 h, search sites disabled, disk low | one email per problem per day |

> **Lesson:** automate the checks you find yourself doing by hand, but give the automation limits (max actions per run, dry-run mode, a lock) and make it report what it did.

