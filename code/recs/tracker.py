#!/usr/bin/env python3
"""Watch-triggered tracker: collections + next seasons, driven by watch/like.

Rules:
  1. Watched OR liked a movie  -> add the rest of its collection to Radarr
  2. Liked a show              -> monitor + download ALL its seasons
  3. Finished a season         -> monitor + download the NEXT season
Idempotent: re-running daily just skips what's already added/monitored.
"""
import json, urllib.request, re, collections, time, datetime

TMDB = "https://api.themoviedb.org/3"
TMDB_TOKEN = "eyJhbGciOiJIUzI1NiJ9.eyJhdWQiOiJiZmI5Njk5MTI0OWRkMWFjNmVkZTVjY2VhY2YwYmE1OSIsIm5iZiI6MTc5NzE3NDQyNS40MjksInN1YiI6IjZiMWViNDk5Y2NmOTMzNzk4NjUzOGExNSIsInNjb3BlcyI6WyJhcGlfcmVhZCJdLCJ2ZXJzaW9uIjoxfQ.aus1JFF6dhJLWsB1tlY6EUsMnZD_p4zXWuSxVGBEYBQ"
JF = "http://127.0.0.1:8096"
JF_KEY = "<redacted>"
BASE = "/home/franco_sirena/streamnico"
RADARR_KEY = re.search(r"<ApiKey>([^<]+)", open(BASE + "/radarr/config.xml").read()).group(1)
SONARR_KEY = re.search(r"<ApiKey>([^<]+)", open(BASE + "/sonarr/config.xml").read()).group(1)

def jf(path):
    req = urllib.request.Request(JF + path, headers={"Authorization": 'MediaBrowser Token="%s"' % JF_KEY})
    return json.load(urllib.request.urlopen(req, timeout=60))

def tmdb(path):
    req = urllib.request.Request(TMDB + path, headers={"Authorization": "Bearer " + TMDB_TOKEN})
    return json.load(urllib.request.urlopen(req, timeout=60))

def radarr(method, path, payload=None):
    h = {"X-Api-Key": RADARR_KEY}
    data = None
    if payload is not None:
        data = json.dumps(payload).encode(); h["Content-Type"] = "application/json"
    req = urllib.request.Request("http://127.0.0.1:7878/api/v3" + path, data=data, headers=h, method=method)
    return json.load(urllib.request.urlopen(req, timeout=60))

def sonarr(method, path, payload=None):
    h = {"X-Api-Key": SONARR_KEY}
    data = None
    if payload is not None:
        data = json.dumps(payload).encode(); h["Content-Type"] = "application/json"
    req = urllib.request.Request("http://127.0.0.1:8989/api/v3" + path, data=data, headers=h, method=method)
    return json.load(urllib.request.urlopen(req, timeout=60))

report = []
report.append("TRACKER - %s" % datetime.datetime.now().strftime("%Y-%m-%d %H:%M"))

# ---------- Movies: watched/liked -> collection ----------
movies = jf("/Items?IncludeItemTypes=Movie&Recursive=true&fields=UserData,ProviderIds").get("Items", [])
radarr_all = radarr("GET", "/movie")
radarr_tmdb = {str(m.get("tmdbId")): m["id"] for m in radarr_all if m.get("tmdbId")}

def add_movie(tmdb_id):
    if str(tmdb_id) in radarr_tmdb:
        return None
    try:
        lu = radarr("GET", "/movie/lookup/tmdb?tmdbId=%s" % tmdb_id)
        if not lu:
            return None
        o = dict(lu[0])
        o["rootFolderPath"] = "/data/movies"
        o["qualityProfileId"] = 8
        o["monitored"] = True
        o["addOptions"] = {"searchForMovie": True}
        radarr("POST", "/movie", o)
        radarr_tmdb[str(tmdb_id)] = o.get("id")
        return o.get("title")
    except Exception as e:
        return None

added_movies = []
for m in movies:
    ud = m.get("UserData", {})
    if not (ud.get("Played") or ud.get("Likes") or ud.get("IsFavorite")):  # watched, thumbs up or heart
        continue
    tid = (m.get("ProviderIds") or {}).get("Tmdb")
    if not tid:
        continue
    try:
        d = tmdb("/movie/%s" % tid)
        col = d.get("belongs_to_collection") or {}
        cid = col.get("id")
        if not cid:
            continue
        for p in tmdb("/collection/%d" % cid).get("parts", []):
            t = add_movie(p["id"])
            if t:
                added_movies.append(t + " (from collection of " + m["Name"] + ")")
    except Exception:
        pass
    time.sleep(0.15)

report.append("\n[MOVIES] added from collections: %d" % len(added_movies))
for t in added_movies:
    report.append("   - " + t)

# ---------- Series: liked -> all seasons; finished season -> next ----------
series = jf("/Items?IncludeItemTypes=Series&Recursive=true&fields=UserData,ProviderIds").get("Items", [])
sonarr_all = sonarr("GET", "/series")
sonarr_by_tvdb = {str(s.get("tvdbId")): s for s in sonarr_all if s.get("tvdbId")}

liked_shows = []
next_seasons = []

for s in series:
    tvdb = (s.get("ProviderIds") or {}).get("Tvdb")
    if not tvdb:
        continue
    ss = sonarr_by_tvdb.get(str(tvdb))
    if not ss:
        continue
    ud = s.get("UserData", {})

    # liked -> all seasons
    if ud.get("Likes") or ud.get("IsFavorite"):   # thumbs up or heart
        try:
            sonarr("PUT", "/series/editor", {"seriesIds": [ss["id"]], "monitored": True})
            sonarr("POST", "/command", {"name": "SeriesSearch", "seriesId": ss["id"]})
            liked_shows.append(s["Name"])
        except Exception:
            pass
        continue

    # finished season -> next season
    try:
        eps = jf("/Items?ParentId=%s&IncludeItemTypes=Episode&Recursive=true&fields=UserData,ParentIndexNumber" % s["Id"]).get("Items", [])
    except Exception:
        continue
    seasons = collections.defaultdict(list)
    for e in eps:
        sn = e.get("ParentIndexNumber")
        if sn is not None:
            seasons[sn].append(e.get("UserData", {}).get("Played", False))
    monitored_seasons = {x.get("seasonNumber") for x in (ss.get("seasons") or []) if x.get("monitored")}
    for sn, played in seasons.items():
        if played and all(played) and sn > 0:
            nxt = sn + 1
            if nxt in monitored_seasons:
                continue
            try:
                sonarr("PUT", "/season/monitor", {"seriesId": ss["id"], "seasonNumber": nxt, "monitored": True})
                sonarr("POST", "/command", {"name": "SeasonSearch", "seriesId": ss["id"], "seasonNumber": nxt})
                next_seasons.append("%s S%02d" % (s["Name"], nxt))
            except Exception:
                pass

report.append("\n[SHOWS] liked -> all seasons: %d" % len(liked_shows))
for t in liked_shows:
    report.append("   - " + t)
report.append("\n[SHOWS] finished season -> next season: %d" % len(next_seasons))
for t in next_seasons:
    report.append("   - " + t)

report_text = "\n".join(report)
open(BASE + "/recs/tracker-report.txt", "w").write(report_text)
print(report_text)
