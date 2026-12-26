#!/usr/bin/env python3
"""Daily cleanup report: stalled torrents + missing items (fast, no Cloudflare solving)."""
import json, urllib.request, re, subprocess, datetime, os, pathlib

RADARR_KEY = re.search(r"<ApiKey>([^<]+)", open("/home/franco_sirena/streamnico/radarr/config.xml").read()).group(1)
SONARR_KEY = re.search(r"<ApiKey>([^<]+)", open("/home/franco_sirena/streamnico/sonarr/config.xml").read()).group(1)
JF_KEY = "<REDACTED_JELLYFIN_KEY>"

def jf(path):
    req = urllib.request.Request("http://127.0.0.1:8096" + path, headers={"Authorization": 'MediaBrowser Token="%s"' % JF_KEY})
    return json.load(urllib.request.urlopen(req, timeout=30))

def get(url, key):
    req = urllib.request.Request(url, headers={"X-Api-Key": key})
    return json.load(urllib.request.urlopen(req, timeout=30))

def post(url, key, payload, method="POST"):
    data = json.dumps(payload).encode()
    req = urllib.request.Request(url, data=data, headers={"X-Api-Key": key, "Content-Type": "application/json"}, method=method)
    return json.load(urllib.request.urlopen(req, timeout=60))

def qb_torrents():
    out = subprocess.run(["docker","exec","qbittorrent","sh","-c",
        "curl -s -c /tmp/qb.cookies -o /dev/null -H 'Origin: http://localhost:8080' -d 'username=admin&password=<REDACTED_QB_PASSWORD>' http://localhost:8080/api/v2/auth/login; curl -s -b /tmp/qb.cookies http://localhost:8080/api/v2/torrents/info"],
        capture_output=True, text=True, timeout=60)
    return json.loads(out.stdout)

def qb_delete(hashes, delete_files=True):
    if not hashes:
        return
    h = "|".join(hashes)
    subprocess.run(["docker","exec","qbittorrent","sh","-c",
        "curl -s -c /tmp/qb.cookies -o /dev/null -H 'Origin: http://localhost:8080' -d 'username=admin&password=<REDACTED_QB_PASSWORD>' http://localhost:8080/api/v2/auth/login; curl -s -b /tmp/qb.cookies -d 'hashes=%s&deleteFiles=%s' http://localhost:8080/api/v2/torrents/delete" % (h, "true" if delete_files else "false")],
        capture_output=True, text=True, timeout=60)

L = []
L.append("CLEANUP REPORT - %s" % datetime.datetime.now().strftime("%Y-%m-%d %H:%M"))
L.append("=" * 55)

torrents = qb_torrents()
dead = [t for t in torrents if t["state"] == "stalledDL" and t.get("num_seeds", 0) == 0]
qb_delete([t["hash"] for t in dead])
orphans = [t for t in torrents if t["state"] == "missingFiles"]
qb_delete([t["hash"] for t in orphans], delete_files=False)
L.append("\n[1] STALLED (0 seeds) - auto-removed %d:" % len(dead))
L.append("   none" if not dead else "")
for t in dead:
    L.append("   - %s (%.1f GB)" % (t["name"][:58], t["size"]/1e9))
L.append("\n[1b] MISSING-FILES torrents - removed from qBittorrent (files kept) %d:" % len(orphans))
for t in orphans:
    L.append("   - %s" % t["name"][:58])

movies = get("http://127.0.0.1:7878/api/v3/movie", RADARR_KEY)
missing = [m for m in movies if m.get("monitored") and not m.get("hasFile")]
L.append("\n[2] MISSING MOVIES (%d) - do a manual search in Radarr to re-grab:" % len(missing))
L.append("   none" if not missing else "")
for m in missing[:25]:
    L.append("   - %s (%s)" % (m["title"], m.get("year")))

series = get("http://127.0.0.1:8989/api/v3/series", SONARR_KEY)
L.append("\n[3] SERIES WITH MISSING EPISODES:")
found = False
for s in series:
    st = s.get("statistics", {})
    miss = (st.get("totalEpisodeCount") or 0) - (st.get("episodeFileCount") or 0)
    if miss > 0:
        L.append("   - %s: %d episodes missing" % (s["title"], miss))
        found = True
if not found:
    L.append("   none")

# 4. duplicate movies in library
import collections as _c
items = jf("/Items?IncludeItemTypes=Movie&Recursive=true").get("Items", [])
cnt = _c.Counter((m["Name"], m.get("ProductionYear")) for m in items)
dupes = [(t, y, n) for (t, y), n in cnt.items() if n > 1]
L.append("\n[4] DUPLICATE MOVIES (remove extras via the Suggestions page 🗑):")
if dupes:
    for t, y, n in sorted(dupes):
        L.append("   - %s (%s) x%d" % (t, y, n))
else:
    L.append("   none")

