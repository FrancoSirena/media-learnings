#!/usr/bin/env python3
"""Download doctor: runs every 15 min, fixes the download problems that used to need a human,
and emails only when something is ready to watch or truly needs attention.

What it does each run
  1. Arr queues (Radarr + Sonarr + Lidarr)
     - Lidarr download it couldn't import -> imports it if every file matched, otherwise
       blocklists that release and lets Lidarr try another.
     - "Manual import required" / "matched by ID" -> imports it if Radarr/Sonarr already
       identified every file and nothing is rejected; clears the entry if the movie is
       already in the library.
     - Download with no progress for STALL_HOURS (dead / no seeders) -> removes it,
       blocklists that release and lets Radarr/Sonarr grab an alternative.
     - Failed downloads -> same (blocklist + alternative).
  1b. Wrong audio language: a newly imported movie/episode whose audio has none of the
     title's original language (e.g. a Czech dub of a Brazilian series) -> blocklist the
     release, delete the file, search again, email.
  2. Requests (Seerr)
     - Approved but nothing downloading or downloaded after SEARCH_AFTER_HOURS -> asks
       Radarr/Sonarr to search again (at most every RESEARCH_EVERY_HOURS).
     - Became available / partially available -> "ready to watch" email.
     - Still nothing after GIVE_UP_HOURS -> listed once in an email as "not found".
  3. Health (email once per problem per 24 h)
     - qBittorrent not connected through the VPN, or "firewalled" for > 1 h
     - Prowlarr indexers disabled after failures
     - Disk space low (system disk / media disk)

Safe by design: every action is logged; `--dry-run` shows what it would do; a lock prevents
overlapping runs; per-run caps stop it from doing anything en masse.
"""
import fcntl, glob, json, os, re, shutil, sys, time, urllib.parse, urllib.request
import http.cookiejar as cookiejar

BASE = "/home/franco_sirena/streamnico"
DRY = "--dry-run" in sys.argv
STATE_FILE = f"{BASE}/ops/.doctor-state.json" + (".dry" if DRY else "")
QUIET = "--quiet" in sys.argv          # cron: print only when something happened

STALL_HOURS = float(os.environ.get("DOCTOR_STALL_HOURS", 6))            # no progress at all for this long -> try another release
SEARCH_AFTER_HOURS = float(os.environ.get("DOCTOR_SEARCH_AFTER_HOURS", 2))     # approved request with nothing grabbed -> search again
RESEARCH_EVERY_HOURS = float(os.environ.get("DOCTOR_RESEARCH_EVERY_HOURS", 12))  # don't hammer indexers
GIVE_UP_HOURS = float(os.environ.get("DOCTOR_GIVE_UP_HOURS", 72))         # tell the human it can't be found
MAX_ACTIONS = 10           # safety cap per run
ALERT_REPEAT_HOURS = 24
DISK_MIN_GB = {"/": 25, "/mnt/media": 150}

QB = "http://127.0.0.1:8081/api/v2"
QB_USER = "admin"
QB_PASS = re.search(r'QB_USER, QB_PASS = "[^"]*", "([^"]+)"', open(f"{BASE}/ops/playback_guard.py").read()).group(1)

def apikey(app):
    return re.search(r"<ApiKey>(\w+)</ApiKey>", open(f"{BASE}/{app}/config.xml").read()).group(1)

ARR = {
    "radarr": {"url": "http://127.0.0.1:7878/api/v3", "key": apikey("radarr")},
    "sonarr": {"url": "http://127.0.0.1:8989/api/v3", "key": apikey("sonarr")},
    "lidarr": {"url": "http://127.0.0.1:8686/api/v1", "key": apikey("lidarr")},
}
PROWLARR = {"url": "http://127.0.0.1:9696/api/v1", "key": apikey("prowlarr")}
SEERR_FILE = sorted(glob.glob(f"{BASE}/seerr/**/settings.json", recursive=True))[0]
SEERR = {"url": "http://127.0.0.1:5055/api/v1", "key": json.load(open(SEERR_FILE))["main"]["apiKey"]}

