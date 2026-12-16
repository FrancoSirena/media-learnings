#!/usr/bin/env python3
"""Playback guard: while anyone is watching video on Jellyfin, throttle qBittorrent
(alternative speed limits) so torrent reads/writes never compete with the stream on the
USB drive. Un-throttles 5 minutes after the last playback ends."""
import json, time, urllib.request, urllib.parse, http.cookiejar
JF = "http://127.0.0.1:8096"; JF_TOKEN = "<REDACTED_JELLYFIN_KEY>"
QB = "http://127.0.0.1:8081/api/v2"; QB_USER, QB_PASS = "admin", "<REDACTED_QB_PASSWORD>"
HOLD = 300; POLL = 15
jar = http.cookiejar.CookieJar()
qb = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

def log(msg): print(time.strftime("%F %T"), msg, flush=True)

def qb_call(path, data=None):
    body = urllib.parse.urlencode(data).encode() if data is not None else None
    for attempt in (1, 2):
        try:
            return qb.open(QB + path, data=body, timeout=10).read().decode()
        except urllib.error.HTTPError as e:
            if e.code in (401, 403) and attempt == 1:
                qb.open(QB + "/auth/login", data=urllib.parse.urlencode({"username": QB_USER, "password": QB_PASS}).encode(), timeout=10)
                continue
            raise

def watching():
    req = urllib.request.Request(JF + "/Sessions", headers={"Authorization": f"MediaBrowser Token=\"{JF_TOKEN}\""})
    sessions = json.load(urllib.request.urlopen(req, timeout=10))
    return [str(s.get("Client")) + ": " + str(s["NowPlayingItem"].get("Name")) for s in sessions
            if (s.get("NowPlayingItem") or {}).get("MediaType") == "Video"]

last_watch = 0
log("playback guard started")
while True:
    try:
        now_playing = watching()
        if now_playing: last_watch = time.time()
        want = 1 if time.time() - last_watch < HOLD else 0
        mode = int(qb_call("/transfer/speedLimitsMode").strip())
        if mode != want:
            qb_call("/transfer/toggleSpeedLimitsMode", {})
            log(("THROTTLE torrents - watching: " + "; ".join(now_playing)) if want else "un-throttle torrents (no playback for 5 min)")
    except Exception as e:
        log(f"warn: {e!r}")
    time.sleep(POLL)
