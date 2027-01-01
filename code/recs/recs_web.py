#!/usr/bin/env python3
"""Streamnico: recommendations + library rating + removal."""
import json, urllib.request, collections, os, re, zlib, struct, time, html
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

JF = os.environ.get("JELLYFIN_URL", "http://jellyfin:8096")
JF_KEY = os.environ.get("JELLYFIN_KEY", "<REDACTED_JELLYFIN_TOKEN>")
TMDB_TOKEN = os.environ.get("TMDB_TOKEN") or open(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".tmdb_token")).read().strip()
TMDB = "https://api.themoviedb.org/3"
RATINGS_FILE = os.environ.get("RATINGS_FILE", "/recs/ratings.json")
CACHE_FILE = "/recs/recs_cache.json"
CACHE_TTL = 1800  # 30 min
WEB = os.environ.get("PUBLIC_JELLYFIN", "http://192.168.68.81:8096")
CFG = "/home/franco_sirena/streamnico"

def _sign(p1, p2, p3):
    return (p1[0]-p3[0])*(p2[1]-p3[1]) - (p2[0]-p3[0])*(p1[1]-p3[1])

def _in_tri(x, y, a, b, c):
    pt = (x, y)
    d1 = _sign(pt, a, b); d2 = _sign(pt, b, c); d3 = _sign(pt, c, a)
    neg = d1 < 0 or d2 < 0 or d3 < 0
    pos = d1 > 0 or d2 > 0 or d3 > 0
    return not (neg and pos)

