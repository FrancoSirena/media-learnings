#!/usr/bin/env python3
"""Playback guard: while anyone is watching video on Jellyfin, throttle qBittorrent
(alternative speed limits) so torrent reads/writes never compete with the stream on the
USB drive. Un-throttles 5 minutes after the last playback ends.
Same while ops/.downloads_hold exists (manual hold, e.g. when the internet is needed).

Also STOPS every unfinished download while watching (seeding continues): unfinished
pieces live on the SSD (/mnt/fast/incomplete) and a finishing torrent is copied to the
Passport at full speed (2-3 min at ~99% busy), which would stall the stream. Stopped
hashes are kept in .guard_stopped.json so a restart never forgets to start them again."""
import json, os, time, urllib.request, urllib.parse, http.cookiejar
JF = "http://127.0.0.1:8096"; JF_TOKEN = "<redacted>"
QB = "http://127.0.0.1:8081/api/v2"; QB_USER, QB_PASS = "admin", \"<redacted>\"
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

STOPPED_FILE = "/home/franco_sirena/streamnico/ops/.guard_stopped.json"
# Manual hold ("I am using the internet"): while this file exists, act as if someone is watching:
# unfinished downloads stay stopped and alt speed limits are on. Delete it to resume.
HOLD_FILE = "/home/franco_sirena/streamnico/ops/.downloads_hold"


def load_stopped():
    try:
        return set(json.load(open(STOPPED_FILE)))
    except Exception:
        return set()


def save_stopped(h):
    json.dump(sorted(h), open(STOPPED_FILE, "w"))


def hold_downloads(stopped):
    """Stop unfinished torrents that are still running; returns names stopped now."""
    ts = json.loads(qb_call("/torrents/info?filter=downloading"))
    new = [t for t in ts if t["progress"] < 1 and t["hash"] not in stopped]
    if new:
        qb_call("/torrents/stop", {"hashes": "|".join(t["hash"] for t in new)})
        stopped |= {t["hash"] for t in new}
        save_stopped(stopped)
    return [t["name"][:60] for t in new]


def release_downloads(stopped):
    if stopped:
        qb_call("/torrents/start", {"hashes": "|".join(stopped)})
        n = len(stopped)
        stopped.clear()
        save_stopped(stopped)
        return n
    return 0


stopped = load_stopped()
last_watch = 0
log("playback guard started (%d downloads held from before)" % len(stopped))
while True:
    try:
        now_playing = watching()
        if now_playing: last_watch = time.time()
        manual = os.path.exists(HOLD_FILE)
        want = 1 if manual or time.time() - last_watch < HOLD else 0
        why = "manual hold (ops/.downloads_hold)" if manual else "watching: " + "; ".join(now_playing)
        mode = int(qb_call("/transfer/speedLimitsMode").strip())
        if mode != want:
            qb_call("/transfer/toggleSpeedLimitsMode", {})
            log(("THROTTLE torrents - " + why) if want else "un-throttle torrents (no playback for 5 min, no manual hold)")
        if want:
            held = hold_downloads(stopped)
            if held:
                log("stopped unfinished downloads (%s): %s" % ("manual hold" if manual else "watching", "; ".join(held)))
        elif stopped:
            log("restarted %d held downloads" % release_downloads(stopped))
    except Exception as e:
        log(f"warn: {e!r}")
    time.sleep(POLL)