def auto_dedup():
    removed = []
    movies = get("http://127.0.0.1:7878/api/v3/movie", RADARR_KEY)
    for m in movies:
        mf = m.get("movieFile")
        if not mf:
            continue
        rel = mf.get("relativePath")
        folder = (m.get("path") or "").replace("/data/", "/mnt/media/", 1)
        if not folder or not rel:
            continue
        tracked = os.path.join(folder, rel)
        if not os.path.exists(tracked):
            continue
        ino = os.stat(tracked).st_ino
        for f in list(pathlib.Path(folder).rglob("*.mkv")) + list(pathlib.Path(folder).rglob("*.mp4")):
            p = str(f)
            if p != tracked and os.path.exists(p) and os.stat(p).st_ino == ino:
                os.remove(p)
                removed.append(p)
    return removed

def enforce_and_search():
    movies = get("http://127.0.0.1:7878/api/v3/movie", RADARR_KEY)
    switched = [m["id"] for m in movies if m.get("qualityProfileId") != 8]
    for mid in switched:
        post("http://127.0.0.1:7878/api/v3/movie/editor", RADARR_KEY, {"movieIds": [mid], "qualityProfileId": 8}, method="PUT")
    today = str(datetime.date.today())
    ids = [m["id"] for m in movies if not m.get("hasFile") and (m.get("inCinemas") or "")[:10] and (m.get("inCinemas") or "")[:10] <= today]
    if ids:
        post("http://127.0.0.1:7878/api/v3/command", RADARR_KEY, {"name": "MoviesSearch", "movieIds": ids})
    return switched, ids

def auto_delete_watched(days=3):
    from datetime import datetime, timedelta, timezone
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    deleted = []
    jf_movies = jf("/Items?IncludeItemTypes=Movie&Recursive=true&fields=UserData,ProviderIds").get("Items", [])
    movies = get("http://127.0.0.1:7878/api/v3/movie", RADARR_KEY)
    by_tmdb = {str(m["tmdbId"]): m for m in movies if m.get("tmdbId")}
    for jm in jf_movies:
        ud = jm.get("UserData", {})
        if not ud.get("Played"):
            continue
        last = ud.get("LastPlayedDate")
        if not last:
            continue
        try:
            dt = datetime.fromisoformat(last.replace("Z", "+00:00"))
        except Exception:
            continue
        if dt > cutoff:
            continue
        tid = (jm.get("ProviderIds") or {}).get("Tmdb")
        rm = by_tmdb.get(str(tid)) if tid else None
        if not rm or not rm.get("hasFile"):
            continue
        fid = (rm.get("movieFile") or {}).get("id")
        if not fid:
            continue
        try:
            req = urllib.request.Request("http://127.0.0.1:7878/api/v3/moviefile/%d" % fid, headers={"X-Api-Key": RADARR_KEY}, method="DELETE")
            urllib.request.urlopen(req, timeout=60)
            post("http://127.0.0.1:7878/api/v3/movie/editor", RADARR_KEY, {"movieIds": [rm["id"]], "monitored": False}, method="PUT")
            deleted.append(jm["Name"])
        except Exception as e:
            print("   ! failed to delete", jm["Name"], e)
    return deleted

def auto_delete_watched_seasons(days=3):
    from datetime import datetime, timedelta, timezone
    from collections import defaultdict
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    deleted = []
    jf_eps = jf("/Items?IncludeItemTypes=Episode&Recursive=true&fields=UserData,SeriesName,ParentIndexNumber,IndexNumber").get("Items", [])
    series = get("http://127.0.0.1:8989/api/v3/series", SONARR_KEY)
    series_by_title = {s["title"].lower(): s for s in series}
    sonarr_eps = {}
    for s in series:
        try:
            sonarr_eps[s["id"]] = get("http://127.0.0.1:8989/api/v3/episode?seriesId=%d" % s["id"], SONARR_KEY)
        except Exception:
            sonarr_eps[s["id"]] = []
    jf_group = defaultdict(lambda: defaultdict(list))
    for e in jf_eps:
        season = e.get("ParentIndexNumber")
        if season in (None, 0):
            continue
        jf_group[(e.get("SeriesName") or "").lower()][season].append(e)
    for sname_l, seasons_map in jf_group.items():
        for season, eps in seasons_map.items():
            s = series_by_title.get(sname_l)
            if not s:
                continue
            seps = [se for se in sonarr_eps.get(s["id"], []) if se.get("seasonNumber") == season and se.get("hasFile")]
            if not seps:
                continue
            jf_by_num = {e.get("IndexNumber"): e for e in eps if e.get("IndexNumber") is not None}
            all_played = True
            latest = None
            for se in seps:
                je = jf_by_num.get(se.get("episodeNumber"))
                if not je or not je.get("UserData", {}).get("Played"):
                    all_played = False
                    break
                lp = je.get("UserData", {}).get("LastPlayedDate")
                if lp:
                    try:
                        d = datetime.fromisoformat(lp.replace("Z", "+00:00"))
                        latest = d if latest is None or d > latest else latest
                    except Exception:
                        pass
            if not all_played or latest is None:
                continue
            if latest > cutoff:
                continue
            eids = []
            for se in seps:
                fid = se.get("episodeFileId") or (se.get("episodeFile") or {}).get("id")
                if fid:
                    try:
                        req = urllib.request.Request("http://127.0.0.1:8989/api/v3/episodefile/%d" % fid, headers={"X-Api-Key": SONARR_KEY}, method="DELETE")
                        urllib.request.urlopen(req, timeout=60)
                    except Exception as e:
                        print("   ! episode file delete failed", s["title"], "S%d" % season, e)
                eids.append(se["id"])
            if eids:
                try:
                    post("http://127.0.0.1:8989/api/v3/episode/monitor", SONARR_KEY, {"episodeIds": eids, "monitored": False}, method="PUT")
                except Exception as e:
                    print("   ! unmonitor failed", s["title"], "S%d" % season, e)
            deleted.append("%s S%02d (%d eps)" % (s["title"], season, len(seps)))
    return deleted

