import os
#!/usr/bin/env python3
"""Streamnico recommendations: taste profile + TMDB discover + auto-add to Radarr."""
import json, urllib.request, collections, sys

JF = "http://127.0.0.1:8096"
JF_KEY = "<REDACTED_JELLYFIN_KEY>"
TMDB_KEY = os.environ.get("TMDB_TOKEN") or open(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".tmdb_token")).read().strip()
TMDB = "https://api.themoviedb.org/3"
RADARR = "http://127.0.0.1:7878/api/v3"
RATINGS_FILE = "/home/franco_sirena/streamnico/recs/ratings.json"

def load_ratings():
    try:
        return json.load(open(RATINGS_FILE))
    except Exception:
        return {}
AUTO_ADD = "--auto-add" in sys.argv
AUTO_LIMIT = 3

GENRE_MAP = {
    "Action": 28, "Adventure": 12, "Science Fiction": 878, "Drama": 18,
    "Comedy": 35, "Thriller": 53, "Fantasy": 14, "Crime": 80,
    "Animation": 16, "Mystery": 9648, "Horror": 27, "Romance": 10749,
    "War": 10752, "History": 36, "Family": 10751, "Music": 10402, "Documentary": 99,
}

def jf(path):
    req = urllib.request.Request(JF + path, headers={"Authorization": 'MediaBrowser Token="%s"' % JF_KEY})
    return json.load(urllib.request.urlopen(req, timeout=60))

def tmdb(path):
    req = urllib.request.Request(TMDB + path, headers={"Authorization": "Bearer " + TMDB_KEY})
    return json.load(urllib.request.urlopen(req, timeout=60))

def radarr(method, path, payload=None):
    import re
    key = re.search(r"<ApiKey>([^<]+)", open("/home/franco_sirena/streamnico/radarr/config.xml").read()).group(1)
    headers = {"X-Api-Key": key}
    if payload is not None:
        data = json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"
        req = urllib.request.Request(RADARR + path, data=data, headers=headers, method="POST")
    else:
        req = urllib.request.Request(RADARR + path, headers=headers)
    return json.load(urllib.request.urlopen(req, timeout=90))

# 1. library
items = jf("/Items?IncludeItemTypes=Movie&Recursive=true&fields=Genres,CommunityRating,ProviderIds").get("Items", [])
have_tmdb = set()
for m in items:
    t = (m.get("ProviderIds") or {}).get("Tmdb")
    if t:
        have_tmdb.add(int(t))

# 2. taste profile
genre_w = collections.Counter()
for m in items:
    w = 1 + (m.get("UserData", {}).get("PlayCount") or 0)
    for g in m.get("Genres", []):
        genre_w[g] += w
try:
    _taste = json.load(open("/home/franco_sirena/streamnico/recs/taste.json"))
    _alias = {"Sci-Fi & Fantasy": "Science Fiction", "Action & Adventure": "Action", "War & Politics": "War"}
    for _g, _w in _taste.items():
        genre_w[_alias.get(_g, _g)] += _w
except Exception:
    pass
top_genres = [g for g, _ in genre_w.most_common(8)]
genre_ids = [GENRE_MAP[g] for g in top_genres if g in GENRE_MAP]
print("TOP GENRES:", ", ".join(top_genres))

# 3. discover well-rated movies in your genres
ratings = load_ratings()
candidates = {}
for gid in genre_ids[:5]:
    for page in (1, 2):
        d = tmdb("/discover/movie?with_genres=%d&sort_by=vote_average.desc&vote_count.gte=200&page=%d" % (gid, page))
        for r in d.get("results", []):
            rid = r["id"]
            if rid in have_tmdb or ratings.get(str(rid)) == -1:
                continue
            candidates[rid] = r

# 4. score: genre overlap + rating
scored = []
for rid, r in candidates.items():
    gids = set(r.get("genre_ids", []))
    overlap = len(gids & set(genre_ids))
    score = overlap * 2 + (r.get("vote_average") or 0) * 0.1
    if ratings.get(str(rid)) == 1:
        score += 5
    scored.append((round(score, 1), r["title"], (r.get("release_date") or "")[:4], r.get("vote_average"), rid))

scored.sort(reverse=True)
print("\nSUGGESTIONS (not already in your library):")
for s in scored[:20]:
    print("  %s  %s (%s)  rating %.1f  [tmdb %s]" % (s[0], s[1], s[2], s[3], s[4]))

# 5. auto-add top N to Radarr
if AUTO_ADD:
    added = 0
    for s in scored:
        if added >= AUTO_LIMIT:
            break
        title, tmdb_id = s[1], s[4]
        try:
            movie = radarr("GET", "/movie/lookup/tmdb?tmdbId=%d" % tmdb_id)
            payload = dict(movie)
            payload["qualityProfileId"] = 8  # 4K preferred
            payload["rootFolderPath"] = "/data/movies"
            payload["monitored"] = True
            payload["addOptions"] = {"searchForMovie": True}
            res = radarr("POST", "/movie", payload)
            print("  ADDED to Radarr:", title, "(id %s)" % res.get("id"))
            added += 1
        except Exception as e:
            print("  skip", title, "-", str(e)[:80])
