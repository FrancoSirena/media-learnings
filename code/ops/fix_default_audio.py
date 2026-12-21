#!/usr/bin/env python3
"""Make the original-language audio track the default one, once a file is no longer seeding.

Why: some multi-language releases flag a dub as the default audio track (Silo: Italian first,
English not default). Jellyfin plays the default track (user setting PlayDefaultAudioTrack), so the
TV started those in Italian.

What it does (nightly, cron):
  - every movie (Radarr) and episode (Sonarr) file that is MKV, has 2+ audio tracks, has a track in
    the title's original language, and whose default audio track is NOT that language
  - skips files still seeding in qBittorrent (editing them would corrupt the torrent's pieces);
    a torrent that finished seeding (stopped after its ratio/time limit) is removed from qBittorrent
    first, files kept, so it can never be resumed with changed data
  - mkvpropedit flips only the header flags (no remux, a few bytes written), then tells Jellyfin
    the file changed so it re-reads the tracks
  - does nothing while someone is watching; max MAX_EDITS files per run; --dry-run shows the plan
"""
import json, os, re, subprocess, sys, time, urllib.parse, urllib.request
import http.cookiejar as cookiejar

BASE = "/home/franco_sirena/streamnico"
DRY = "--dry-run" in sys.argv
MAX_EDITS = 60
HOST_MEDIA = "/mnt/media"          # containers see it as /data
QB = "http://127.0.0.1:8081/api/v2"
DONE_SEEDING = {"stoppedUP", "pausedUP"}

LANG = {"English": ("eng", "en"), "Portuguese": ("por", "pt"), "Spanish": ("spa", "es"), "French": ("fre", "fra", "fr"),
        "German": ("ger", "deu", "de"), "Italian": ("ita", "it"), "Japanese": ("jpn", "ja"), "Korean": ("kor", "ko"),
        "Chinese": ("chi", "zho", "cmn", "yue", "zh"), "Hindi": ("hin", "hi"), "Tamil": ("tam", "ta"), "Telugu": ("tel", "te"),
        "Swedish": ("swe", "sv"), "Danish": ("dan", "da"), "Norwegian": ("nor", "nob", "nno", "no", "nb"), "Finnish": ("fin", "fi"),
        "Dutch": ("dut", "nld", "nl"), "Polish": ("pol", "pl"), "Russian": ("rus", "ru"), "Czech": ("cze", "ces", "cs"),
        "Turkish": ("tur", "tr"), "Thai": ("tha", "th"), "Arabic": ("ara", "ar"), "Hebrew": ("heb", "he"), "Greek": ("gre", "ell", "el"),
        "Hungarian": ("hun", "hu"), "Ukrainian": ("ukr", "uk"), "Icelandic": ("ice", "isl", "is")}

lines = []
def log(m): lines.append(time.strftime("%F %T ") + m)

def key(app): return re.search(r"<ApiKey>(\w+)</ApiKey>", open(f"{BASE}/{app}/config.xml").read()).group(1)
ARR = {"radarr": ("http://127.0.0.1:7878/api/v3", key("radarr")), "sonarr": ("http://127.0.0.1:8989/api/v3", key("sonarr"))}
def arr(app, path):
    u, k = ARR[app]
    return json.load(urllib.request.urlopen(urllib.request.Request(u + path, headers={"X-Api-Key": k}), timeout=120))

JF_TOKEN = re.search(r"JELLYFIN_TOKEN: *([0-9a-f]{32})", open(f"{BASE}/docker-compose.yml").read()).group(1)
def jf(path, body=None):
    r = urllib.request.Request("http://127.0.0.1:8096" + path, method="POST" if body is not None else "GET",
                               data=json.dumps(body).encode() if body is not None else None,
                               headers={"Authorization": 'MediaBrowser Token="%s"' % JF_TOKEN, "Content-Type": "application/json"})
    raw = urllib.request.urlopen(r, timeout=30).read()
    return json.loads(raw) if raw else None

def watching():
    for s in jf("/Sessions?ActiveWithinSeconds=900") or []:
        n = s.get("NowPlayingItem") or {}
        if n.get("MediaType") == "Video" or n.get("Type") in ("Movie", "Episode"):
            return True
    return False

# qBittorrent: which inode belongs to which torrent
QB_PASS = re.search(r'QB_USER, QB_PASS = "[^"]*", "([^"]+)"', open(f"{BASE}/ops/playback_guard.py").read()).group(1)
qb = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cookiejar.CookieJar()))
qb.open(QB + "/auth/login", data=urllib.parse.urlencode({"username": "admin", "password": QB_PASS}).encode(), timeout=20)
def qb_get(p): return json.loads(qb.open(QB + p, timeout=30).read() or b"null")