_lock = open(f"{BASE}/ops/.doctor.lock", "w")
try: fcntl.flock(_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
except OSError: sys.exit(0)   # previous run still busy

now = time.time()
log_lines, actions, emails = [], 0, []

def log(msg):
    log_lines.append(time.strftime("%F %T ") + msg)

def http(method, url, key=None, body=None, timeout=60, headers=None):
    h = {"Content-Type": "application/json", **(headers or {})}
    if key: h["X-Api-Key"] = key
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.urlopen(urllib.request.Request(url, data=data, headers=h, method=method), timeout=timeout)
    raw = r.read()
    return json.loads(raw) if raw.strip() else None

def arr(app, method, path, body=None, timeout=60):
    return http(method, ARR[app]["url"] + path, ARR[app]["key"], body, timeout)

def act(desc):
    """Count + log an action; returns False when dry-run or cap reached (caller must not act)."""
    global actions
    if actions >= MAX_ACTIONS:
        log("CAP reached, skipped: " + desc); return False
    actions += 1
    log(("DRY-RUN would: " if DRY else "ACTION: ") + desc)
    return not DRY

# ---------- state ----------
try: state = json.load(open(STATE_FILE))
except Exception: state = {}
state.setdefault("progress", {}); state.setdefault("requests", {}); state.setdefault("alerts", {})

def alert(key, subject, body):
    last = state["alerts"].get(key, 0)
    if now - last >= ALERT_REPEAT_HOURS * 3600:
        emails.append((subject, body)); state["alerts"][key] = now
        log("ALERT: " + subject)

def clear_alert(key):
    state["alerts"].pop(key, None)

# ---------- qBittorrent ----------
jar = cookiejar.CookieJar()
qb = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
def qb_get(path):
    for attempt in (1, 2):
        try:
            return json.loads(qb.open(QB + path, timeout=20).read() or b"null")
        except urllib.error.HTTPError as e:
            if e.code in (401, 403) and attempt == 1:
                qb.open(QB + "/auth/login", data=urllib.parse.urlencode({"username": QB_USER, "password": QB_PASS}).encode(), timeout=20)
                continue
            raise

def guard_held():
    try:
        return {h.lower() for h in json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".guard_stopped.json")))}
    except Exception:
        return set()


torrents = {}
try:
    torrents = {t["hash"].lower(): t for t in qb_get("/torrents/info")}
    info = qb_get("/transfer/info")
    st = info.get("connection_status")
    if st == "disconnected":
        alert("qb-disconnected", "Streamnico: qBittorrent has no connection",
              "qBittorrent reports 'disconnected'. The VPN (gluetun) is probably down; downloads are paused (by design, nothing leaks).\nCheck: docker logs gluetun --tail 50")
    else:
        clear_alert("qb-disconnected")
    if st == "firewalled":
        first = state.setdefault("firewalled_since", now)
        if now - first > 3600:
            alert("qb-firewalled", "Streamnico: torrents can't receive connections",
                  "qBittorrent has been 'firewalled' for over an hour: the VPN forwarded port probably isn't applied.\nRun: ~/streamnico/port-sync.sh")
    else:
        state.pop("firewalled_since", None); clear_alert("qb-firewalled")
except Exception as e:
    alert("qb-unreachable", "Streamnico: can't reach qBittorrent", f"API error: {e}\nCheck: docker ps | grep -E 'gluetun|qbittorrent'")