def auto_remove_unstarted_picks(days=30):
    """Shows the Watch app picked by itself (watch-app-data/state.json "auto_shows") that you haven't
    started 30 days after the pick: delete from Sonarr with their files. Started shows are left alone
    (their watched seasons go via auto_delete_watched_seasons). The Watch app never re-picks a show."""
    import time as _t
    try:
        picks = json.load(open("/home/franco_sirena/streamnico/watch-app-data/state.json")).get("auto_shows", [])
    except Exception:
        return []
    old = [a for a in picks if _t.time() - a.get("ts", 0) > days * 86400]
    if not old:
        return []
    series = {s.get("tmdbId"): s for s in get("http://127.0.0.1:8989/api/v3/series", SONARR_KEY)}
    uid = jf("/Users")[0]["Id"]
    started = set()
    for it in jf("/Users/%s/Items?IncludeItemTypes=Series&Recursive=true&Fields=ProviderIds,RecursiveItemCount" % uid).get("Items", []):
        ud, tm = it.get("UserData") or {}, (it.get("ProviderIds") or {}).get("Tmdb")
        total = it.get("RecursiveItemCount") or 0
        if tm and total and (ud.get("UnplayedItemCount") or 0) < total:
            started.add(int(tm))
    for ep in jf("/Users/%s/Items?IncludeItemTypes=Episode&Recursive=true&Filters=IsResumable&Fields=SeriesId" % uid).get("Items", []):
        try:
            sid = ep.get("SeriesId")
            tm = (jf("/Users/%s/Items/%s" % (uid, sid)).get("ProviderIds") or {}).get("Tmdb") if sid else None
            if tm:
                started.add(int(tm))
        except Exception:
            pass
    removed = []
    for a in old:
        s = series.get(a["tmdb"])
        if not s or a["tmdb"] in started:
            continue
        try:
            req = urllib.request.Request("http://127.0.0.1:8989/api/v3/series/%d?deleteFiles=true&addImportListExclusion=false" % s["id"],
                                         headers={"X-Api-Key": SONARR_KEY}, method="DELETE")
            urllib.request.urlopen(req, timeout=120)
            removed.append("%s (picked %s, %.0f GB)" % (s["title"], a.get("day", "?"), (s.get("statistics") or {}).get("sizeOnDisk", 0) / 1e9))
        except Exception as e:
            print("   ! failed to remove unstarted pick", s["title"], e)
    return removed

report = "\n".join(L)
removed = auto_dedup()
if removed:
    report += "\n\n[AUTO-DEDUP] removed %d hardlink duplicate(s):" % len(removed)
    for p in removed:
        report += "\n   - %s" % p

switched, searched = enforce_and_search()
if switched:
    report += "\n\n[AUTO-FIX] switched to profile 8 (4K preferred): %s" % ", ".join(str(x) for x in switched)
if searched:
    report += "\n[AUTO-SEARCH] triggered search for %d released-missing movies" % len(searched)

watched = auto_delete_watched(3)
if watched:
    report += "\n\n[AUTO-DELETE-WATCHED] removed %d watched movie file(s) (kept listed, unmonitored):" % len(watched)
    for t in watched:
        report += "\n   - %s" % t

# 2026-12-26: off on request: never delete downloaded series (watched or not)
watched_seasons = []  # auto_delete_watched_seasons(3)
if watched_seasons:
    report += "\n\n[AUTO-DELETE-WATCHED-SEASONS] removed %d fully-watched season(s):" % len(watched_seasons)
    for t in watched_seasons:
        report += "\n   - %s" % t

unstarted = []  # auto_remove_unstarted_picks(30): off on request, never delete downloaded series
if unstarted:
    report += "\n\n[AUTO-REMOVE-UNSTARTED-PICKS] removed %d show(s) the Watch app picked that weren't started in 30 days:" % len(unstarted)
    for t in unstarted:
        report += "\n   - %s" % t

open("/home/franco_sirena/streamnico/recs/cleanup-report.txt", "w").write(report)
print(report)