def host(p): return HOST_MEDIA + p[len("/data"):] if p.startswith("/data/") else p

def torrent_inodes():
    m = {}
    for t in qb_get("/torrents/info"):
        root = host(t.get("content_path") or "")
        paths = [root] if os.path.isfile(root) else [os.path.join(d, f) for d, _, fs in os.walk(root) for f in fs]
        for p in paths:
            try: m[os.stat(p).st_ino] = t
            except OSError: pass
    return m

def audio_tracks(path):
    d = json.loads(subprocess.run(["mkvmerge", "-J", path], capture_output=True, text=True, timeout=120).stdout or "{}")
    out = []
    for t in d.get("tracks", []):
        if t.get("type") == "audio":
            p = t.get("properties", {})
            out.append({"num": p.get("number"), "lang": (p.get("language") or "").lower(),
                        "ietf": (p.get("language_ietf") or "").lower(), "default": bool(p.get("default_track"))})
    return out

def is_lang(t, codes):
    return t["lang"] in codes or t["ietf"].split("-")[0] in codes

def plan_for(path, original):
    codes = LANG.get(original)
    if not codes or not path.lower().endswith(".mkv") or not os.path.exists(path):
        return None
    tr = audio_tracks(path)
    if len(tr) < 2:
        return None
    orig = [t for t in tr if is_lang(t, codes)]
    if not orig:
        return None
    defaults = [t for t in tr if t["default"]]
    first_default = defaults[0] if defaults else tr[0]      # what players pick
    if is_lang(first_default, codes) and len(defaults) <= 1:
        return None
    want = orig[0]
    return {"tracks": tr, "want": want, "now": first_default}

def main():
    if not DRY and watching():
        print(time.strftime("%F %T ") + "someone is watching: skipped"); return
    files = []
    for m in arr("radarr", "/movie"):
        f = m.get("movieFile")
        if f: files.append((m["title"], host(f["path"]), (m.get("originalLanguage") or {}).get("name"), "movie"))
    for s in arr("sonarr", "/series"):
        lang = (s.get("originalLanguage") or {}).get("name")
        for f in arr("sonarr", f"/episodefile?seriesId={s['id']}"):
            files.append((s["title"], host(f["path"]), lang, "episode"))
    inodes = None
    edits = seeding = 0
    changed_paths = []
    for title, path, lang, kind in files:
        p = plan_for(path, lang)
        if not p:
            continue
        st = os.stat(path)
        t = None
        if st.st_nlink > 1:
            if inodes is None: inodes = torrent_inodes()
            t = inodes.get(st.st_ino)
        if t and t["state"] not in DONE_SEEDING:
            seeding += 1
            log(f"WAIT (still seeding, {t['state']}): {os.path.basename(path)}")
            continue
        if edits >= MAX_EDITS:
            log("CAP reached"); break
        desc = f"{title}: default audio {p['now']['lang'] or p['now']['ietf']} -> {p['want']['lang'] or p['want']['ietf']} ({os.path.basename(path)})"
        if DRY:
            log("DRY-RUN would fix " + desc + (f" [remove finished torrent '{t['name']}' first]" if t else "")); edits += 1; continue
        if watching():
            log("someone started watching: stopping"); break
        if t:
            qb.open(QB + "/torrents/delete", data=urllib.parse.urlencode({"hashes": t["hash"], "deleteFiles": "false"}).encode(), timeout=30)
            log(f"removed finished torrent from qBittorrent (files kept): {t['name']}")
            for ino in [i for i, x in inodes.items() if x["hash"] == t["hash"]]: inodes.pop(ino)
        cmd = ["mkvpropedit", "-q", path]
        for a in p["tracks"]:
            cmd += ["--edit", f"track:{a['num']}", "--set", f"flag-default={1 if a['num'] == p['want']['num'] else 0}"]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        if r.returncode != 0:
            log(f"ERROR mkvpropedit {path}: {(r.stdout + r.stderr).strip()[:200]}"); continue
        edits += 1
        changed_paths.append("/data" + path[len(HOST_MEDIA):])
        log("FIXED " + desc)
    if changed_paths:
        try:
            jf("/Library/Media/Updated", {"Updates": [{"Path": p, "UpdateType": "Modified"} for p in changed_paths]})
            log(f"told Jellyfin about {len(changed_paths)} changed file(s)")
        except Exception as e:
            log(f"ERROR Jellyfin notify: {e}")
    log(f"done: {edits} {'planned' if DRY else 'fixed'}, {seeding} waiting for seeding to finish")
    print("\n".join(lines))

if __name__ == "__main__":
    main()