# ---------- 1. Arr queues ----------
def handle_queue(app):
    kind = {"radarr": "movie", "sonarr": "series", "lidarr": "album"}[app]
    try:
        recs = arr(app, "GET", f"/queue?pageSize=200&include{kind.capitalize()}=true")["records"]
    except Exception as e:
        alert(f"{app}-down", f"Streamnico: {app} not responding", str(e)); return
    clear_alert(f"{app}-down")
    seen_dl = set()
    for q in recs:
        title = q.get("title", "?")
        dl = (q.get("downloadId") or "").lower()
        msgs = " ".join(m for s in q.get("statusMessages", []) for m in s.get("messages", [])) + " " + (q.get("errorMessage") or "")
        state_ = q.get("trackedDownloadState")
        # a season pack shows once per episode: handle each download only once
        if dl in seen_dl: continue
        seen_dl.add(dl)

        # (a0) music: Lidarr couldn't import a finished download ("missing tracks", "match 78% vs 80%")
        if app == "lidarr" and state_ in ("importFailed", "importBlocked"):
            album = (q.get("album") or {}).get("title") or title
            cands = arr(app, "GET", f"/manualimport?downloadId={q['downloadId']}&filterExistingFiles=true", timeout=180) or []
            usable = [c for c in cands if not c.get("rejections") and c.get("album") and c.get("tracks")]
            if usable and len(usable) == len(cands):
                if act(f"lidarr: manual import {len(usable)} file(s) of '{album}'"):
                    arr(app, "POST", "/command", {"name": "ManualImport", "importMode": "auto", "replaceExistingFiles": False, "files": [
                        {"path": c["path"], "artistId": c["artist"]["id"], "albumId": c["album"]["id"],
                         "albumReleaseId": c.get("albumReleaseId"), "trackIds": [t["id"] for t in c["tracks"]],
                         "quality": c["quality"], "indexerFlags": c.get("indexerFlags", 0), "downloadId": q["downloadId"],
                         "disableReleaseSwitching": False} for c in usable]})
            elif act(f"lidarr: '{album}' can't be imported ({msgs.strip()[:90]}) -> blocklist + search another release"):
                arr(app, "DELETE", f"/queue/{q['id']}?removeFromClient=true&blocklist=true&skipRedownload=false")
            continue

        # (a) finished but stuck waiting for a manual import
        if app != "lidarr" and state_ in ("importBlocked", "importPending") and re.search(r"Manual Import required|matched to .* by ID|Unable to determine", msgs, re.I):
            if app == "radarr":
                movie = arr(app, "GET", f"/movie/{q['movieId']}")
                if movie.get("hasFile"):
                    if act(f"radarr: '{movie['title']}' already in library -> clear stale queue entry ({title})"):
                        arr(app, "DELETE", f"/queue/{q['id']}?removeFromClient=false&blocklist=false")
                    continue
            cands = arr(app, "GET", f"/manualimport?downloadId={q['downloadId']}&filterExistingFiles=true", timeout=180)
            usable = []
            for c in cands:
                if c.get("rejections"): continue
                if app == "radarr" and c.get("movie"):
                    usable.append({"path": c["path"], "movieId": c["movie"]["id"], "quality": c["quality"],
                                   "languages": c.get("languages") or [], "releaseGroup": c.get("releaseGroup"),
                                   "downloadId": q["downloadId"], "indexerFlags": c.get("indexerFlags", 0)})
                if app == "sonarr" and c.get("series") and c.get("episodes"):
                    usable.append({"path": c["path"], "seriesId": c["series"]["id"], "episodeIds": [e["id"] for e in c["episodes"]],
                                   "quality": c["quality"], "languages": c.get("languages") or [], "releaseGroup": c.get("releaseGroup"),
                                   "downloadId": q["downloadId"], "indexerFlags": c.get("indexerFlags", 0)})
            if usable and len(usable) == len([c for c in cands if not re.search(r"sample", c.get("path", ""), re.I)]):
                if act(f"{app}: manual import {len(usable)} file(s) from '{title}'"):
                    arr(app, "POST", "/command", {"name": "ManualImport", "files": usable, "importMode": "auto"})
            else:
                alert(f"import-{dl}", f"Streamnico: download needs a manual import - {title}",
                      f"{app} can't match all files of '{title}' automatically.\nReason: {msgs.strip()}\nOpen {app} > Activity > Queue > Manual Import.")
            continue

        # (b) failed downloads -> blocklist and grab an alternative
        if q.get("status") == "failed" or state_ == "failedPending":
            if act(f"{app}: failed download '{title}' -> blocklist + search alternative"):
                arr(app, "DELETE", f"/queue/{q['id']}?removeFromClient=true&blocklist=true&skipRedownload=false")
            continue

        # (c) stalled: no progress for STALL_HOURS
        t = torrents.get(dl)
        if t and t["progress"] < 1 and dl in guard_held():
            # stopped on purpose by playback_guard (watching / manual hold): held time is not a stall
            state["progress"][dl] = {"bytes": t["downloaded"], "since": now, "title": title, "app": app}
            continue
        if t and t["progress"] < 1:
            p = state["progress"].get(dl)
            if not p or t["downloaded"] > p["bytes"]:
                state["progress"][dl] = {"bytes": t["downloaded"], "since": now, "title": title, "app": app}
            elif now - p["since"] > STALL_HOURS * 3600:
                h = (now - p["since"]) / 3600
                if act(f"{app}: '{title}' no progress for {h:.0f}h ({t['num_seeds']} seeds) -> blocklist + search alternative"):
                    arr(app, "DELETE", f"/queue/{q['id']}?removeFromClient=true&blocklist=true&skipRedownload=false")
                    state["progress"].pop(dl, None)

