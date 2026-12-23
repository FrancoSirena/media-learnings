"""Build Jellyfin playlists from the Spotify taste snapshot + what is in the library.
Song choice per artist: Spotify top tracks first, then the artist's Deezer top songs, then studio-album tracks.
Usage: python3 make_playlists.py [--create]"""
import json, os, re, sys, time, unicodedata, urllib.request, urllib.parse, collections

LIB = os.environ.get("JFLIB", "/tmp/jflib.json")
DZ_CACHE = os.environ.get("DZ_CACHE", "/tmp/deezer_top_cache.json")
lib = json.load(open(LIB))
SP = json.load(open("/home/franco_sirena/streamnico/recs/spotify_history.json"))


def norm(s):
    s = unicodedata.normalize("NFKD", (s or "").lower()).encode("ascii", "ignore").decode()
    s = re.sub(r"\(.*?\)|\[.*?\]| - .*$", " ", s)          # "(Remastered)", " - Live", "[2009 Mix]"
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


ALIAS = {"ac dc": "ac dc", "acdc": "ac dc", "rodriguez": "rodriguez", "chico science nacao zumbi": "chico science",
         "neil young crazy horse": "neil young", "neil young promise of the real": "neil young",
         "gilberto gil gilberto gil": "gilberto gil", "secos molhados joao ricardo": "secos molhados",
         "secos molhados joao ricado": "secos molhados", "j j cale eric clapton": "j j cale",
         "eduardo falaschi": "edu falaschi"}


def akey(a):
    k = norm(a)
    return ALIAS.get(k, k)


LIVE = re.compile(r"\blive\b|ao vivo|en vivo|unplugged|acustico|demo\b|rehearsal|outtake|take \d|karaoke|instrumental|remix|\bmix\)|\bedit\b", re.I)
tracks = [t for t in lib["tracks"] if t["secs"] >= 60]
by_artist = collections.defaultdict(list)
for t in tracks:
    by_artist[akey(t["aa"] or t["artist"])].append(t)


def is_live(t):
    return bool(LIVE.search(t["name"] or "") or LIVE.search(t["album"] or ""))


def best_version(cands):
    # prefer studio, non-compilation-looking albums, then the oldest year
    return sorted(cands, key=lambda t: (is_live(t), bool(re.search(r"best|greatest|hits|collection|essential|anthology|gold", t["album"] or "", re.I)),
                                        t["year"] or 9999))[0]


def deezer_top(artist, n=15):
    try:
        q = urllib.parse.quote('artist:"%s"' % artist)
        s = json.load(urllib.request.urlopen("https://api.deezer.com/search/artist?q=" + urllib.parse.quote(artist), timeout=15))
        a = next((x for x in s.get("data", []) if akey(x["name"]) == akey(artist)), None)
        if not a:
            return []
        top = json.load(urllib.request.urlopen("https://api.deezer.com/artist/%d/top?limit=%d" % (a["id"], n), timeout=15))
        return [norm(x["title"]) for x in top.get("data", [])]
    except Exception:
        return []


sp_top = collections.defaultdict(list)          # artist -> [song titles] in Spotify rank order
for t in SP["tracks_long"]["items"]:
    sp_top[akey(t["artists"][0]["name"])].append(norm(t["name"]))
sp_rank = {}                                      # artist -> best Spotify position (short/medium/long)
for k in ("artists_short_term", "artists_medium_term", "artists_long_term"):
    for i, a in enumerate(SP[k]["items"]):
        sp_rank[akey(a["name"])] = min(sp_rank.get(akey(a["name"]), 99), i)

try:
    _dzc = json.load(open(DZ_CACHE))
except Exception:
    _dzc = {}
_dz = {k: v["top"] for k, v in _dzc.items() if time.time() - v["ts"] < 30 * 86400 and v["top"]}


def save_dz_cache():
    for k, v in _dz.items():
        if k not in _dzc or _dzc[k]["top"] != v:
            _dzc[k] = {"ts": time.time(), "top": v}
    json.dump(_dzc, open(DZ_CACHE, "w"), ensure_ascii=False)


def ranked_songs(artist_key, display):
    """All distinct songs of one artist, best first."""
    songs = collections.defaultdict(list)
    for t in by_artist.get(artist_key, []):
        songs[norm(t["name"])].append(t)
    if display not in _dz:
        _dz[display] = deezer_top(display)
    dz = _dz[display]
    sp = sp_top.get(artist_key, [])

    def score(title):
        v = best_version(songs[title])
        s = 0.0
        if title in sp:
            s += 100 - sp.index(title)
        if title in dz:
            s += 50 - dz.index(title) * 2
        s -= 30 if is_live(v) else 0
        return s
    order = sorted(songs, key=lambda title: -score(title))
    return [best_version(songs[t]) for t in order if not is_live(best_version(songs[t]))], dz


