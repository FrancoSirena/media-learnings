#!/usr/bin/env python3
"""Streamnico: recommendations + library rating + removal."""
import json, urllib.request, collections, os, re, zlib, struct
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

JF = os.environ.get("JELLYFIN_URL", "http://jellyfin:8096")
JF_KEY = os.environ.get("JELLYFIN_KEY", "<REDACTED_JELLYFIN_KEY>")
TMDB_TOKEN = os.environ.get("TMDB_TOKEN") or open(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".tmdb_token")).read().strip()
TMDB = "https://api.themoviedb.org/3"
RATINGS_FILE = os.environ.get("RATINGS_FILE", "/recs/ratings.json")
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

def jf(path):
    req = urllib.request.Request(JF + path, headers={"Authorization": 'MediaBrowser Token="%s"' % JF_KEY})
    return json.load(urllib.request.urlopen(req, timeout=60))

def tmdb(path):
    req = urllib.request.Request(TMDB + path, headers={"Authorization": "Bearer " + TMDB_TOKEN})
    return json.load(urllib.request.urlopen(req, timeout=60))

def arrkey(service):
    paths = {"radarr": "/radarr/config.xml", "sonarr": "/sonarr/config.xml"}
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

def load_ratings():
    try:
        return json.load(open(RATINGS_FILE))
    except Exception:
        return {}

def save_ratings(r):
    json.dump(r, open(RATINGS_FILE, "w"))

def get_data():
    ratings = load_ratings()
    movies = jf("/Items?IncludeItemTypes=Movie&Recursive=true&fields=Genres,CommunityRating,ProviderIds,Overview,ImageTags").get("Items", [])
    shows = jf("/Items?IncludeItemTypes=Series&Recursive=true&fields=Genres,CommunityRating,ProviderIds,Overview,ImageTags").get("Items", [])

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
        w = 1 + (m.get("UserData", {}).get("PlayCount") or 0)
        if r == 1: w += 3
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
        return {"title": m["Name"], "year": m.get("ProductionYear"), "rating": m.get("CommunityRating"),
                "tmdb": tid, "poster": poster, "overview": m.get("Overview") or "",
                "genres": m.get("Genres") or [], "vote": ratings.get(str(tid), 0) if tid else 0,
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

    candidates = {}
    have_tmdb = {int((m.get("ProviderIds") or {}).get("Tmdb")) for m in movies if (m.get("ProviderIds") or {}).get("Tmdb")}
    for gid in genre_ids[:5]:
        for page in (1, 2):
            d = tmdb("/discover/movie?with_genres=%d&sort_by=vote_average.desc&vote_count.gte=200&page=%d" % (gid, page))
            for r in d.get("results", []):
                rid = r["id"]
                if rid in have_tmdb or ratings.get(str(rid)) == -1:
                    continue
                candidates[rid] = r
    scored = []
    for rid, r in candidates.items():
        gids = set(r.get("genre_ids", []))
        overlap = len(gids & set(genre_ids))
        score = overlap * 2 + (r.get("vote_average") or 0) * 0.1
        if ratings.get(str(rid)) == 1: score += 5
        scored.append((round(score, 1), r["title"], (r.get("release_date") or "")[:4], r.get("vote_average"),
                       rid, ratings.get(str(rid), 0), r.get("poster_path"), r.get("overview") or "",
                       [REV_GENRE.get(g, "") for g in r.get("genre_ids", []) if g in REV_GENRE]))
    scored.sort(reverse=True)
    return top_genres, library, shows_list, scored[:25], redl, redl_shows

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
<div class="g">Top genres: __GENRES__</div>
<h2>📚 Movies — rate &amp; manage</h2>
__MOVIES__
<h2>📺 Shows</h2>
__SHOWS__
<h2>♻️ Re-download</h2>
__REDL__
<h2>✨ Suggested for you</h2>
__ITEMS__
<script>
async function rate(tmdb, v, btn){
  await fetch('/rate?tmdb='+tmdb+'&v='+v, {method:'POST'});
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
</script>
</body></html>"""

def item_html(title, year, rating, poster, overview, genres, vote, have, del_type, del_id):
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
    tid = del_id if del_type == 'movie' else 0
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
    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/manifest.json":
            self.send_response(200); self.send_header("Content-Type", "application/manifest+json"); self.end_headers()
            self.wfile.write(json.dumps(MANIFEST).encode()); return
        if path in ("/icon.png", "/apple-touch-icon.png"):
            self.send_response(200); self.send_header("Content-Type", "image/png"); self.end_headers()
            self.wfile.write(ICON); return
        genres, library, shows, recs, redl, redl_shows = get_data()
        mov = "".join(item_html(m["title"], m["year"], m["rating"], m["poster"], m["overview"],
                                m["genres"], m["vote"], True, 'movie', m["rid"] or 0) for m in library[:60])
        sho = "".join(item_html(s["title"], s["year"], s["rating"], s["poster"], s["overview"],
                                s["genres"], 0, True, 'show', s["sid"] or 0) for s in shows[:40])
        sug = "".join(item_html(s[1], s[2], s[3], "https://image.tmdb.org/t/p/w185%s" % s[6] if s[6] else "",
                                s[7], s[8], s[5], False, None, 0) for s in recs)
        red = redl_html(redl + redl_shows)
        page = (HTML.replace("__GENRES__", ", ".join(genres))
                    .replace("__MOVIES__", mov).replace("__SHOWS__", sho).replace("__REDL__", red).replace("__ITEMS__", sug))
        self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8"); self.end_headers()
        self.wfile.write(page.encode("utf-8"))

    def do_POST(self):
        q = parse_qs(urlparse(self.path).query)
        if self.path.startswith("/rate"):
            tmdb_id = q.get("tmdb", [""])[0]
            v = int(q.get("v", ["0"])[0])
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

    def log_message(self, *a):
        pass

if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8090), Handler).serve_forever()