for app in ("radarr", "sonarr", "lidarr"):
    try: handle_queue(app)
    except Exception as e: log(f"ERROR {app} queue: {e}")
# forget progress records of downloads that finished or disappeared
if torrents:
    for k in [k for k in state["progress"] if k not in torrents or torrents[k]["progress"] >= 1]:
        state["progress"].pop(k, None)

# ---------- 1b. wrong audio language ----------
# A release can be named like the original but carry only a dub (Grifters, a Brazilian series, came in
# Czech: the title had no language tag, so Sonarr assumed Portuguese). Radarr/Sonarr record each file's
# real audio languages (mediaInfo.audioLanguages). If a newly imported file has known audio languages and
# none is the title's original language: blocklist that release, delete the file, search again, email.
LANG_CODES = {"English": {"eng"}, "Portuguese": {"por"}, "Portuguese (Brazil)": {"por"}, "Spanish": {"spa"},
              "Spanish (Latino)": {"spa"}, "French": {"fre", "fra"}, "German": {"ger", "deu"}, "Italian": {"ita"},
              "Japanese": {"jpn"}, "Korean": {"kor"}, "Chinese": {"chi", "zho", "cmn", "yue"}, "Mandarin": {"chi", "zho", "cmn"},
              "Cantonese": {"chi", "zho", "yue"}, "Hindi": {"hin"}, "Tamil": {"tam"}, "Telugu": {"tel"}, "Swedish": {"swe"},
              "Danish": {"dan"}, "Norwegian": {"nor", "nob", "nno"}, "Finnish": {"fin"}, "Dutch": {"dut", "nld"},
              "Polish": {"pol"}, "Russian": {"rus"}, "Czech": {"cze", "ces"}, "Turkish": {"tur"}, "Thai": {"tha"},
              "Arabic": {"ara"}, "Hebrew": {"heb"}, "Greek": {"gre", "ell"}, "Hungarian": {"hun"}, "Romanian": {"rum", "ron"},
              "Ukrainian": {"ukr"}, "Indonesian": {"ind"}, "Vietnamese": {"vie"}, "Persian": {"per", "fas"}, "Icelandic": {"ice", "isl"}}
LANG_CHECK_DAYS = 7          # only files imported recently (the library was checked by hand on 2026-12-21)
state.setdefault("lang_checked", {})

def wrong_language(original, media):
    want = LANG_CODES.get((original or {}).get("name"))
    have = {c.strip().lower() for c in ((media or {}).get("audioLanguages") or "").split("/") if c.strip()}
    have -= {"und", "unk", "mul", "zxx", ""}
    return bool(want and have and not (want & have)), "/".join(sorted(have))

def grab_for(app, file_path_key, ident, history_q):
    """The 'grabbed' history record behind an imported file (to blocklist that exact release)."""
    hist = arr(app, "GET", history_q)
    imp = next((h for h in hist if h["eventType"] in ("downloadFolderImported", "episodeFileImported")
                and h.get("data", {}).get("importedPath", "").endswith(file_path_key)), None)
    dl = (imp or {}).get("downloadId")
    return next((h for h in hist if h["eventType"] == "grabbed" and dl and h.get("downloadId") == dl), None)