def make_icon():
    W = H = 180
    a, b, c = (52, 42), (52, 138), (140, 90)
    rows = []
    for y in range(H):
        row = bytearray()
        for x in range(W):
            if _in_tri(x, y, a, b, c):
                row += bytes((88, 166, 255, 255))
            else:
                row += bytes((13, 17, 23, 255))
        rows.append(b"\x00" + bytes(row))
    raw = b"".join(rows)
    def chunk(typ, data):
        return struct.pack(">I", len(data)) + typ + data + struct.pack(">I", zlib.crc32(typ + data) & 0xffffffff)
    ihdr = struct.pack(">IIBBBBB", W, H, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")

ICON = make_icon()
MANIFEST = {
    "name": "Streamnico",
    "short_name": "Streamnico",
    "start_url": "/",
    "display": "standalone",
    "background_color": "#0d1117",
    "theme_color": "#0d1117",
    "icons": [{"src": "/icon.png", "sizes": "180x180", "type": "image/png"}],
}

GENRE_MAP = {
    "Action": 28, "Adventure": 12, "Science Fiction": 878, "Drama": 18,
    "Comedy": 35, "Thriller": 53, "Fantasy": 14, "Crime": 80,
    "Animation": 16, "Mystery": 9648, "Horror": 27, "Romance": 10749,
    "War": 10752, "History": 36, "Family": 10751, "Music": 10402, "Documentary": 99,
}
REV_GENRE = {v: k for k, v in GENRE_MAP.items()}

DEEPSEEK_KEY = os.environ.get("DEEPSEEK_API_KEY", "")
DEEPSEEK_URL = "https://api.deepseek.com/chat/completions"

def deepseek_rank(profile, scored):
    if not DEEPSEEK_KEY:
        return {}
    taste = {
        "top_genres": list(profile.get("genres", {}))[:10],
        "top_keywords": list(profile.get("keywords", {}))[:15],
        "top_directors": list(profile.get("directors", {}))[:10],
        "top_actors": list(profile.get("actors", {}))[:10],
        "liked_titles": profile.get("liked_titles", [])[:15],
    }
    cands = [{"title": s[1], "year": s[2], "rating": s[3], "genres": s[8], "synopsis": s[7][:160]} for s in scored]
    prompt = ("You are a movie recommender for a private media server. "
              "Given this user taste profile and these candidate movies, rank them best-to-worst fit "
              "and give a SHORT one-sentence reason for each. "
              "Taste profile: %s\nCandidates: %s\n"
              "Return ONLY JSON: {\"recommendations\":[{\"title\":\"...\",\"reason\":\"...\"}]}"
              % (json.dumps(taste), json.dumps(cands)))
    try:
        req = urllib.request.Request(DEEPSEEK_URL, data=json.dumps({
            "model": "deepseek-chat",
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.7,
            "response_format": {"type": "json_object"},
        }).encode(), headers={"Authorization": "Bearer " + DEEPSEEK_KEY, "Content-Type": "application/json"})
        resp = json.load(urllib.request.urlopen(req, timeout=90))
        items = json.loads(resp["choices"][0]["message"]["content"]).get("recommendations", [])
        return {i["title"]: i.get("reason", "") for i in items}
    except Exception as e:
        print("deepseek err:", e)
        return {}

def jf(path):
    req = urllib.request.Request(JF + path, headers={"Authorization": 'MediaBrowser Token="%s"' % JF_KEY})
    return json.load(urllib.request.urlopen(req, timeout=60))

def tmdb(path):
    req = urllib.request.Request(TMDB + path, headers={"Authorization": "Bearer " + TMDB_TOKEN})
    return json.load(urllib.request.urlopen(req, timeout=60))

def arrkey(service):
    paths = {"radarr": "/radarr/config.xml", "sonarr": "/sonarr/config.xml", "lidarr": "/lidarr/config.xml"}
    return re.search(r"<ApiKey>([^<]+)", open(paths[service]).read()).group(1)

def radarr(method, path, payload=None):
    key = arrkey("radarr")
    headers = {"X-Api-Key": key}
    if payload is not None:
        headers["Content-Type"] = "application/json"
        req = urllib.request.Request("http://radarr:7878/api/v3" + path, data=json.dumps(payload).encode(), headers=headers, method=method)
    else:
        req = urllib.request.Request("http://radarr:7878/api/v3" + path, headers=headers, method=method)
    return json.load(urllib.request.urlopen(req, timeout=60))

def sonarr(method, path, payload=None):
    key = arrkey("sonarr")
    headers = {"X-Api-Key": key}
    if payload is not None:
        headers["Content-Type"] = "application/json"
        req = urllib.request.Request("http://sonarr:8989/api/v3" + path, data=json.dumps(payload).encode(), headers=headers, method=method)
    else:
        req = urllib.request.Request("http://sonarr:8989/api/v3" + path, headers=headers, method=method)
    return json.load(urllib.request.urlopen(req, timeout=60))

def lidarr(method, path, payload=None):
    key = arrkey("lidarr")
    headers = {"X-Api-Key": key}
    if payload is not None:
        headers["Content-Type"] = "application/json"
        req = urllib.request.Request("http://lidarr:8686/api/v1" + path, data=json.dumps(payload).encode(), headers=headers, method=method)
    else:
        req = urllib.request.Request("http://lidarr:8686/api/v1" + path, headers=headers, method=method)
    return json.load(urllib.request.urlopen(req, timeout=60))

def dz(path):
    req = urllib.request.Request("https://api.deezer.com" + path)
    return json.load(urllib.request.urlopen(req, timeout=30))

def load_ratings():
    try:
        return json.load(open(RATINGS_FILE))
    except Exception:
        return {}

def save_ratings(r):
    json.dump(r, open(RATINGS_FILE, "w"))

MUSIC_RATINGS_FILE = "/recs/music_ratings.json"

def load_mratings():
    try:
        return json.load(open(MUSIC_RATINGS_FILE))
    except Exception:
        return {}

def save_mratings(r):
    json.dump(r, open(MUSIC_RATINGS_FILE, "w"))

def get_data():
    ratings = load_ratings()
    movies = jf("/Items?IncludeItemTypes=Movie&Recursive=true&fields=Genres,CommunityRating,ProviderIds,Overview,ImageTags,UserData").get("Items", [])
    shows = jf("/Items?IncludeItemTypes=Series&Recursive=true&fields=Genres,CommunityRating,ProviderIds,Overview,ImageTags,UserData").get("Items", [])

    # radarr/sonarr ids for removal + re-download
    radarr_all = radarr("GET", "/movie")
    sonarr_all = sonarr("GET", "/series")
    radarr_movies = {str(m.get("tmdbId")): m.get("id") for m in radarr_all}
    sonarr_series = {str(s.get("tvdbId")): s.get("id") for s in sonarr_all}
    redl = [{"id": m["id"], "title": m["title"], "year": m.get("year"), "type": "movie"} for m in radarr_all if not m.get("monitored")]
    redl_shows = [{"id": s["id"], "title": s["title"], "year": s.get("year"), "type": "show"} for s in sonarr_all if not s.get("monitored")]

    genre_w = collections.Counter()
    for m in movies:
        tid = str((m.get("ProviderIds") or {}).get("Tmdb"))
        r = ratings.get(tid, 0)
        ud = m.get("UserData", {})
        w = 1 + (ud.get("PlayCount") or 0)
        if r == 1 or ud.get("Likes"): w += 3
        elif r == -1: w = 0
        for g in m.get("Genres", []):
            genre_w[g] += w
    try:
        _taste = json.load(open("/recs/taste.json"))
        _alias = {"Sci-Fi & Fantasy": "Science Fiction", "Action & Adventure": "Action", "War & Politics": "War"}
        for _g, _w in _taste.items():
            genre_w[_alias.get(_g, _g)] += _w
    except Exception:
        pass
    top_genres = [g for g, _ in genre_w.most_common(8)]
    genre_ids = [GENRE_MAP[g] for g in top_genres if g in GENRE_MAP]

    def lib_item(m):
        tid = (m.get("ProviderIds") or {}).get("Tmdb")
        tag = (m.get("ImageTags") or {}).get("Primary")
        poster = (WEB + "/Items/%s/Images/Primary?tag=%s&fillHeight=160" % (m["Id"], tag)) if tag else ""
        v = ratings.get(str(tid), 0) if tid else 0
        if m.get("UserData", {}).get("Likes") and v == 0:
            v = 1
        return {"title": m["Name"], "year": m.get("ProductionYear"), "rating": m.get("CommunityRating"),
                "tmdb": tid, "poster": poster, "overview": m.get("Overview") or "",
                "genres": m.get("Genres") or [], "vote": v,
                "rid": radarr_movies.get(str(tid)) if tid else None}

    library = [lib_item(m) for m in movies]
    library.sort(key=lambda x: (x["rating"] or 0), reverse=True)

    def show_item(s):
        tvdb = (s.get("ProviderIds") or {}).get("Tvdb")
        tag = (s.get("ImageTags") or {}).get("Primary")
        poster = (WEB + "/Items/%s/Images/Primary?tag=%s&fillHeight=160" % (s["Id"], tag)) if tag else ""
        return {"title": s["Name"], "year": s.get("ProductionYear"), "rating": s.get("CommunityRating"),
                "tvdb": tvdb, "poster": poster, "overview": s.get("Overview") or "",
                "genres": s.get("Genres") or [], "sid": sonarr_series.get(str(tvdb)) if tvdb else None}

    shows_list = [show_item(s) for s in shows]
    shows_list.sort(key=lambda x: (x["rating"] or 0), reverse=True)

    _cache = None
    try:
        _c = json.load(open(CACHE_FILE))
        if time.time() - _c.get("ts", 0) < CACHE_TTL and _c.get("gkey") == "|".join(map(str, genre_ids)):
            _cache = _c["scored"]
    except Exception:
        pass
    if _cache is not None:
        return top_genres, library, shows_list, _cache, redl, redl_shows

    try:
        profile = json.load(open("/recs/profile.json"))
    except Exception:
        profile = {}
    kw_w = profile.get("keywords", {})
    dir_w = profile.get("directors", {})
    act_w = profile.get("actors", {})

    candidates = {}
    have_tmdb = {int((m.get("ProviderIds") or {}).get("Tmdb")) for m in movies if (m.get("ProviderIds") or {}).get("Tmdb")}

    def add_candidate(r):
        rid = r.get("id")
        if rid and rid not in have_tmdb and ratings.get(str(rid)) != -1:
            candidates[rid] = r

    for gid in genre_ids[:5]:
        for page in (1, 2):
            d = tmdb("/discover/movie?with_genres=%d&sort_by=vote_average.desc&vote_count.gte=200&page=%d" % (gid, page))
            for r in d.get("results", []):
                add_candidate(r)

    for sid in profile.get("seed_tmdb_ids", [])[:8]:
        for kind in ("similar", "recommendations"):
            try:
                d = tmdb("/movie/%s/%s" % (sid, kind))
                for r in d.get("results", [])[:12]:
                    add_candidate(r)
            except Exception:
                pass

    cheap = []
    for rid, r in candidates.items():
        gids = set(r.get("genre_ids", []))
        score = len(gids & set(genre_ids)) * 2 + (r.get("vote_average") or 0) * 0.1
        if ratings.get(str(rid)) == 1:
            score += 5
        cheap.append((score, r))
    cheap.sort(key=lambda x: -x[0])

    rich = []
    for _, r in cheap[:15]:
        rid = r["id"]
        kw, direc, acts = [], set(), set()
        try:
            kw = [k["name"] for k in (tmdb("/movie/%s/keywords" % rid).get("keywords") or [])]
        except Exception:
            pass
        try:
            cr = tmdb("/movie/%s/credits" % rid)
            direc = {c["name"] for c in (cr.get("crew") or []) if c.get("job") == "Director"}
            acts = {c["name"] for c in (cr.get("cast") or [])[:8]}
        except Exception:
            pass
        gids = set(r.get("genre_ids", []))
        go = len(gids & set(genre_ids))
        ko = sum(kw_w.get(k, 0) for k in kw)
        do = sum(dir_w.get(d, 0) for d in direc)
        ao = sum(act_w.get(a, 0) for a in acts)
        score = go * 3 + ko * 2 + do * 3 + ao * 2 + (r.get("vote_average") or 0) * 0.2
        if ratings.get(str(rid)) == 1:
            score += 5
        rich.append((score, r))
    rich.sort(key=lambda x: -x[0])

    scored = []
    for score, r in rich[:12]:
        scored.append((round(score, 1), r["title"], (r.get("release_date") or "")[:4], r.get("vote_average"),
                       r["id"], ratings.get(str(r["id"]), 0), r.get("poster_path"), r.get("overview") or "",
                       [REV_GENRE.get(g, "") for g in r.get("genre_ids", []) if g in REV_GENRE]))

    reasons = deepseek_rank(profile, scored[:10])
    if reasons:
        scored = [(s[0], s[1], s[2], s[3], s[4], s[5], s[6],
                   ("💡 " + reasons[s[1]] + " — " + s[7]) if s[1] in reasons else s[7], s[8]) for s in scored]

    try:
        json.dump({"ts": time.time(), "gkey": "|".join(map(str, genre_ids)), "scored": scored}, open(CACHE_FILE, "w"))
    except Exception:
        pass

    return top_genres, library, shows_list, scored, redl, redl_shows

_music_cache = {"ts": 0, "items": []}

def get_music_recs():
    import urllib.parse as up
    global _music_cache
    if time.time() - _music_cache["ts"] < 1800:
        return _music_cache["items"]
    mratings = load_mratings()
    try:
        hist = json.load(open("/recs/spotify_history.json"))
        seeds = [a["name"] for a in hist.get("artists_long_term", {}).get("items", [])[:10]]
    except Exception:
        seeds = []
    for n, v in mratings.items():
        if v == 1 and n not in seeds:
            seeds.append(n)
    seeds = seeds[:14]
    seed_l = {s.lower() for s in seeds}
    try:
        have = {a["artistName"].lower() for a in lidarr("GET", "/artist")}
    except Exception:
        have = set()
    rel = collections.Counter()
    src = collections.defaultdict(set)
    for name in seeds:
        try:
            r = dz("/search/artist?q=" + up.quote(name))
            a = (r.get("data") or [{}])[0]
            aid = a.get("id")
            if not aid:
                continue
            rr = dz("/artist/%s/related" % aid)
            for x in (rr.get("data") or [])[:10]:
                xn = x["name"]
                if xn.lower() in seed_l or mratings.get(xn, 0) == -1:
                    continue
                rel[xn] += 1
                src[xn].add(name)
        except Exception:
            pass
        time.sleep(0.2)
    out = []
    for name, c in rel.most_common(50):
        if name.lower() in have:
            continue
        out.append((name, c, sorted(src[name])[:3], mratings.get(name, 0)))
    out = out[:15]
    _music_cache = {"ts": time.time(), "items": out}
    return out

def get_music_library():
    try:
        songs = jf("/Items?IncludeItemTypes=Audio&Recursive=true&fields=Artists,Album,AlbumId,RunTimeTicks,Genres&SortBy=AlbumArtist,Album,IndexNumber&Limit=5000").get("Items", [])
    except Exception:
        songs = []
    try:
        albums = jf("/Items?IncludeItemTypes=MusicAlbum&Recursive=true&fields=AlbumArtist,Artists&SortBy=DateCreated&SortOrder=Descending&Limit=24").get("Items", [])
    except Exception:
        albums = []
    return songs, albums

def music_data_json(songs):
    data = []
    for s in songs:
        artist = ", ".join(s.get("Artists") or [s.get("Album", "")])
        data.append({"id": s["Id"], "title": s["Name"], "artist": artist,
                     "album": s.get("Album") or "", "aid": s.get("AlbumId") or "",
                     "dur": (s.get("RunTimeTicks") or 0) // 10000000,
                     "g": (s.get("Genres") or ["Other"])[0]})
    return json.dumps(data)

PLAYLISTS_FILE = "/recs/playlists.json"

def load_playlists():
    try:
        return json.load(open(PLAYLISTS_FILE))
    except Exception:
        return {}

def save_playlists(p):
    json.dump(p, open(PLAYLISTS_FILE, "w"))

def song_html(songs):
    out = []
    for s in songs:
        artist = ", ".join(s.get("Artists") or [s.get("Album", "")])
        out.append('<div class="song" data-id="%s" data-title="%s" data-artist="%s">'
                   '<div class="si"><div class="t">%s</div><div class="gr">%s</div></div>'
                   '<span class="pl">▶</span></div>'
                   % (s["Id"], html.escape(s["Name"], quote=True), html.escape(artist, quote=True),
                      html.escape(s["Name"]), html.escape(artist)))
    return "".join(out)

def album_covers(albums):
    import urllib.parse as up
    for a in albums:
        a["cover"] = ""
        try:
            q = (a.get("Name") or "") + " " + (a.get("AlbumArtist") or "")
            r = dz("/search/album?q=" + up.quote(q))
            alb = (r.get("data") or [{}])[0]
            a["cover"] = alb.get("cover_big") or alb.get("cover_medium") or ""
        except Exception:
            pass
        time.sleep(0.12)
    return albums

def album_html(albums):
    out = []
    for a in albums:
        artist = a.get("AlbumArtist") or (a.get("Artists") or ["Unknown"])[0]
        cover = a.get("cover") or ("/jf/Items/%s/Images/Primary?maxHeight=300" % a["Id"])
        img = '<img src="%s" loading="lazy" alt="">' % html.escape(cover, quote=True)
        out.append('<div class="album" data-id="%s" data-name="%s" data-artist="%s"><div class="ac">%s</div>'
                   '<div class="t">%s</div><div class="gr">%s</div></div>'
                   % (a["Id"], html.escape(a["Name"], quote=True), html.escape(artist, quote=True), img,
                      html.escape(a["Name"]), html.escape(artist)))
    return "".join(out)

def music_html(items):
    out = []
    for name, c, src, vote in items:
        up = ' class="up sel"' if vote == 1 else ' class="up"'
        down = ' class="down sel"' if vote == -1 else ' class="down"'
        esc = html.escape(name, quote=True)
        out.append('<div class="ditem"><div class="dt">%s</div>'
                   '<div class="dg">because you like: %s</div>'
                   '<div class="dacts">'
                   '<button class="add" data-name="%s" onclick="addArtist(this.dataset.name,this)">➕ Add</button>'
                   '<button%s data-name="%s" data-v="1" onclick="mrate(this.dataset.name,this.dataset.v,this)">👍</button>'
                   '<button%s data-name="%s" data-v="-1" onclick="mrate(this.dataset.name,this.dataset.v,this)">👎</button>'
                   '</div></div>'
                   % (html.escape(name), html.escape(", ".join(src)), esc, up, esc, down, esc))
    return "".join(out)

HTML = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<link rel="manifest" href="/manifest.json">
<link rel="apple-touch-icon" href="/icon.png">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="apple-mobile-web-app-title" content="Streamnico">
<meta name="theme-color" content="#0d1117">
<title>Streamnico</title>
<style>
body{background:#0d1117;color:#e6edf3;font-family:-apple-system,Segoe UI,Roboto,sans-serif;margin:0;padding:16px;max-width:760px;margin:auto}
h1{font-size:20px} h2{font-size:15px;color:#58a6ff;margin:22px 0 10px}
.g{color:#8b949e;font-size:13px;margin-bottom:16px}
.item{display:flex;align-items:flex-start;gap:12px;padding:10px;border:1px solid #30363d;border-radius:12px;margin-bottom:10px}
img{width:54px;height:80px;object-fit:cover;border-radius:6px;background:#21262d;flex-shrink:0}
.meta{flex:1;min-width:0} .t{font-weight:600} .y,.r{color:#8b949e;font-size:13px}
.gr{color:#58a6ff;font-size:11px;margin-top:2px}
.d{color:#8b949e;font-size:12px;line-height:1.4;margin-top:4px;display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden}
.have{color:#3fb950;font-size:11px;font-weight:600;margin-left:6px}
button{border:1px solid #30363d;background:#21262d;color:#e6edf3;border-radius:8px;padding:8px 12px;font-size:16px;cursor:pointer}
button.up.sel{background:#1f6f1f} button.down.sel{background:#6e1f1f}
button.del{color:#f85149;font-size:14px;padding:8px 10px}
</style></head><body>
<h1>🎬 Streamnico</h1>
<div class="g"><a href="/music" style="color:#58a6ff">🎵 Music suggestions →</a></div>
<div class="g">Top genres: __GENRES__</div>
<h2>📚 Movies — rate &amp; manage</h2>
__MOVIES__
<h2>📺 Shows</h2>
__SHOWS__
<h2>♻️ Re-download</h2>
__REDL__
<h2>✨ Suggested for you</h2>
__ITEMS__
<h2>🎵 Artists to explore</h2>
__MUSIC__
<script>
async function rate(tmdb, v, btn){
  if(!tmdb){return;}
  await fetch('/rate?tmdb='+encodeURIComponent(tmdb)+'&v='+v, {method:'POST'});
  const pair = btn.parentElement.querySelectorAll('button:not(.del)');
  pair.forEach(b=>b.classList.remove('sel'));
  btn.classList.add('sel');
}
async function removeMovie(rid, btn){
  if(!confirm('Remove this movie (deletes files)?')) return;
  await fetch('/remove?type=movie&id='+rid, {method:'POST'});
  btn.closest('.item').remove();
}
async function removeShow(sid, btn){
  if(!confirm('Remove this show (deletes all files)?')) return;
  await fetch('/remove?type=show&id='+sid, {method:'POST'});
  btn.closest('.item').remove();
}
async function redownload(type, id, btn){
  if(!confirm('Re-download this? (sets monitored + search)')) return;
  await fetch('/redownload?type='+type+'&id='+id, {method:'POST'});
  btn.closest('.item').remove();
}
async function addArtist(name, btn){
  if(!confirm('Add artist "'+name+'" to Lidarr?')) return;
  await fetch('/addartist?name='+encodeURIComponent(name), {method:'POST'});
  btn.closest('.item').remove();
}
</script>
</body></html>"""

MUSIC_HTML = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<link rel="manifest" href="/manifest.json"><link rel="apple-touch-icon" href="/icon.png">
<meta name="apple-mobile-web-app-capable" content="yes"><meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="theme-color" content="#0f0f16"><title>Streamnico Music</title>
<style>
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
body{background:#0f0f16;color:#fff;font-family:-apple-system,Segoe UI,Roboto,sans-serif;margin:0;padding:0 0 130px;max-width:720px;margin:0 auto}
.hero{background:linear-gradient(135deg,#7c3aed 0%,#ec4899 100%);padding:24px 18px 20px}
h1{font-size:24px;margin:0 0 2px}h2{font-size:20px;margin:0}h3{font-size:15px;color:#b3b3b3;margin:20px 16px 8px}
.sub{color:rgba(255,255,255,.8);font-size:13px}
.searchwrap{position:sticky;top:0;z-index:15;background:#0f0f16;padding:8px 16px}
#search{width:100%;background:#1c1c26;border:none;border-radius:12px;padding:12px 16px;color:#fff;font-size:15px;outline:none}
.btn-shuffle{background:#fff;border:none;color:#111;font-weight:700;border-radius:50px;padding:13px 24px;font-size:15px;cursor:pointer;margin:14px 0 4px}
.gtile-grid{display:grid;grid-template-columns:repeat(2,1fr);gap:12px;padding:0 16px}
.gtile{border-radius:14px;padding:16px 14px;cursor:pointer;display:flex;align-items:center;gap:10px;min-height:76px}
.gt-emoji{font-size:28px}.gt-name{font-weight:700;font-size:14px}.gt-count{font-size:12px;opacity:.85}
.song{display:flex;align-items:center;gap:12px;padding:9px 16px;cursor:pointer}
.song:active{background:#1c1c26}
.song.playing .t{color:#a78bfa}
.th{width:46px;height:46px;border-radius:4px;object-fit:cover;background:#1c1c26;flex-shrink:0}
.si{flex:1;min-width:0}.t{font-weight:500;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.gr{color:#b3b3b3;font-size:13px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.al{color:#b3b3b3}.dur{color:#b3b3b3;font-size:12px;flex-shrink:0}
.artist-grid{display:grid;grid-template-columns:repeat(3,1fr);gap:16px;padding:4px 16px}
.artist-circle{display:flex;flex-direction:column;align-items:center;gap:7px;cursor:pointer;text-align:center;min-width:0;overflow:hidden}
.artist-circle img{width:96px;height:96px;border-radius:50%;object-fit:cover;background:#1c1c26;box-shadow:0 4px 14px rgba(0,0,0,.4)}
.avatar{position:relative;width:96px;height:96px;border-radius:50%;background:linear-gradient(135deg,#7c3aed,#ec4899);overflow:hidden;display:flex;align-items:center;justify-content:center;flex-shrink:0;box-shadow:0 4px 14px rgba(0,0,0,.4)}
.avatar img{position:absolute;inset:0;width:100%;height:100%;object-fit:cover}
.avatar .letter{font-size:34px;font-weight:700;color:#fff}
.artist-circle .t{font-size:13px;max-width:100%;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;text-align:center;word-break:break-word}
.artist-circle .t{font-size:13px;max-width:100%}
.album-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(140px,1fr));gap:14px;padding:4px 16px}
.album{cursor:pointer;background:#181822;padding:10px;border-radius:12px}
.ac img{width:100%;border-radius:8px;aspect-ratio:1;object-fit:cover;background:#1c1c26}
.album .t{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;font-size:14px;line-height:1.25;min-height:2.5em}
.item{display:flex;align-items:center;gap:12px;padding:10px 16px}
.item .meta{flex:1;min-width:0}.item .y{color:#b3b3b3;font-size:13px}
.ditem{background:#181822;border-radius:14px;padding:14px 16px;margin:8px 16px}
.dt{font-weight:600;font-size:15px}.dg{color:#b3b3b3;font-size:13px;margin:4px 0 10px}
.dacts{display:flex;gap:8px;align-items:center}
.dacts .add{flex:1;background:linear-gradient(135deg,#7c3aed,#ec4899);color:#fff;border:none;font-weight:600}
.dhead{display:flex;align-items:center;gap:10px;padding:12px 16px}
.dhead button{background:none;border:none;color:#fff;font-size:24px;cursor:pointer;padding:4px}
.dhead .sp{flex:1}
.dock{position:fixed;bottom:0;left:0;right:0;z-index:20;background:#181822;border-top:1px solid #26262f;padding-bottom:env(safe-area-inset-bottom)}
.mpbar{height:2px;background:#333}.mpbar #mpfill{height:100%;background:#a78bfa;width:0}
.miniplayer{display:none;align-items:center;gap:12px;padding:8px 16px;cursor:pointer;border-bottom:1px solid #26262f}
.miniplayer .th{width:40px;height:40px}
.bottomnav{display:flex}
.bottomnav button{flex:1;border:none;background:none;color:#8b8b93;display:flex;flex-direction:column;align-items:center;gap:3px;padding:9px 0;font-size:11px;cursor:pointer}
.bottomnav .ico{font-size:20px}.bottomnav button.active{color:#a78bfa}
#player{position:fixed;inset:0;background:#14141c;z-index:30;display:flex;flex-direction:column;padding:40px 24px 24px;transform:translateY(100%);transition:transform .28s ease}
#player.show{transform:translateY(0)}
.collapse{background:none;border:none;color:#b3b3b3;font-size:26px;cursor:pointer;align-self:flex-start;margin-bottom:16px}
.npbig{width:min(80vw,320px);height:min(80vw,320px);border-radius:12px;object-fit:cover;background:#1c1c26;box-shadow:0 10px 30px rgba(0,0,0,.5);align-self:center;margin:8px 0 24px}
#np{font-size:20px;font-weight:700;text-align:center}#npsub{color:#b3b3b3;font-size:15px;text-align:center;margin-top:4px}
#bar{height:4px;background:#4d4d4d;cursor:pointer;margin:24px 0 8px;border-radius:2px}
#fill{height:100%;background:#a78bfa;width:0;border-radius:2px}
.controls{display:flex;align-items:center;justify-content:center;gap:26px;margin-top:16px}
.controls button{background:none;border:none;color:#fff;font-size:26px;cursor:pointer;padding:10px;min-width:44px;min-height:44px}
#pb{background:linear-gradient(135deg,#7c3aed,#ec4899);border-radius:50%;width:60px;height:60px;color:#fff;font-size:24px}
button{border:1px solid #333;background:#23232c;color:#fff;border-radius:8px;padding:9px 13px;font-size:15px;cursor:pointer}
button.up.sel{background:#1f6f1f}button.down.sel{background:#6e1f1f}
button:active,.album:active,.gtile:active{transform:scale(.97)}
button,.album,.song,.gtile{transition:background .15s,transform .1s}
#picker{position:fixed;inset:0;background:rgba(0,0,0,.72);z-index:50;display:none;align-items:center;justify-content:center;padding:24px}
.pkc{background:#181822;border-radius:14px;padding:20px;width:100%;max-width:340px}
.pkc button{display:block;width:100%;text-align:left;margin:6px 0}
</style></head><body>
<div class="hero">
  <h1>Good evening 👋</h1>
  <div class="sub">__COUNT__ songs in your library</div>
  <button class="btn-shuffle shufflebtn" onclick="shuffleAll()">🔀 Shuffle all</button>
</div>
<div class="searchwrap"><input id="search" type="search" placeholder="Search songs, artists…" oninput="doSearch(this.value)" autocomplete="off"></div>
<div id="searchview" style="display:none"><div id="searchsongs"></div><h3>Artists</h3><div id="searchartists"></div><h3>Add to library</h3><div id="searchadd"></div></div>
<div id="view-home"><h3>Browse genres</h3><div class="gtile-grid" id="gtiles"></div><h3>All songs</h3><div id="allsongs"></div></div>
<div id="view-artists" style="display:none"><div class="artist-grid" id="artists"></div></div>
<div id="view-discover" style="display:none">__DISCOVER__</div>
<div id="view-playlists" style="display:none"><div style="display:flex;gap:8px;padding:12px 16px"><input id="plname" placeholder="New playlist…" style="flex:1;background:#1c1c26;border:none;border-radius:8px;padding:11px 14px;color:#fff;font-size:15px;outline:none"><button onclick="createPlaylist()">Create</button></div><div id="pllist"></div></div>
<div id="view-artist" style="display:none"></div>
<div id="view-album" style="display:none"></div>
<div id="view-genre" style="display:none"></div>
<div id="view-playlist" style="display:none"></div>
<div class="dock">
  <div class="mpbar"><div id="mpfill"></div></div>
  <div class="miniplayer" id="mini" onclick="expandPlayer()">
    <img id="mpimg" class="th" alt="">
    <div class="si"><div id="mpn">—</div><div id="mpsub" class="gr"></div></div>
    <button onclick="event.stopPropagation();toggle()" id="mpbtn">▶</button>
  </div>
  <nav class="bottomnav">
    <button data-tab="home" class="active" onclick="goTab('home',this)"><span class="ico">🏠</span><span>Home</span></button>
    <button data-tab="artists" onclick="goTab('artists',this)"><span class="ico">👤</span><span>Artists</span></button>
    <button data-tab="discover" onclick="goTab('discover',this)"><span class="ico">✨</span><span>Discover</span></button>
    <button data-tab="playlists" onclick="goTab('playlists',this)"><span class="ico">📋</span><span>Playlists</span></button>
  </nav>
</div>
<div id="player">
  <button class="collapse" onclick="collapsePlayer()">⌄</button>
  <img id="npimg" class="npbig" alt="">
  <div id="np">—</div><div id="npsub"></div>
  <div style="display:flex;justify-content:space-between;font-size:12px;color:#b3b3b3;margin-top:20px"><span id="curt">0:00</span><span id="tot">0:00</span></div>
  <div id="bar" onclick="seek(event)"><div id="fill"></div></div>
  <div class="controls">
    <button class="shufflebtn" onclick="shuffleAll()">🔀</button>
    <button onclick="prev()">⏮</button>
    <button id="pb" onclick="toggle()">▶</button>
    <button onclick="next()">⏭</button>
    <button onclick="pickPlaylist()" style="font-size:18px">➕</button>
  </div>
</div>
<div id="picker"><div class="pkc"><div style="font-weight:700;margin-bottom:10px">Add to playlist</div><div id="pksongs"></div><button onclick="closePicker()" style="margin-top:10px">Cancel</button></div></div>
<audio id="au" playsinline webkit-playsinline preload="auto"></audio>
<script>
const SONGS = __SONGS_JSON__;
const $=id=>document.getElementById(id);
const au=$('au'),pb=$('pb'),np=$('np'),npsub=$('npsub'),npimg=$('npimg'),mpn=$('mpn'),mpsub=$('mpsub'),mpimg=$('mpimg'),mpbtn=$('mpbtn');
let q=[],i=0,list=SONGS,view='home',hist=[],curArtist='',curAlbum='',curGenre='',curPlaylist='',playlists={},curId='',shuffled=false;

const GCOLORS={'Rock':['#ef4444','#f97316'],'Classic Rock':['#dc2626','#f59e0b'],'Hard Rock':['#b91c1c','#f97316'],'Heavy Metal':['#374151','#111827'],'Metal':['#374151','#111827'],'Thrash':['#111827','#4b5563'],'Pop':['#ec4899','#f43f5e'],'Indie':['#8b5cf6','#d946ef'],'Indie Rock':['#8b5cf6','#d946ef'],'Alternative':['#6366f1','#8b5cf6'],'Alternative & Punk':['#6366f1','#8b5cf6'],'Electronic':['#06b6d4','#3b82f6'],'Abstract':['#14b8a6','#06b6d4'],'Folk':['#84cc16','#22c55e'],'Folk-Rock':['#65a30d','#84cc16'],'Country':['#f59e0b','#b45309'],'Jazz':['#f59e0b','#92400e'],'Psychedelic':['#d946ef','#8b5cf6'],'Blues':['#0ea5e9','#1e40af'],'Punk':['#f43f5e','#ef4444'],'Hip-Hop':['#8b5cf6','#6d28d9'],'Reggae':['#f59e0b','#dc2626'],'Latin':['#f97316','#ef4444'],'Classical':['#78716c','#44403c'],'Soul':['#ec4899','#8b5cf6']};
const GEMOJI={'Rock':'🎸','Classic Rock':'🎸','Hard Rock':'🎸','Heavy Metal':'🤘','Metal':'🤘','Pop':'🎤','Indie':'🎸','Indie Rock':'🎸','Alternative':'🎸','Alternative & Punk':'🎸','Electronic':'🎛️','Abstract':'🎨','Folk':'🎻','Folk-Rock':'🎻','Country':'🤠','Jazz':'🎷','Psychedelic':'🌀','Blues':'🎺','Punk':'🧷','Hip-Hop':'🎤','Reggae':'🌴','Latin':'💃','Classical':'🎼','Soul':'🎤'};
function gcolor(g){return GCOLORS[g]||['#6b7280','#374151'];}
function gemoji(g){return GEMOJI[g]||'🎵';}

function esc(s){return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');}
function fmt(d){d=Math.round(d||0);return Math.floor(d/60)+':'+String(d%60).padStart(2,'0');}
function songRow(s,j){return '<div class="song" data-i="'+j+'" data-id="'+s.id+'">'+(s.aid?'<img class="th" src="/jf/Items/'+s.aid+'/Images/Primary?maxHeight=90">':'<span class="th"></span>')+'<div class="si"><div class="t">'+esc(s.title)+'</div><div class="gr"><span class="al" data-artist="'+esc(s.artist)+'">'+esc(s.artist)+'</span> · '+esc(s.album)+'</div></div><span class="dur">'+fmt(s.dur)+'</span></div>';}

function goTab(v,btn){view=v;hist=[];render();}
function go(v){hist.push(view);view=v;render();}
function back(){if(hist.length){view=hist.pop();render();}}

function render(){
  ['home','artists','discover','playlists'].forEach(t=>$('view-'+t).style.display=(t===view)?'block':'none');
  ['artist','album','genre','playlist'].forEach(t=>$('view-'+t).style.display=(t===view)?'block':'none');
  $('searchview').style.display='none';
  document.querySelectorAll('.bottomnav button').forEach(b=>b.classList.toggle('active',b.dataset.tab===view));
  if(view==='home')renderHome();
  if(view==='artists')renderArtists();
  if(view==='artist')renderArtist();
  if(view==='album')renderAlbum();
  if(view==='genre')renderGenre();
  if(view==='playlists')renderPlaylists();
  if(view==='playlist')renderPlaylist();
}

function renderHome(){
  const by={};
  SONGS.forEach((s,idx)=>{const g=s.g||'Other';(by[g]=by[g]||[]).push(idx);});
  $('gtiles').innerHTML=Object.keys(by).sort((a,b)=>by[b].length-by[a].length).map(g=>{const c=gcolor(g);return '<div class="gtile" style="background:linear-gradient(135deg,'+c[0]+','+c[1]+')" data-g="'+esc(g)+'"><span class="gt-emoji">'+gemoji(g)+'</span><div><div class="gt-name">'+esc(g)+'</div><div class="gt-count">'+by[g].length+' songs</div></div></div>';}).join('');
  $('allsongs').innerHTML=SONGS.slice(0,50).map(songRow).join('');
  list=SONGS;
}

function renderGenre(){
  const name=curGenre;
  const songs=SONGS.filter(s=>(s.g||'Other')===name);
  list=songs;
  $('view-genre').innerHTML='<div class="dhead"><button onclick="back()">←</button><h2 class="sp">'+gemoji(name)+' '+esc(name)+'</h2><button class="btn-shuffle" style="margin:0" onclick="shuffleList(songs)">🔀</button><button class="btn-shuffle" style="margin:0" onclick="playList(songs)">▶</button></div><div>'+songs.map(songRow).join('')+'</div>';
}

function renderArtists(){
  const arts={};
  SONGS.forEach(s=>{const n=(s.artist||'').trim();if(!n)return;if(!arts[n])arts[n]={n:n,c:0,aid:s.aid};arts[n].c++;});
  $('artists').innerHTML=Object.values(arts).sort((a,b)=>a.n.localeCompare(b.n)).map(a=>{
    const initial=esc(a.n[0].toUpperCase());
    const img=a.aid?'<img src="/jf/Items/'+a.aid+'/Images/Primary?maxHeight=200" onerror="this.remove()" alt="">':'';
    return '<div class="artist-circle" data-artist="'+esc(a.n)+'"><div class="avatar">'+img+'<span class="letter">'+initial+'</span></div><div class="t">'+esc(a.n)+'</div><div class="gr">'+a.c+' songs</div></div>';
  }).join('');
}

function renderArtist(){
  const name=curArtist;
  const songs=SONGS.filter(s=>(s.artist||'').toLowerCase().includes(name.toLowerCase()));
  list=songs;
  const alb={};
  songs.forEach(s=>{if(s.album)alb[s.album]={n:s.album,aid:s.aid};});
  const albHtml=Object.values(alb).slice(0,20).map(x=>'<div class="album" data-name="'+esc(x.n)+'" data-artist="'+esc(name)+'"><div class="ac"><img src="'+(x.aid?'/jf/Items/'+x.aid+'/Images/Primary?maxHeight=200':'')+'"></div><div class="t">'+esc(x.n)+'</div></div>').join('');
  $('view-artist').innerHTML='<div class="dhead"><button onclick="back()">←</button><h2 class="sp">'+esc(name)+'</h2><button class="btn-shuffle" style="margin:0" onclick="shuffleList(songs)">🔀</button><button class="btn-shuffle" style="margin:0" onclick="playList(songs)">▶</button></div><h3>Albums</h3><div class="album-grid">'+albHtml+'</div><h3>'+songs.length+' songs</h3><div>'+songs.map(songRow).join('')+'</div><h3>Similar artists</h3><div id="sim" style="padding:0 16px">loading…</div>';
  fetch('/artistinfo?name='+encodeURIComponent(name)).then(r=>r.json()).then(d=>{
    $('sim').innerHTML=(d.similar||[]).map(x=>'<div class="item"><img class="th" src="'+x.image+'"><div class="meta"><div class="t sim-art" data-artist="'+esc(x.name)+'">'+esc(x.name)+'</div></div><button class="sim-add" data-name="'+esc(x.name)+'">➕</button></div>').join('')||'<div class="sub" style="padding:0 16px">none</div>';
  }).catch(()=>{$('sim').innerHTML='';});
}

function renderAlbum(){
  const name=curAlbum;
  const songs=SONGS.filter(s=>s.album===name&&(!curArtist||(s.artist||'').includes(curArtist)));
  list=songs;
  $('view-album').innerHTML='<div class="dhead"><button onclick="back()">←</button><div class="sp"><h2>'+esc(name)+'</h2><div class="sub">'+esc(songs[0]?songs[0].artist:'')+'</div></div><button class="btn-shuffle" style="margin:0" onclick="shuffleList(songs)">🔀</button><button class="btn-shuffle" style="margin:0" onclick="playList(songs)">▶</button></div><div>'+songs.map(songRow).join('')+'</div>';
}

function renderPlaylists(){
  $('pllist').innerHTML=Object.keys(playlists).map(n=>'<div class="item pl-item" data-name="'+esc(n)+'"><div class="meta"><div class="t">'+esc(n)+'</div><div class="y">'+playlists[n].length+' songs</div></div><button class="pl-del" data-name="'+esc(n)+'">🗑</button></div>').join('')||'<div class="sub" style="padding:0 16px">🎵 no playlists yet</div>';
}
function renderPlaylist(){
  const pl=playlists[curPlaylist]||[];
  list=pl;
  $('view-playlist').innerHTML='<div class="dhead"><button onclick="back()">←</button><h2 class="sp">'+esc(curPlaylist)+'</h2><button class="btn-shuffle" style="margin:0" onclick="playList(pl)">▶</button></div><div>'+pl.map(songRow).join('')+'</div>';
}
function loadPlaylists(){fetch('/playlists').then(r=>r.json()).then(d=>{playlists=d||{};if(view==='playlists')renderPlaylists();}).catch(()=>{});}
function createPlaylist(){const n=$('plname').value.trim();if(!n)return;fetch('/playlist/create?name='+encodeURIComponent(n),{method:'POST'}).then(()=>{$('plname').value='';loadPlaylists();});}
function delPlaylist(name){if(!confirm('Delete playlist?'))return;fetch('/playlist/del?name='+encodeURIComponent(name),{method:'POST'}).then(()=>loadPlaylists());}

function highlight(){document.querySelectorAll('.song').forEach(r=>r.classList.toggle('playing',r.dataset.id===curId));}
function load(){const t=q[i];curId=t.id;au.src='/jf/Audio/'+t.id+'/stream?static=true';np.textContent=t.title;npsub.textContent=t.artist;npimg.src=t.aid?'/jf/Items/'+t.aid+'/Images/Primary?maxHeight=600':'';mpn.textContent=t.title;mpsub.textContent=t.artist;mpimg.src=t.aid?'/jf/Items/'+t.aid+'/Images/Primary?maxHeight=80':'';$('tot').textContent=fmt(t.dur);$('mini').style.display='flex';au.play().catch(()=>{});pb.textContent='⏸';mpbtn.textContent='⏸';highlight();if('mediaSession'in navigator){navigator.mediaSession.metadata=new MediaMetadata({title:t.title,artist:t.artist,album:t.album||'',artwork:t.aid?[{src:'/jf/Items/'+t.aid+'/Images/Primary?maxHeight=512',sizes:'512x512',type:'image/jpeg'}]:[]});}}
function playAt(n){q=list.slice();i=n;shuffled=false;load();updateShuffle();}
function playList(songs){if(!songs.length)return;q=songs.slice();i=0;shuffled=false;load();updateShuffle();}
function shuffleList(songs){if(!songs.length)return;q=songs.slice().sort(()=>Math.random()-0.5);i=0;shuffled=true;load();updateShuffle();}
function shuffleAll(){q=SONGS.slice().sort(()=>Math.random()-0.5);i=0;shuffled=true;load();updateShuffle();}
function updateShuffle(){document.querySelectorAll('.shufflebtn').forEach(b=>b.classList.toggle('on',shuffled));}
function toggle(){if(au.paused){au.play();pb.textContent='⏸';mpbtn.textContent='⏸';}else{au.pause();pb.textContent='▶';mpbtn.textContent='▶';}}
function next(){if(i<q.length-1){i++;load();}}
function prev(){if(i>0){i--;load();}}
function seek(e){if(!au.duration)return;const b=$('bar');au.currentTime=(e.clientX-b.getBoundingClientRect().left)/b.offsetWidth*au.duration;}
au.addEventListener('timeupdate',()=>{if(au.duration){const p=(au.currentTime/au.duration*100)+'%';$('fill').style.width=p;$('mpfill').style.width=p;}$('curt').textContent=fmt(au.currentTime);});
au.addEventListener('ended',next);
if('mediaSession'in navigator){
  navigator.mediaSession.setActionHandler('play',async()=>{try{await au.play();}catch(e){}pb.textContent='⏸';mpbtn.textContent='⏸';});
  navigator.mediaSession.setActionHandler('pause',()=>{au.pause();pb.textContent='▶';mpbtn.textContent='▶';});
  navigator.mediaSession.setActionHandler('previoustrack',()=>prev());
  navigator.mediaSession.setActionHandler('nexttrack',()=>next());
  au.addEventListener('play',()=>{navigator.mediaSession.playbackState='playing';pb.textContent='⏸';mpbtn.textContent='⏸';});
  au.addEventListener('pause',()=>{navigator.mediaSession.playbackState='paused';pb.textContent='▶';mpbtn.textContent='▶';});
}
function expandPlayer(){$('player').classList.add('show');}
function collapsePlayer(){$('player').classList.remove('show');}

function doSearch(q){
  q=(q||'').trim().toLowerCase();
  if(!q){$('searchview').style.display='none';render();return;}
  $('searchview').style.display='block';
  ['home','artists','discover','playlists','artist','album','genre','playlist'].forEach(t=>$('view-'+t).style.display='none');
  const m=SONGS.filter(s=>(s.title+' '+s.artist+' '+s.album).toLowerCase().includes(q));
  list=m;
  $('searchsongs').innerHTML='<div class="sub" style="padding:0 16px">'+m.length+' songs</div>'+m.slice(0,80).map(songRow).join('');
  const arts=[...new Set(SONGS.filter(s=>(s.artist||'').toLowerCase().includes(q)).map(s=>s.artist))].slice(0,15);
  $('searchartists').innerHTML=arts.map(a=>'<div class="item art-item" data-artist="'+esc(a)+'"><div class="meta"><div class="t">'+esc(a)+'</div></div></div>').join('')||'<div class="sub" style="padding:0 16px">none</div>';
  $('searchadd').innerHTML='<div class="sub" style="padding:0 16px">searching…</div>';
  fetch('/searchcatalog?q='+encodeURIComponent(q)).then(r=>r.json()).then(d=>{$('searchadd').innerHTML=(d||[]).map(a=>'<div class="item"><div class="meta"><div class="t">'+esc(a.name)+'</div></div><button class="sim-add" data-name="'+esc(a.name)+'">➕</button></div>').join('')||'<div class="sub" style="padding:0 16px">none</div>';}).catch(()=>{});
}

function pickPlaylist(){
  if(!q[i])return;
  $('pksongs').innerHTML=Object.keys(playlists).map(n=>'<button class="pk-add" data-name="'+esc(n)+'">'+esc(n)+'</button>').join('')||'<div class="sub">no playlists yet</div>';
  $('picker').style.display='flex';
}
function closePicker(){$('picker').style.display='none';}
function addToPl(name){const t=q[i];if(!t)return;fetch('/playlist/add?name='+encodeURIComponent(name)+'&id='+encodeURIComponent(t.id)+'&title='+encodeURIComponent(t.title)+'&artist='+encodeURIComponent(t.artist)+'&aid='+(t.aid||'')+'&album='+encodeURIComponent(t.album||'')+'&dur='+(t.dur||0),{method:'POST'}).then(()=>{closePicker();loadPlaylists();});}
async function addArtist(name,btn){if(!confirm('Add artist "'+name+'" to Lidarr?'))return;await fetch('/addartist?name='+encodeURIComponent(name),{method:'POST'});if(btn)btn.closest('.item').remove();}
async function mrate(name,v,btn){await fetch('/musicrate?name='+encodeURIComponent(name)+'&v='+v,{method:'POST'});const p=btn.parentElement.querySelectorAll('button.up, button.down');p.forEach(b=>b.classList.remove('sel'));btn.classList.add('sel');}

document.addEventListener('click',e=>{
  const al=e.target.closest('.al');if(al){curArtist=al.dataset.artist;go('artist');return;}
  const ar=e.target.closest('.art-item');if(ar){curArtist=ar.dataset.artist;go('artist');return;}
  const ac=e.target.closest('.artist-circle');if(ac){curArtist=ac.dataset.artist;go('artist');return;}
  const sa=e.target.closest('.sim-art');if(sa){curArtist=sa.dataset.artist;go('artist');return;}
  const gt=e.target.closest('.gtile');if(gt){curGenre=gt.dataset.g;go('genre');return;}
  const ab=e.target.closest('.album');if(ab){curAlbum=ab.dataset.name;curArtist=ab.dataset.artist||curArtist;go('album');return;}
  const s=e.target.closest('.song');if(s){playAt(+s.dataset.i);return;}
  const si=e.target.closest('.sim-add');if(si){addArtist(si.dataset.name,si);return;}
  const pd=e.target.closest('.pl-del');if(pd){delPlaylist(pd.dataset.name);return;}
  const pl=e.target.closest('.pl-item');if(pl){curPlaylist=pl.dataset.name;go('playlist');return;}
  const pk=e.target.closest('.pk-add');if(pk){addToPl(pk.dataset.name);return;}
});

render();
loadPlaylists();
</script>
</body></html>
"""

def item_html(title, year, rating, poster, overview, genres, vote, have, del_type, del_id, rkey=""):
    img = ('<img src="%s" alt="">' % poster) if poster else '<img src="" alt="">'
    have_badge = '<span class="have">✓</span>' if have else ''
    up = ' class="up sel"' if vote == 1 else ' class="up"'
    down = ' class="down sel"' if vote == -1 else ' class="down"'
    gr = '<div class="gr">%s</div>' % " · ".join(genres[:4]) if genres else ''
    del_btn = ''
    if del_type == 'movie':
        del_btn = '<button class="del" onclick="removeMovie(%s,this)">🗑</button>' % del_id
    elif del_type == 'show':
        del_btn = '<button class="del" onclick="removeShow(%s,this)">🗑</button>' % del_id
    tid = json.dumps(str(rkey)) if rkey else '""'
    return ('<div class="item">%s<div class="meta"><div class="t">%s%s</div>'
            '<div class="y">%s · <span class="r">⭐ %.1f</span></div>%s<div class="d">%s</div></div>'
            '%s'
            '<button%s onclick="rate(%s,1,this)">👍</button>'
            '<button%s onclick="rate(%s,-1,this)">👎</button></div>'
            % (img, title, have_badge, year or "", rating or 0, gr, (overview or "")[:200], del_btn,
               up, tid, down, tid))

def redl_html(items):
    out = []
    for it in items:
        out.append('<div class="item"><div class="meta"><div class="t">%s <span class="y">(%s)</span></div></div>'
                   '<button class="up" onclick="redownload(\'%s\',%s,this)">⬇</button></div>'
                   % (it["title"], it.get("year") or "", it["type"], it["id"]))
    return "".join(out)

class Handler(BaseHTTPRequestHandler):
    def proxy_jf(self, path):
        try:
            req = urllib.request.Request(JF + path[3:], headers={"Authorization": 'MediaBrowser Token="%s"' % JF_KEY})
            rng = self.headers.get("Range")
            if rng:
                req.add_header("Range", rng)
            resp = urllib.request.urlopen(req, timeout=120)
            self.send_response(resp.status)
            for h in ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges", "Cache-Control", "ETag", "Last-Modified"):
                if resp.headers.get(h):
                    self.send_header(h, resp.headers[h])
            self.end_headers()
            # stream through in chunks: playback starts as soon as the first bytes arrive
            while True:
                chunk = resp.read(64 * 1024)
                if not chunk:
                    break
                self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            try:
                self.send_response(500); self.end_headers(); self.wfile.write(str(e).encode())
            except Exception:
                pass

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/manifest.json":
            self.send_response(200); self.send_header("Content-Type", "application/manifest+json"); self.end_headers()
            self.wfile.write(json.dumps(MANIFEST).encode()); return
        if path in ("/icon.png", "/apple-touch-icon.png"):
            self.send_response(200); self.send_header("Content-Type", "image/png"); self.end_headers()
            self.wfile.write(ICON); return
        if path.startswith("/jf/"):
            self.proxy_jf(self.path); return   # keep the query string (static=true, maxHeight=...)
        if path.startswith("/artistinfo"):
            import urllib.parse as up
            name = parse_qs(urlparse(self.path).query).get("name", [""])[0]
            try:
                r = dz("/search/artist?q=" + up.quote(name))
                a = (r.get("data") or [{}])[0]
                rel = dz("/artist/%s/related" % a["id"]).get("data", [])[:12] if a.get("id") else []
                out = {"name": a.get("name", name), "image": a.get("picture_medium") or "",
                       "similar": [{"name": x["name"], "image": x.get("picture_medium") or ""} for x in rel]}
                self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers()
                self.wfile.write(json.dumps(out).encode())
            except Exception as e:
                self.send_response(500); self.end_headers(); self.wfile.write(str(e).encode())
            return
        if path.startswith("/searchcatalog"):
            import urllib.parse as up
            qq = parse_qs(urlparse(self.path).query).get("q", [""])[0]
            try:
                res = lidarr("GET", "/artist/lookup?term=" + up.quote(qq))
                out = [{"name": a.get("artistName") or a.get("name", "")} for a in res[:10]]
            except Exception:
                out = []
            self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers()
            self.wfile.write(json.dumps(out).encode())
            return
        if path.startswith("/playlists"):
            self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers()
            self.wfile.write(json.dumps(load_playlists()).encode()); return
        if path.startswith("/playlist"):
            name = parse_qs(urlparse(self.path).query).get("name", [""])[0]
            pls = load_playlists()
            self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers()
            self.wfile.write(json.dumps(pls.get(name, [])).encode()); return
        if path == "/music":   # music moved to its own app on :8091 (music-app/)
            host = (self.headers.get("Host") or "192.168.68.81").split(":")[0]
            self.send_response(302); self.send_header("Location", "http://%s:8091/" % host); self.end_headers(); return
        if path == "/music-old":
            songs, albums = get_music_library()
            page = (MUSIC_HTML.replace("__SONGS_JSON__", music_data_json(songs))
                              .replace("__COUNT__", str(len(songs)))
                              .replace("__DISCOVER__", music_html(get_music_recs())))
            self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8"); self.end_headers()
            self.wfile.write(page.encode("utf-8")); return
        genres, library, shows, recs, redl, redl_shows = get_data()
        mov = "".join(item_html(m["title"], m["year"], m["rating"], m["poster"], m["overview"],
                                m["genres"], m["vote"], True, 'movie', m["rid"] or 0, m["tmdb"] or "") for m in library[:60])
        sho = "".join(item_html(s["title"], s["year"], s["rating"], s["poster"], s["overview"],
                                s["genres"], 0, True, 'show', s["sid"] or 0, ("tv:%s" % s["tvdb"]) if s.get("tvdb") else "") for s in shows[:40])
        sug = "".join(item_html(s[1], s[2], s[3], "https://image.tmdb.org/t/p/w185%s" % s[6] if s[6] else "",
                                s[7], s[8], s[5], False, None, 0, s[4]) for s in recs)
        red = redl_html(redl + redl_shows)
        mus = music_html(get_music_recs())
        page = (HTML.replace("__GENRES__", ", ".join(genres))
                    .replace("__MOVIES__", mov).replace("__SHOWS__", sho).replace("__REDL__", red).replace("__MUSIC__", mus).replace("__ITEMS__", sug))
        self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8"); self.end_headers()
        self.wfile.write(page.encode("utf-8"))

    def do_POST(self):
        q = parse_qs(urlparse(self.path).query)
        if self.path.startswith("/rate"):
            tmdb_id = q.get("tmdb", [""])[0]
            v = int(q.get("v", ["0"])[0])
            if tmdb_id and tmdb_id != "0":
                ratings = load_ratings(); ratings[tmdb_id] = v; save_ratings(ratings)
            self.send_response(200); self.end_headers(); self.wfile.write(b"ok")
        elif self.path.startswith("/remove"):
            typ = q.get("type", [""])[0]
            rid = q.get("id", [""])[0]
            try:
                if typ == "movie":
                    radarr("DELETE", "/movie/%s?deleteFiles=true" % rid)
                elif typ == "show":
                    sonarr("DELETE", "/series/%s?deleteFiles=true" % rid)
                self.send_response(200); self.end_headers(); self.wfile.write(b"ok")
            except Exception as e:
                self.send_response(500); self.end_headers(); self.wfile.write(str(e).encode())
        elif self.path.startswith("/redownload"):
            typ = q.get("type", [""])[0]
            rid = q.get("id", [""])[0]
            try:
                if typ == "movie":
                    radarr("PUT", "/movie/editor", {"movieIds": [int(rid)], "monitored": True})
                    radarr("POST", "/command", {"name": "MoviesSearch", "movieIds": [int(rid)]})
                elif typ == "show":
                    sonarr("PUT", "/series/editor", {"seriesIds": [int(rid)], "monitored": True})
                    sonarr("POST", "/command", {"name": "SeriesSearch", "seriesId": int(rid)})
                self.send_response(200); self.end_headers(); self.wfile.write(b"ok")
            except Exception as e:
                self.send_response(500); self.end_headers(); self.wfile.write(str(e).encode())
        elif self.path.startswith("/addartist"):
            import urllib.parse as up
            name = q.get("name", [""])[0]
            try:
                lr = lidarr("GET", "/artist/lookup?term=" + up.quote(name))
                best = next((r for r in lr if r["artistName"].lower() == name.lower()), lr[0] if lr else None)
                if best:
                    o = dict(best)
                    o["rootFolderPath"] = "/data/music"; o["qualityProfileId"] = 3; o["metadataProfileId"] = 1
                    o["monitored"] = True; o["monitorNewItems"] = "all"
                    o["addOptions"] = {"monitor": "all", "searchForMissingAlbums": True}
                    lidarr("POST", "/artist", o)
                self.send_response(200); self.end_headers(); self.wfile.write(b"ok")
            except Exception as e:
                self.send_response(500); self.end_headers(); self.wfile.write(str(e).encode())
        elif self.path.startswith("/playlist/create"):
            name = q.get("name", [""])[0]
            pls = load_playlists()
            if name and name not in pls:
                pls[name] = []; save_playlists(pls)
            self.send_response(200); self.end_headers(); self.wfile.write(b"ok")
        elif self.path.startswith("/playlist/add"):
            name = q.get("name", [""])[0]
            pls = load_playlists()
            if name in pls:
                song = {"id": q.get("id", [""])[0], "title": q.get("title", [""])[0], "artist": q.get("artist", [""])[0],
                        "aid": q.get("aid", [""])[0], "album": q.get("album", [""])[0], "dur": int(q.get("dur", ["0"])[0])}
                if song["id"] and not any(s["id"] == song["id"] for s in pls[name]):
                    pls[name].append(song); save_playlists(pls)
            self.send_response(200); self.end_headers(); self.wfile.write(b"ok")
        elif self.path.startswith("/playlist/del"):
            name = q.get("name", [""])[0]
            pls = load_playlists()
            if name in pls:
                del pls[name]; save_playlists(pls)
            self.send_response(200); self.end_headers(); self.wfile.write(b"ok")
        elif self.path.startswith("/musicrate"):
            name = q.get("name", [""])[0]
            v = int(q.get("v", ["0"])[0])
            r = load_mratings(); r[name] = v; save_mratings(r)
            self.send_response(200); self.end_headers(); self.wfile.write(b"ok")

    def log_message(self, *a):
        pass

if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8090), Handler).serve_forever()
