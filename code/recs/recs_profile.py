#!/usr/bin/env python3
"""Build a rich taste profile from seed movies: genres + keywords + directors + actors.

Runs on the host (cron) and writes profile.json, which recs_web.py / recs.py consume.
"""
import json, urllib.request, os, time, collections

TMDB = "https://api.themoviedb.org/3"
TMDB_TOKEN = os.environ.get("TMDB_TOKEN") or open(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".tmdb_token")).read().strip()
JF = "http://127.0.0.1:8096"
JF_KEY = os.environ.get("JF_KEY", "<REDACTED_JELLYFIN_TOKEN>")
BASE = "/home/franco_sirena/streamnico/recs"
RATINGS = BASE + "/ratings.json"
OUT = BASE + "/profile.json"
MAX_SEEDS = 60

def jf(path):
    req = urllib.request.Request(JF + path, headers={"Authorization": 'MediaBrowser Token="%s"' % JF_KEY})
    return json.load(urllib.request.urlopen(req, timeout=60))

def tmdb(path):
    req = urllib.request.Request(TMDB + path, headers={"Authorization": "Bearer " + TMDB_TOKEN})
    return json.load(urllib.request.urlopen(req, timeout=60))

# ---- seeds: library movies + explicit 👍 ratings -------------------------
seeds = {}
for m in jf("/Items?IncludeItemTypes=Movie&Recursive=true&fields=ProviderIds,Genres,UserData").get("Items", []):
    t = (m.get("ProviderIds") or {}).get("Tmdb")
    if t:
        w = 1 + (m.get("UserData", {}).get("PlayCount") or 0)
        seeds[t] = {"title": m["Name"], "genres": m.get("Genres") or [], "weight": w}

try:
    ratings = json.load(open(RATINGS))
    for t, v in ratings.items():
        if v == 1:
            seeds.setdefault(t, {"title": "tmdb:" + t, "genres": [], "weight": 3})
except Exception:
    ratings = {}

seed_list = sorted(seeds.items(), key=lambda x: -x[1]["weight"])[:MAX_SEEDS]

genres = collections.Counter()
keywords = collections.Counter()
directors = collections.Counter()
actors = collections.Counter()
liked = []

for t, info in seed_list:
    w = info["weight"]
    liked.append(info["title"])
    for g in info["genres"]:
        genres[g] += w
    try:
        kw = tmdb("/movie/%s/keywords" % t).get("keywords") or []
        for k in kw[:15]:
            keywords[k["name"]] += w
    except Exception:
        pass
    time.sleep(0.22)
    try:
        cr = tmdb("/movie/%s/credits" % t)
        for c in cr.get("crew", []):
            if c.get("job") == "Director":
                directors[c["name"]] += w
        for c in (cr.get("cast") or [])[:8]:
            actors[c["name"]] += w
    except Exception:
        pass
    time.sleep(0.22)

profile = {
    "updated": time.strftime("%Y-%m-%d %H:%M"),
    "genres": dict(genres.most_common(25)),
    "keywords": dict(keywords.most_common(80)),
    "directors": dict(directors.most_common(25)),
    "actors": dict(actors.most_common(40)),
    "liked_titles": liked[:40],
    "seed_tmdb_ids": [t for t, _ in seed_list[:20]],
}
json.dump(profile, open(OUT, "w"), indent=2)
print("profile built from %d seeds -> %s" % (len(seed_list), OUT))
print("top keywords:", [k for k, _ in keywords.most_common(18)])
print("top directors:", [d for d, _ in directors.most_common(10)])
print("top actors:", [a for a, _ in actors.most_common(10)])