def check_languages():
    cutoff = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(now - LANG_CHECK_DAYS * 86400))
    for m in arr("radarr", "GET", "/movie"):
        f = m.get("movieFile")
        if not f or f.get("dateAdded", "") < cutoff or state["lang_checked"].get(f"r{f['id']}"):
            continue
        bad, have = wrong_language(m.get("originalLanguage"), f.get("mediaInfo"))
        state["lang_checked"][f"r{f['id']}"] = now
        if not bad:
            continue
        lang = m["originalLanguage"]["name"]
        if act(f"radarr: '{m['title']}' has {have} audio, not {lang} -> blocklist release, delete file, search again"):
            g = grab_for("radarr", os.path.basename(f["relativePath"]), m["id"], f"/history/movie?movieId={m['id']}")
            if g: arr("radarr", "POST", f"/history/failed/{g['id']}")
            arr("radarr", "DELETE", f"/moviefile/{f['id']}")
            arr("radarr", "POST", "/command", {"name": "MoviesSearch", "movieIds": [m["id"]]})
            emails.append((f"Wrong language replaced: {m['title']}",
                           f"'{m['title']}' arrived with {have} audio only; its original language is {lang}.\n"
                           f"The file was deleted, that release blocklisted, and a new search started."))
    for s in arr("sonarr", "GET", "/series"):
        files = [f for f in arr("sonarr", "GET", f"/episodefile?seriesId={s['id']}")
                 if f.get("dateAdded", "") >= cutoff and not state["lang_checked"].get(f"s{f['id']}")]
        bad_files = []
        for f in files:
            state["lang_checked"][f"s{f['id']}"] = now
            bad, have = wrong_language(s.get("originalLanguage"), f.get("mediaInfo"))
            if bad: bad_files.append((f, have))
        if not bad_files:
            continue
        lang = s["originalLanguage"]["name"]; have = bad_files[0][1]
        if act(f"sonarr: '{s['title']}' {len(bad_files)} episode file(s) with {have} audio, not {lang} -> blocklist, delete, search again"):
            grabs = {}
            for f, _ in bad_files:
                g = grab_for("sonarr", os.path.basename(f["relativePath"]), s["id"], f"/history/series?seriesId={s['id']}")
                if g: grabs[g["downloadId"]] = g["id"]
            for gid in grabs.values():
                arr("sonarr", "POST", f"/history/failed/{gid}")
            arr("sonarr", "DELETE", "/episodefile/bulk", {"episodeFileIds": [f["id"] for f, _ in bad_files]})
            for season in sorted({f["seasonNumber"] for f, _ in bad_files}):
                arr("sonarr", "POST", "/command", {"name": "SeasonSearch", "seriesId": s["id"], "seasonNumber": season})
            emails.append((f"Wrong language replaced: {s['title']}",
                           f"{len(bad_files)} episode(s) of '{s['title']}' arrived with {have} audio only; the original language is {lang}.\n"
                           f"They were deleted, the release blocklisted, and a new search started."))
    # forget checks older than the window
    for k in [k for k, t in state["lang_checked"].items() if now - t > (LANG_CHECK_DAYS + 1) * 86400]:
        state["lang_checked"].pop(k)

try: check_languages()
except Exception as e: log(f"ERROR language check: {e}")

# ---------- 2. Seerr requests ----------
STATUS = {1: "unknown", 2: "pending", 3: "processing", 4: "partially available", 5: "available"}
try:
    reqs = http("GET", SEERR["url"] + "/request?take=200&sort=added&filter=all", headers={"X-Api-Key": SEERR["key"]})["results"]
except Exception as e:
    reqs = []; alert("seerr-down", "Streamnico: Seerr not responding", str(e))

queued_ids = {"radarr": set(), "sonarr": set()}
for app in ("radarr", "sonarr"):
    try:
        for q in arr(app, "GET", "/queue?pageSize=500")["records"]:
            queued_ids[app].add(q.get("movieId") if app == "radarr" else q.get("seriesId"))
    except Exception: pass