PLAYLISTS = [
    ("Spotify Favourites", None, 60),
    ("BR Metal", ["Sepultura", "Angra", "Viper", "Shaman", "Andre Matos", "Edu Falaschi", "Soulfly",
                  "Cavalera Conspiracy"], 50),
    ("Hard & Heavy", ["System Of A Down", "Rage Against The Machine", "AC/DC"], 35),
    ("Blues, Hard & Prog Rock", ["Led Zeppelin", "Jethro Tull", "Canned Heat", "Pink Floyd", "Wolfmother"], 45),
    ("Songwriters & Folk Rock", ["The Beatles", "Rodriguez", "Neil Young", "J.J. Cale"], 45),
    ("Tropicália", ["Os Mutantes", "Gilberto Gil", "Tom Zé", "Novos Baianos", "Jards Macalé"], 40),
    ("MPB", ["Milton Nascimento", "Belchior", "Chico Buarque", "João Bosco", "Sérgio Sampaio", "Erasmo Carlos"], 40),
    ("Samba & Samba Rock", ["Cartola", "Jorge Ben Jor", "Clube do Balanço", "Los Sebosos Postizos"], 35),
    ("Soul & Groove BR", ["Tim Maia", "Di Melo", "João Donato", "Guilherme Lamounier", "Criolo"], 35),
    ("Rock Psicodélico BR 70s", ["Secos & Molhados", "Arnaldo Baptista", "Casa Das Máquinas", "Ave Sangria",
                                 "Flaviola e o Bando do Sol", "Marconi Notaro"], 40),
    ("Manguebeat & Nordeste", ["Chico Science", "Nação Zumbi", "BaianaSystem", "Otto", "Cordel do Fogo Encantado",
                               "Alceu Valença"], 40),
    ("Alt, Punk & Indie", ["Green Day", "The Strokes", "Primal Scream", "Os Replicantes"], 40),
    ("Latin Grooves", ["Bad Bunny", "Francisco, el Hombre"], 30),
]


def interleave(per_artist, total):
    """Round-robin by artist weight (Spotify rank), no artist twice in a row."""
    pools = {a: list(s) for a, s in per_artist.items() if s}
    out = []
    while len(out) < total and pools:
        for a in sorted(pools, key=lambda a: sp_rank.get(a, 99)):
            if pools[a] and len(out) < total:
                if out and akey(out[-1]["aa"] or out[-1]["artist"]) == a and len(pools) > 1:
                    continue
                out.append(pools[a].pop(0))
        pools = {a: s for a, s in pools.items() if s}
    return out


def spread(lst):
    """Keep the order roughly, but never the same artist twice in a row when another is available."""
    pool, out = list(lst), []
    while pool:
        last = akey(out[-1]["aa"] or out[-1]["artist"]) if out else None
        i = next((j for j, t in enumerate(pool[:8]) if akey(t["aa"] or t["artist"]) != last), 0)
        out.append(pool.pop(i))
    return out


def build():
    result = {}
    # 1) Spotify favourites: per artist, their Spotify top tracks first, then their best songs; take turns, max 8 each
    per = collections.defaultdict(list); seen = set()
    for t in SP["tracks_long"]["items"]:
        k, title = akey(t["artists"][0]["name"]), norm(t["name"])
        c = [x for x in by_artist.get(k, []) if norm(x["name"]) == title]
        if c and (k, title) not in seen:
            seen.add((k, title)); per[k].append(best_version(c))
    for a, r in sorted(sp_rank.items(), key=lambda x: x[1]):
        if a in by_artist:
            disp = by_artist[a][0]["aa"] or by_artist[a][0]["artist"]
            songs, _ = ranked_songs(a, disp)
            per[a] += [x for x in songs if (a, norm(x["name"])) not in seen][:2 if a not in per else 1]
            per[a] = per[a][:8]
    fav = interleave(per, 60)
    result["Spotify Favourites"] = (fav, {})
    for name, artists, total in PLAYLISTS[1:]:
        per, info = {}, {}
        cap = max(4, round(total / max(1, len([a for a in artists if akey(a) in by_artist])) + 1))
        for a in artists:
            k = akey(a)
            if k not in by_artist:
                info[a] = "not in library"; continue
            songs, dz = ranked_songs(k, a)
            per[k] = songs[:cap]
            info[a] = "%d songs (deezer top matched: %d)" % (len(per[k]), sum(1 for s in per[k] if norm(s["name"]) in dz))
        result[name] = (interleave(per, total), info)
    return result


if __name__ == "__main__":
    res = build()
    for name, (lst, info) in res.items():
        mins = sum(t["secs"] for t in lst) // 60
        print("\n== %s: %d songs, %dh%02d" % (name, len(lst), mins // 60, mins % 60))
        for a, v in info.items():
            print("   [%s: %s]" % (a, v))
        for t in lst[:12]:
            print("   %s - %s  (%s %s)" % (t["aa"] or t["artist"], t["name"], t["album"], t["year"] or ""))
        if len(lst) > 12:
            print("   ...")
    json.dump({n: [t["id"] for t in l] for n, (l, _) in res.items()}, open("/tmp/playlists_plan.json", "w"))