for r in reqs:
    if r.get("status") != 2:        # 2 = approved; skip pending/declined
        continue
    m = r["media"]; app = "radarr" if r["type"] == "movie" else "sonarr"
    ext = m.get("externalServiceId")
    key = str(r["id"])
    rs = state["requests"].setdefault(key, {"first": now, "status": None, "searched": 0, "gaveup": False})
    name = rs.get("name")
    if not name:
        try:
            d = http("GET", f"{SEERR['url']}/{'movie' if app == 'radarr' else 'tv'}/{m['tmdbId']}", headers={"X-Api-Key": SEERR["key"]})
            name = rs["name"] = d.get("title") or d.get("name") or f"tmdb {m['tmdbId']}"
        except Exception:
            name = f"tmdb {m['tmdbId']}"
    status = m.get("status")
    if rs["status"] is not None and status != rs["status"] and status in (4, 5):
        emails.append((f"Ready to watch: {name}", f"'{name}' is now {STATUS[status]} in Jellyfin."))
        log(f"READY: {name} -> {STATUS[status]}")
    rs["status"] = status
    if status in (4, 5) or not ext:
        continue
    age_h = (now - rs["first"]) / 3600
    if ext in queued_ids[app]:
        continue                      # something is downloading for it
    if age_h > GIVE_UP_HOURS and not rs["gaveup"]:
        emails.append((f"Not found yet: {name}", f"'{name}' was requested {age_h/24:.0f} days ago and no usable release has been found.\nIt stays monitored; the doctor keeps searching every {RESEARCH_EVERY_HOURS}h."))
        rs["gaveup"] = True
    if age_h > SEARCH_AFTER_HOURS and now - rs["searched"] > RESEARCH_EVERY_HOURS * 3600:
        cmd = {"name": "MoviesSearch", "movieIds": [ext]} if app == "radarr" else {"name": "SeriesSearch", "seriesId": ext}
        if act(f"{app}: request '{name}' has nothing downloading after {age_h:.0f}h -> search again"):
            try: arr(app, "POST", "/command", cmd)
            except Exception as e: log(f"ERROR search {name}: {e}")
            rs["searched"] = now
# drop state of requests that no longer exist
live = {str(r["id"]) for r in reqs}
for k in [k for k in state["requests"] if k not in live]: state["requests"].pop(k)

# ---------- 3. health ----------
try:
    bad = [s for s in http("GET", PROWLARR["url"] + "/indexerstatus", PROWLARR["key"]) if s.get("disabledTill")]
    names = {i["id"]: i["name"] for i in http("GET", PROWLARR["url"] + "/indexer", PROWLARR["key"])}
    if bad:
        alert("indexers", "Streamnico: search sites failing",
              "Prowlarr has temporarily disabled: " + ", ".join(names.get(s["indexerId"], "?") for s in bad) +
              "\nUsually a site outage or a block on the VPN address. Test in Prowlarr > Indexers.")
    else:
        clear_alert("indexers")
except Exception as e:
    log(f"ERROR prowlarr: {e}")

for path, min_gb in DISK_MIN_GB.items():
    free = shutil.disk_usage(path).free / 1e9
    if free < min_gb:
        alert(f"disk-{path}", f"Streamnico: low disk space on {path}", f"{free:.0f} GB free (threshold {min_gb} GB).")
    else:
        clear_alert(f"disk-{path}")

# ---------- finish ----------
log(f"checked: {len(torrents)} torrents, {len(reqs)} requests, {actions} action(s)") if not QUIET else None
tmp = STATE_FILE + ".tmp"; json.dump(state, open(tmp, "w"), indent=1); os.replace(tmp, STATE_FILE)
if not DRY:
    tmp = STATE_FILE + ".tmp"; json.dump(state, open(tmp, "w"), indent=1); os.replace(tmp, STATE_FILE)
    if emails:
        sys.path.insert(0, BASE)
        import notify
        for subj, body in emails:
            try: notify.send(subj, body)
            except Exception as e: log(f"ERROR email '{subj}': {e}")
else:
    for subj, body in emails: log(f"DRY-RUN would email: {subj}")
if log_lines or not QUIET:
    print("\n".join(log_lines) if log_lines else time.strftime("%F %T ") + "all good")
