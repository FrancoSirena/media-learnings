"""Streamnico Music: a private, mobile-first music app.

Backend for static/ (vanilla JS). Plays the Jellyfin library, learns taste from
what is played and skipped here, suggests new music via Deezer (30 s previews)
and fetches single albums through Lidarr.

Runs in its own container (python:3.12-slim, stdlib only) on :8091.
State lives in /data (plays.jsonl, state.json, discover.json).
"""
import collections
import gzip
import json
import math
import os
import random
import re
import struct
import threading
import time
import traceback
import unicodedata
import urllib.parse as up
import urllib.error
import urllib.request
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

JF = os.environ.get("JELLYFIN_URL", "http://jellyfin:8096")
JF_TOKEN = os.environ.get("JELLYFIN_TOKEN", "")
LIDARR = os.environ.get("LIDARR_URL", "http://lidarr:8686/api/v1")
LIDARR_CFG = os.environ.get("LIDARR_CONFIG", "/lidarr/config.xml")
SPOTIFY_FILE = os.environ.get("SPOTIFY_HISTORY", "/recs/spotify_history.json")
OLD_RATINGS = "/recs/music_ratings.json"
OLD_PLAYLISTS = "/recs/playlists.json"
DATA = os.environ.get("DATA_DIR", "/data")
STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
PORT = int(os.environ.get("PORT", "8091"))
MUSIC_ROOT = "/data/music"          # Lidarr's root folder (its own view)
QUALITY_PROFILE = 3                 # Lidarr "Standard"
METADATA_PROFILE = 1                # Lidarr "Standard"

os.makedirs(DATA, exist_ok=True)
PLAYS = os.path.join(DATA, "plays.jsonl")
STATE = os.path.join(DATA, "state.json")
DISCOVER = os.path.join(DATA, "discover.json")
lock = threading.RLock()


def log(*a):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), *a, flush=True)


# ---------------------------------------------------------------- helpers
def norm(s):
    """Loose key for artist / album names: 'AC/DC' == 'AC-DC' == 'ac dc'."""
    s = unicodedata.normalize("NFKD", (s or "").lower().replace("&", " and "))
    s = "".join(c for c in s if not unicodedata.combining(c))    # Tábua == Tabua
    return re.sub(r"[^0-9a-z]+", "", s)


_EDITION = re.compile(r"\b(remaster(ed)?|deluxe|edition|expanded|anniversary|version|bonus|"
                      r"special|super|mono|stereo|mix|reissue|\d{4})\b")


def norm_album(s):
    s = (s or "").lower()
    s = re.sub(r"[\(\[].*?[\)\]]", " ", s)          # drop (Deluxe), [2009 Remaster]
    s = re.sub(r"\s-\s.*$", " ", s)                 # drop " - 2011 Remaster"
    s = re.sub(r"\b(cd|disc|disk)\s*\d+\b", " ", s)    # "This Was Cd2" == "This Was"
    s = _EDITION.sub(" ", s)
    return norm(s)


def norm_title(s):
    """Track titles: 'Locomotive Breath (2016 Remix)' == 'Locomotive Breath - Remastered'."""
    s = (s or "").lower()
    s = re.sub(r"[\(\[].*?[\)\]]", " ", s)
    s = re.sub(r"\s-\s.*$", " ", s)
    return norm(s)


def jf(path, method="GET", body=None):
    req = urllib.request.Request(JF + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": 'MediaBrowser Token="%s"' % JF_TOKEN,
                                          "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        raw = r.read()
    return json.loads(raw) if raw else None


_lkey = None


def lidarr(path, method="GET", body=None):
    global _lkey
    if not _lkey:
        _lkey = re.search(r"<ApiKey>(\w+)</ApiKey>", open(LIDARR_CFG).read()).group(1)
    req = urllib.request.Request(LIDARR + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"X-Api-Key": _lkey, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=90) as r:
        raw = r.read()
    return json.loads(raw) if raw else None


_dz_cache = {}
_dz_lock = threading.Lock()
_dz_last = [0.0]


def dz(path, ttl=86400):
    """Deezer public API (no account). Cached; paced to stay under 50 req / 5 s."""
    now = time.time()
    hit = _dz_cache.get(path)
    if hit and now - hit[0] < ttl:
        return hit[1]
    with _dz_lock:
        wait = 0.12 - (time.time() - _dz_last[0])
        if wait > 0:
            time.sleep(wait)
        _dz_last[0] = time.time()
    with urllib.request.urlopen("https://api.deezer.com" + path, timeout=20) as r:
        data = json.load(r)
    if isinstance(data, dict) and data.get("error"):
        raise RuntimeError("deezer: %s" % data["error"])
    _dz_cache[path] = (now, data)
    return data


def dz_artist(name):
    """Best Deezer match for an artist name, or None."""
    try:
        res = dz("/search/artist?q=" + up.quote(name)).get("data") or []
    except Exception:
        return None
    k = norm(name)
    for a in res[:10]:
        if norm(a["name"]) == k:
            return a
    return res[0] if res else None


# ---------------------------------------------------------------- state
def load_state():
    try:
        st = json.load(open(STATE))
    except Exception:
        st = {}
    st.setdefault("ratings", {})      # artist key -> {"name":..,"v":1|-1}
    st.setdefault("playlists", {})    # name -> [song ids]
    st.setdefault("wants", [])        # album requests
    if not st.get("migrated"):
        try:
            for n, v in json.load(open(OLD_RATINGS)).items():
                st["ratings"][norm(n)] = {"name": n, "v": v}
        except Exception:
            pass
        try:
            for n, songs in json.load(open(OLD_PLAYLISTS)).items():
                st["playlists"][n] = [s["id"] for s in songs if s.get("id")]
        except Exception:
            pass
        st["migrated"] = True
    return st


def save_state(st):
    tmp = STATE + ".tmp"
    json.dump(st, open(tmp, "w"), ensure_ascii=False, indent=1)
    os.replace(tmp, STATE)


state = load_state()
save_state(state)


def read_plays():
    out = []
    try:
        for line in open(PLAYS):
            try:
                out.append(json.loads(line))
            except Exception:
                pass
    except FileNotFoundError:
        pass
    return out


# ---------------------------------------------------------------- library
_lib = {"ts": 0, "data": None, "gz": None}
_uid = [None]


def user_id():
    if not _uid[0]:
        users = jf("/Users")
        _uid[0] = users[0]["Id"]
    return _uid[0]


def build_library():
    items = jf("/Users/%s/Items?IncludeItemTypes=Audio&Recursive=true&Limit=20000"
               "&Fields=Genres,DateCreated,ProductionYear,ParentIndexNumber,MediaSources"
               "&EnableUserData=true" % user_id())["Items"]
    # canonical artist display name = most frequent spelling per key
    spell = collections.defaultdict(collections.Counter)
    for s in items:
        a = s.get("AlbumArtist") or (s.get("Artists") or ["Unknown"])[0]
        spell[norm(a)][a] += 1
    songs, albums = [], {}
    for s in items:
        a_raw = s.get("AlbumArtist") or (s.get("Artists") or ["Unknown"])[0]
        ak = norm(a_raw)
        artist = spell[ak].most_common(1)[0][0]
        album = s.get("Album") or "Singles"
        alk = ak + "|" + norm_album(album) if norm_album(album) else ak + "|" + norm(album)
        img = s["Id"] if (s.get("ImageTags") or {}).get("Primary") else (
            s.get("AlbumId") if s.get("AlbumPrimaryImageTag") else "")
        ud = s.get("UserData") or {}
        ms = (s.get("MediaSources") or [{}])[0]
        ast = [x for x in ms.get("MediaStreams") or [] if x.get("Type") == "Audio"]
        _fmt[s["Id"]] = ((ms.get("Container") or "").lower(), ((ast[0].get("Codec") if ast else "") or "").lower())
        song = {
            "id": s["Id"], "t": s.get("Name") or "", "a": artist, "ak": ak,
            "fa": ", ".join(s.get("Artists") or []) or artist,
            "al": album, "alk": alk, "img": img,
            "d": int((s.get("RunTimeTicks") or 0) / 1e7),
            "g": (s.get("Genres") or [""])[0],
            "n": s.get("IndexNumber") or 0, "disc": s.get("ParentIndexNumber") or 1,
            "y": s.get("ProductionYear") or 0,
            "added": (s.get("DateCreated") or "")[:19],
            "jfp": ud.get("PlayCount") or 0,
        }
        songs.append(song)
        al = albums.setdefault(alk, {"k": alk, "t": album, "a": artist, "ak": ak, "y": song["y"],
                                     "img": img, "n": 0, "added": song["added"], "_names": collections.Counter()})
        al["n"] += 1
        al["_names"][album] += 1
        al["added"] = max(al["added"], song["added"])
        if not al["img"] and img:
            al["img"] = img
        if song["y"] and (not al["y"] or song["y"] < al["y"]):
            al["y"] = song["y"]
    for al in albums.values():
        t = al.pop("_names").most_common(1)[0][0]
        al["t"] = re.sub(r"\s*[\(\[]?\b(cd|disc|disk)\s*\d+\b[\)\]]?\s*$", "", t, flags=re.I) or t
    for al in albums.values():                         # no artwork in Jellyfin: Deezer's cover
        if not al["img"]:
            al["img"] = "dz:" + up.quote(al["a"] + "|" + al["t"])
    for sg in songs:                                   # no own image: use the album's cover
        if not sg["img"]:
            sg["img"] = albums[sg["alk"]]["img"]
        sg["al"] = albums[sg["alk"]]["t"]
    data = {"songs": songs, "albums": sorted(albums.values(), key=lambda x: x["added"], reverse=True),
            "ts": int(time.time())}
    return data


def library(force=False):
    with lock:
        if force or not _lib["data"] or time.time() - _lib["ts"] > 300:
            d = build_library()
            _lib.update(ts=time.time(), data=d,
                        gz=gzip.compress(json.dumps(d, ensure_ascii=False, separators=(",", ":")).encode()))
        return _lib["data"]


def lib_index():
    d = library()
    by_id = {s["id"]: s for s in d["songs"]}
    by_artist = collections.defaultdict(list)
    for s in d["songs"]:
        by_artist[s["ak"]].append(s)
    return d, by_id, by_artist


# ---------------------------------------------------------------- taste
HALF_LIFE_DAYS = 45.0


def taste():
    """Artist scores. Plays here (and skips) dominate over time; the frozen Spotify
    snapshot is a starting point that fades out."""
    d, by_id, by_artist = lib_index()
    names = {}
    score = collections.Counter()
    now = time.time()
    # 1) Spotify snapshot, fading with a 90-day half-life from when it was taken
    try:
        sp = json.load(open(SPOTIFY_FILE))
        snap_age = (now - os.path.getmtime(SPOTIFY_FILE)) / 86400
        fade = 0.5 ** (snap_age / 90)
        for key, w in (("artists_short_term", 6), ("artists_medium_term", 4), ("artists_long_term", 3)):
            items = (sp.get(key) or {}).get("items", [])
            for i, a in enumerate(items):
                k = norm(a["name"]); names.setdefault(k, a["name"])
                score[k] += w * (1 - i / max(len(items), 1)) * fade
        for key in ("tracks_long", "tracks_long_term", "tracks_medium_term", "tracks_short_term"):
            for t in (sp.get(key) or {}).get("items", []):
                for a in t.get("artists", [])[:1]:
                    k = norm(a["name"]); names.setdefault(k, a["name"])
                    score[k] += 0.4 * fade
    except Exception:
        pass
    # 2) Plays in this app: full listen +1, skip in the first 30 s -0.6, decayed
    for p in read_plays():
        s = by_id.get(p.get("id"))
        k = s["ak"] if s else norm(p.get("a", ""))
        if not k:
            continue
        names.setdefault(k, s["a"] if s else p.get("a"))
        age = (now - p.get("ts", now)) / 86400
        w = 0.5 ** (age / HALF_LIFE_DAYS)
        secs, dur = p.get("secs", 0), p.get("dur", 0) or 1
        if secs < 30 and secs < dur * 0.5:
            score[k] -= 0.6 * w
        else:
            score[k] += min(1.0, secs / dur + 0.2) * w
    # 3) Plays from other Jellyfin clients (Finamp etc.): only the part this app didn't log
    mine = collections.Counter(p.get("id") for p in read_plays() if p.get("secs", 0) >= 30)
    for s in d["songs"]:
        extra = s["jfp"] - mine.get(s["id"], 0)
        if extra > 0:
            score[s["ak"]] += 0.5 * extra; names.setdefault(s["ak"], s["a"])
    # 4) Thumbs
    for k, r in state["ratings"].items():
        names.setdefault(k, r["name"])
        score[k] += 8 if r["v"] > 0 else -100
    return score, names


# ---------------------------------------------------------------- discover
_disc = {"ts": 0, "data": None, "running": False, "plays_at": 0}


def lib_album_keys(by_artist):
    return {s["ak"] + "|" + norm_album(s["al"]) for v in by_artist.values() for s in v}


def suggest_artist_card(a, because):
    """A Deezer artist + its most popular track (with preview) + that track's album."""
    top = (dz("/artist/%d/top?limit=3" % a["id"]).get("data") or [])
    t = top[0] if top else None
    card = {"name": a["name"], "dz": a["id"], "pic": a.get("picture_big") or a.get("picture_medium") or "",
            "because": because, "fans": a.get("nb_fan", 0)}
    if t:
        card["track"] = {"dz": t["id"], "t": t["title_short"] or t["title"], "d": t.get("duration", 30)}
        card["album"] = {"dz": t["album"]["id"], "t": t["album"]["title"],
                         "cover": t["album"].get("cover_big") or t["album"].get("cover_medium") or ""}
    return card


def compute_discover():
    t0 = time.time()
    d, by_id, by_artist = lib_index()
    score, names = taste()
    have = set(by_artist)
    try:
        for a in lidarr("/artist"):
            have.add(norm(a["artistName"]))
    except Exception:
        pass
    disliked = {k for k, r in state["ratings"].items() if r["v"] < 0}
    seeds = [k for k, v in score.most_common(40) if v > 0][:12]
    liked = {k for k, r in state["ratings"].items() if r["v"] > 0}
    rows, seen = [], set(have) | disliked | liked | set(seeds)
    related_of = {}
    cross = collections.Counter()
    cross_src = collections.defaultdict(list)
    cross_obj = {}
    for k in seeds:
        a = dz_artist(names[k])
        if not a:
            continue
        try:
            rel = dz("/artist/%d/related?limit=20" % a["id"]).get("data") or []
        except Exception:
            rel = []
        related_of[k] = rel
        for r in rel:
            rk = norm(r["name"])
            if rk in seen:
                continue
            cross[rk] += score[k]
            if names[k] not in cross_src[rk]:
                cross_src[rk].append(names[k])
            cross_obj[rk] = r
    # Row 1: artists that several of your favourites point to
    picks = [rk for rk, _ in cross.most_common() if len(cross_src[rk]) >= 2][:12]
    if picks:
        cards = []
        for rk in picks:
            try:
                cards.append(suggest_artist_card(cross_obj[rk], cross_src[rk][:3]))
            except Exception:
                pass
        rows.append({"id": "mix", "title": "Made for you", "sub": "Artists several of your favourites point to",
                     "kind": "artists", "items": cards})
        seen |= set(picks)
    # Rows 2..6: because you listen to <seed>
    for k in seeds[:6]:
        cards = []
        for r in related_of.get(k, []):
            rk = norm(r["name"])
            if rk in seen:
                continue
            try:
                cards.append(suggest_artist_card(r, [names[k]]))
            except Exception:
                continue
            seen.add(rk)
            if len(cards) >= 8:
                break
        if cards:
            rows.append({"id": "because-" + k, "title": "Because you like " + names[k], "kind": "artists",
                         "items": cards})
    # Row: albums you are missing from artists you already love
    lib_albums = lib_album_keys(by_artist)
    wanted = {w["ak"] + "|" + norm_album(w["album"]) for w in state["wants"]}
    missing = []
    for k in seeds[:10]:
        if k in disliked:
            continue
        a = dz_artist(names[k])
        if not a:
            continue
        try:
            als = dz("/artist/%d/albums?limit=100" % a["id"]).get("data") or []
        except Exception:
            continue
        cands = [x for x in als if x.get("record_type") == "album"
                 and not re.search(r"\blive\b|greatest|best of|collection|anthology|karaoke", x["title"], re.I)
                 and k + "|" + norm_album(x["title"]) not in lib_albums
                 and k + "|" + norm_album(x["title"]) not in wanted]
        cands.sort(key=lambda x: -(x.get("fans") or 0))
        for x in cands[:(2 if k in by_artist else 3)]:
            missing.append({"name": names[k], "dz": x["id"], "t": x["title"], "y": (x.get("release_date") or "")[:4],
                            "cover": x.get("cover_big") or x.get("cover_medium") or "", "fans": x.get("fans", 0)})
    if missing:
        missing.sort(key=lambda m: -score.get(norm(m["name"]), 0))
        rows.append({"id": "missing", "title": "Albums from artists you love", "sub": "Their most-loved albums you don't have yet",
                     "kind": "albums", "items": missing[:16]})
    # Library radio map: related artists you already own (for "artist radio")
    radio = {}
    for k in list(by_artist)[:200]:
        rel = related_of.get(k)
        if rel is None:
            a = dz_artist(by_artist[k][0]["a"])
            try:
                rel = (dz("/artist/%d/related?limit=40" % a["id"]).get("data") or []) if a else []
            except Exception:
                rel = []
        radio[k] = [norm(r["name"]) for r in rel if norm(r["name"]) in by_artist and norm(r["name"]) != k]
    for k, rel in list(radio.items()):
        for r in rel:
            if k not in radio.setdefault(r, []):
                radio[r].append(k)
    out = {"ts": int(time.time()), "rows": rows, "radio": radio,
           "top": [{"k": k, "name": names[k], "score": round(score[k], 2)} for k in seeds]}
    tmp = DISCOVER + ".tmp"
    json.dump(out, open(tmp, "w"), ensure_ascii=False)
    os.replace(tmp, DISCOVER)
    log("discover: %d rows in %.0fs, seeds=%s" % (len(rows), time.time() - t0, [names[k] for k in seeds[:6]]))
    return out


def discover(kick=False):
    if _disc["data"] is None:
        try:
            _disc["data"] = json.load(open(DISCOVER))
            _disc["ts"] = _disc["data"].get("ts", 0)
        except Exception:
            pass
    stale = time.time() - _disc["ts"] > 6 * 3600
    n_plays = sum(1 for _ in open(PLAYS)) if os.path.exists(PLAYS) else 0
    if (kick or stale or _disc["data"] is None or n_plays - _disc["plays_at"] >= 25) and not _disc["running"]:
        _disc["running"] = True

        def run():
            try:
                _disc["data"] = compute_discover(); _disc["ts"] = time.time(); _disc["plays_at"] = n_plays
            except Exception:
                log("discover failed:", traceback.format_exc())
            finally:
                _disc["running"] = False
        threading.Thread(target=run, daemon=True).start()
    return _disc["data"] or {"rows": [], "radio": {}, "top": [], "pending": True}


# ---------------------------------------------------------------- album requests (Lidarr)
def find_lidarr_artist(name):
    k = norm(name)
    for a in lidarr("/artist"):
        if norm(a["artistName"]) == k:
            return a
    return None


def add_lidarr_artist(name):
    res = lidarr("/artist/lookup?term=" + up.quote(name)) or []
    best = next((r for r in res if norm(r["artistName"]) == norm(name)), None)
    if not best:
        return None
    o = dict(best)
    o.update(rootFolderPath=MUSIC_ROOT, qualityProfileId=QUALITY_PROFILE, metadataProfileId=METADATA_PROFILE,
             monitored=True, monitorNewItems="none",
             addOptions={"monitor": "none", "searchForMissingAlbums": False})
    return lidarr("/artist", "POST", o)


REQ_PROFILE_NAME = "Requests (everything)"   # Lidarr metadata profile: albums + EPs, incl. compilations/live/soundtracks
_req_profile = [None]


def req_profile_id():
    if _req_profile[0] is None:
        try:
            _req_profile[0] = next((p["id"] for p in lidarr("/metadataprofile") if p["name"] == REQ_PROFILE_NAME),
                                   METADATA_PROFILE)
        except Exception:
            return METADATA_PROFILE
    return _req_profile[0]


def live_mismatch(x, w):
    """A live album (MusicBrainz secondary type Live) for a request that isn't for a live album.
    Live albums often share the studio album's title or songs; never match one by accident."""
    sec = [(t.get("name") if isinstance(t, dict) else t) or "" for t in (x.get("secondaryTypes") or [])]
    return any(t.lower() == "live" for t in sec) and not LIVE_RX.search(w["album"])


def names_match(w_name, a_name):
    """Same artist name (raw names), allowing containment ("Chico Science" / "Chico Science & Nação Zumbi") and short
    forms word by word ("Edu Falaschi" / "Eduardo Falaschi"): same word count, each word a prefix of the other, one equal."""
    wa, an = norm(w_name), norm(a_name)
    if not wa or not an:
        return False
    if wa == an or (len(wa) >= 4 and (wa in an or an in wa)):
        return True
    words = lambda n: re.findall(r"[0-9a-z]+", "".join(c for c in unicodedata.normalize("NFKD", n.lower()) if not unicodedata.combining(c)))
    x, y = words(w_name), words(a_name)
    return (len(x) == len(y) > 1 and all(len(min(p, q, key=len)) >= 3 and (p.startswith(q) or q.startswith(p)) for p, q in zip(x, y))
            and any(p == q for p, q in zip(x, y)))


def album_candidates(w):
    """Ask Lidarr (MusicBrainz) which release this request means. The artist comes from the album,
    so 'Rodriguez - Cold Fact' finds Sixto Rodriguez (not another Rodriguez) and
    'Chico Science - Da Lama ao Caos' finds 'Chico Science & Nação Zumbi'."""
    target, wa = norm_album(w["album"]), norm(w["artist"])
    out, seen = [], set()
    for term in ("%s %s" % (w["artist"], w["album"]), w["album"]):
        try:
            res = lidarr("/album/lookup?term=" + up.quote(term)) or []
        except Exception:
            res = []
        for r in res:
            an = norm((r.get("artist") or {}).get("artistName"))
            if not an or norm_album(r.get("title")) != target or live_mismatch(r, w):
                continue
            if not names_match(w["artist"], (r.get("artist") or {}).get("artistName")):
                continue
            if r["foreignAlbumId"] not in seen:
                seen.add(r["foreignAlbumId"]); out.append(r)
        if out:
            break
    out.sort(key=lambda r: (norm(r["artist"]["artistName"]) != wa, r.get("albumType") != "Album",
                            bool(r.get("secondaryTypes"))))
    return out


def add_lidarr_artist_mb(fid):
    res = lidarr("/artist/lookup?term=" + up.quote("lidarr:" + fid)) or []
    if not res:
        return None
    o = dict(res[0])
    o.update(rootFolderPath=MUSIC_ROOT, qualityProfileId=QUALITY_PROFILE, metadataProfileId=req_profile_id(),
             monitored=True, monitorNewItems="none",
             addOptions={"monitor": "none", "searchForMissingAlbums": False})
    try:
        return lidarr("/artist", "POST", o)
    except urllib.error.HTTPError:
        # another artist with the same name already owns the folder: use "Name (disambiguation)"
        o["path"] = "%s/%s (%s)" % (MUSIC_ROOT, re.sub(r'[\\/:*?"<>|]', " ", o["artistName"]).strip(),
                                    re.sub(r'[\\/:*?"<>|]', " ", o.get("disambiguation") or fid[:8]).strip()[:60])
        o.pop("rootFolderPath", None)
        return lidarr("/artist", "POST", o)


def resolve_artist(w):
    """The Lidarr artist for a request (added if needed). Returns (artist, just_added)."""
    if w.get("lidarr_artist"):
        try:
            return lidarr("/artist/%d" % w["lidarr_artist"]), False
        except urllib.error.HTTPError:
            w.pop("lidarr_artist", None)
    arts = lidarr("/artist") or []
    cands = album_candidates(w)
    a, added = None, False
    for c in cands:
        a = next((x for x in arts if x["foreignArtistId"] == c["artist"]["foreignArtistId"]), None)
        if a:
            break
    if not a and cands:
        a, added = add_lidarr_artist_mb(cands[0]["artist"]["foreignArtistId"]), True
    if not a and not cands:
        a = find_lidarr_artist(w["artist"])
        if not a:
            a, added = add_lidarr_artist(w["artist"]), True
    if a:
        w["lidarr_artist"] = a["id"]
        if cands:
            w["mb_album"] = cands[0]["foreignAlbumId"]
    return a, added


def dz_tracks(w):
    """Track titles of the requested album on Deezer (the request comes from there)."""
    if not w.get("dz"):
        return []
    try:
        return [t.get("title") for t in ((dz("/album/%d" % int(w["dz"])) or {}).get("tracks") or {}).get("data", [])]
    except Exception:
        return []


def lidarr_tracks(album_id):
    try:
        return [t.get("title") for t in (lidarr("/track?albumId=%d" % album_id) or [])]
    except Exception:
        return []


def track_overlap(a, b):
    """Share of songs two track lists have in common (0..1), against the longer list."""
    A = {norm_title(t) for t in a if t}
    B = {norm_title(t) for t in b if t}
    return len(A & B) / max(len(A), len(B)) if A and B else 0.0


def pick_album(albums, w):
    albums = [x for x in albums if not live_mismatch(x, w)]
    if w.get("mb_album"):       # the exact release (from the lookup or the AI match), whatever its title
        m = next((x for x in albums if x.get("foreignAlbumId") == w["mb_album"]), None)
        if m:
            return m, True
    target = norm_album(w["album"])
    rank = lambda x: (x.get("foreignAlbumId") != w.get("mb_album"), x.get("albumType") != "Album",
                      bool(x.get("secondaryTypes")))
    exact = sorted((x for x in albums if norm_album(x["title"]) == target), key=rank)
    if exact:
        return exact[0], True
    loose = sorted((x for x in albums if target and (target in norm_album(x["title"]) or norm_album(x["title"]) in target)
                    and len(norm_album(x["title"])) > 3), key=rank)
    return (loose[0] if loose else None), False


def queue_blocks_soulseek(w, match, q):
    """True while Lidarr still has a live torrent for this album. A download Lidarr couldn't import,
    or a torrent stuck with no progress for 3 h, is tried once by hand and otherwise removed
    (and blocklisted) so the request moves on to Soulseek instead of waiting forever."""
    live = False
    for r in [r for r in q if r.get("albumId") == match["id"]]:
        state_ = r.get("trackedDownloadState") or ""
        age = time.time() - _iso_ts(r.get("added"))
        dead = state_ in ("importFailed", "importBlocked", "failed", "failedPending") or \
            (r.get("status") == "warning" and age > 3 * 3600 and (r.get("sizeleft") or 0) > 0)
        if not dead:
            live = True
            continue
        if state_ in ("importFailed", "importBlocked") and r.get("outputPath") and r["id"] not in w.get("mi_tried", []):
            w.setdefault("mi_tried", []).append(r["id"])
            n, total = lidarr_manual_import(r["outputPath"], match["id"])
            log("torrent import retry %s - %s: %d/%d files matched" % (w["artist"], w["album"], n, total))
            if n:
                w["note"] = "Downloaded, adding to your library"
                live = True
                continue
        why = "; ".join(m for s in r.get("statusMessages", []) for m in s.get("messages", []))[:120] or r.get("status")
        try:
            lidarr("/queue/%d?removeFromClient=true&blocklist=true" % r["id"], "DELETE")
            log("removed stuck torrent for %s - %s (%s): %s" % (w["artist"], w["album"], state_, why))
        except Exception as e:
            log("couldn't remove queue item %s: %s" % (r["id"], e))
            live = True
    return live


def sweep_widened():
    """For 30 min after widening a followed artist: un-monitor every album the wider profile added,
    except ones a request is using. Returns True if state changed."""
    wa = state.get("widened_artists") or {}
    if not wa:
        return False
    keep = {w.get("lidarr_album") for w in state["wants"]}
    for aid, info in list(wa.items()):
        try:
            albums = lidarr("/album?artistId=%s" % aid) or []
            new = [x["id"] for x in albums if x["id"] not in info["pre"] and x.get("monitored") and x["id"] not in keep]
            if new:
                lidarr("/album/monitor", "PUT", {"albumIds": new, "monitored": False})
                log("widened artist %s: un-monitored %d newly listed albums" % (aid, len(new)))
        except Exception as e:
            log("sweep widened %s: %s" % (aid, e))
            continue
        if time.time() - info["ts"] > 1800:
            wa.pop(aid)
    return True


def _iso_ts(s):
    try:
        import datetime
        return datetime.datetime.fromisoformat((s or "").replace("Z", "+00:00")).timestamp()
    except Exception:
        return time.time()


_rescan_pending = [False]
_watch = {"ts": 0, "on": False}


def someone_watching():
    """True while any Jellyfin client plays a video (not paused for >10 min). Disk-heavy work waits:
    the media disk is a USB SMR drive, and imports + rescans during playback made the TV stall."""
    if time.time() - _watch["ts"] < 30:
        return _watch["on"]
    on = False
    try:
        for s in jf("/Sessions?ActiveWithinSeconds=900"):
            n = s.get("NowPlayingItem") or {}
            if n.get("MediaType") == "Video" or n.get("Type") in ("Movie", "Episode"):
                on = True
    except Exception:
        on = False
    _watch.update(ts=time.time(), on=on)
    return on


def music_rescan():
    try:
        for v in jf("/Library/VirtualFolders"):
            if v.get("CollectionType") == "music":
                jf("/Items/%s/Refresh?Recursive=true&MetadataRefreshMode=Default&ImageRefreshMode=Default" % v["ItemId"], "POST")
        _rescan_pending[0] = False
        log("asked Jellyfin to rescan the music library")
    except Exception as e:
        log("music rescan failed: %s" % e)


def process_wants():
    """Move each album request forward: artist in Lidarr -> album matched ->
    monitored + searched -> downloaded. Only that album, never the discography."""
    changed = sweep_widened()
    for w in state["wants"]:
        if w["status"] in ("done", "not_found", "check"):
            continue
        try:
            had = w.get("lidarr_artist")
            a, added = resolve_artist(w)
            if not a:
                w.update(status="not_found", note="Lidarr has no artist called %s" % w["artist"]); changed = True
                continue
            if added:
                w.update(status="adding_artist", since=time.time()); changed = True
                continue
            changed |= not had
            albums = lidarr("/album?artistId=%d" % a["id"]) or []
            match, exact = pick_album(albums, w)
            if not exact and not w.get("loose_ok"):
                waited = time.time() - w.get("since", w["ts"])
                if waited < 900:
                    continue        # Lidarr still loading the artist's albums
                if a.get("metadataProfileId") != req_profile_id() and not w.get("widened"):
                    # let Lidarr list EPs, compilations, live albums, soundtracks too. For artists you follow
                    # (monitorNewItems=all) the albums this adds are un-monitored again by sweep_widened(),
                    # so it never grabs their whole back catalogue.
                    if a.get("monitorNewItems") != "none":
                        state.setdefault("widened_artists", {})[str(a["id"])] = {
                            "ts": time.time(), "pre": [x["id"] for x in albums]}
                    a["metadataProfileId"] = req_profile_id()
                    lidarr("/artist/%d" % a["id"], "PUT", a)
                    lidarr("/command", "POST", {"name": "RefreshArtist", "artistId": a["id"]})
                    for o in state["wants"]:     # every request for this artist waits for the refresh
                        if o.get("lidarr_artist") == a["id"] and o["status"] not in ("done",):
                            o.update(widened=True, since=time.time())
                    changed = True
                    log("want %s - %s: widened %s to all release types" % (w["artist"], w["album"], a["artistName"]))
                    continue
                if not albums and not w.get("refreshed"):
                    lidarr("/command", "POST", {"name": "RefreshArtist", "artistId": a["id"]})
                    w.update(refreshed=True, since=time.time()); changed = True
                    continue
                answered = False
                if not w.get("tl_tried"):
                    # deterministic: the album whose songs match the requested album's songs on Deezer
                    w["tl_tried"] = time.time(); changed = True
                    dzt = dz_tracks(w)
                    studio = [x for x in albums if not live_mismatch(x, w)]
                    if dzt and studio:
                        ov, best_al = max(((track_overlap(dzt, lidarr_tracks(x["id"])), x) for x in studio),
                                          key=lambda t: t[0])
                        if ov >= 0.6:
                            w.update(mb_album=best_al["foreignAlbumId"],
                                     note="Matched by track list: %s (%d%%)" % (best_al["title"], ov * 100))
                            log("want %s - %s: track list matches %s (%d%%)" % (w["artist"], w["album"], best_al["title"], ov * 100))
                            continue
                if not w.get("ai_album_tried"):
                    # last resort: DeepSeek picks among real MusicBrainz candidates (or says none fits)
                    w["ai_album_tried"] = time.time(); changed = True
                    c, answered = ai_album_match(w, albums, a)
                    if c:
                        tgt = next((x for x in lidarr("/artist") or [] if x["foreignArtistId"] == c["afid"]), None) \
                            or add_lidarr_artist_mb(c["afid"])
                        if tgt:
                            w.update(mb_album=c["fid"], lidarr_artist=tgt["id"], since=time.time(), ai_verify=True,
                                     note="Matched by AI: %s - %s" % (c["artist"], c["title"]))
                            w.pop("widened", None)
                            continue
                if match and not answered:
                    w["loose_ok"] = True        # no AI verdict: keep the rule-based near match
                else:
                    w.update(status="not_found", note="Lidarr doesn't list this album" if albums
                             else "Lidarr has no albums for %s" % a["artistName"]); changed = True
                    continue
            if w.get("ai_verify"):
                dzt = dz_tracks(w)
                ov = track_overlap(dzt, lidarr_tracks(match["id"])) if dzt else None
                w.pop("ai_verify"); changed = True
                if ov is not None and ov < 0.5:
                    log("want %s - %s: AI pick %s rejected, track lists %d%% alike" % (w["artist"], w["album"], match["title"], ov * 100))
                    w.pop("mb_album", None)
                    w.update(status="not_found", note="AI suggested %s, but its songs don't match (%d%%)" % (match["title"], ov * 100))
                    continue
                log("want %s - %s: AI pick %s confirmed (track lists %s alike)" % (
                    w["artist"], w["album"], match["title"], "%d%%" % (ov * 100) if ov is not None else "n/a"))
            st = match.get("statistics") or {}
            if st.get("trackFileCount", 0) and st.get("percentOfTracks", 0) >= 90:
                if w["status"] != "done":
                    w.update(status="done", done_ts=time.time()); changed = True
                    _rescan_pending[0] = True      # music library only, and only when nobody is watching
                continue
            # every 12 h, while no Soulseek download is running, ask the torrent indexers again (falls through
            # to the AlbumSearch below); before 2026-12-24 the Soulseek branch always won and it searched once only
            retorrent = (w["status"] == "searching" and not w.get("slsk") and w.get("searched")
                         and time.time() - w["searched"] > 12 * 3600)
            if w["status"] in ("searching", "downloading") and w.get("searched") and time.time() - w["searched"] > 900 \
                    and not retorrent:
                if someone_watching():
                    continue    # no Soulseek downloads/imports while a video plays
                try:
                    q = lidarr("/queue?pageSize=200").get("records", [])
                    tries = len(w.get("mi_tried", []))
                    if w.get("slsk") or not queue_blocks_soulseek(w, match, q):
                        changed |= slsk_step(w, match)
                    changed |= len(w.get("mi_tried", [])) != tries
                except Exception as e:
                    log("slsk %s - %s: %s" % (w["artist"], w["album"], e))
                continue
            if w["status"] != "searching" or time.time() - w.get("searched", 0) > 12 * 3600:
                if not match.get("monitored"):
                    lidarr("/album/monitor", "PUT", {"albumIds": [match["id"]], "monitored": True})
                lidarr("/command", "POST", {"name": "AlbumSearch", "albumIds": [match["id"]]})
                if retorrent:
                    log("want %s - %s: asking the torrent indexers again" % (w["artist"], w["album"]))
                w.update(status="searching", searched=time.time(), lidarr_album=match["id"],
                         lidarr_title=match["title"]); changed = True
        except Exception as e:
            log("want %s - %s: %s" % (w["artist"], w["album"], e))
    # attach live download progress
    try:
        q = lidarr("/queue?pageSize=100&includeAlbum=true").get("records", [])
        prog = {r.get("albumId"): r for r in q}
        for w in state["wants"]:
            if w.get("slsk"):
                continue
            r = prog.get(w.get("lidarr_album"))
            pct = None
            if r and r.get("size"):
                pct = int(100 * (1 - (r.get("sizeleft") or 0) / r["size"]))
            if w.get("progress") != pct:
                w["progress"] = pct; changed = True
    except Exception:
        pass
    if changed:
        with lock:
            save_state(state)


# ---------------------------------------------------------------- Soulseek (slskd) fallback
SLSKD = os.environ.get("SLSKD_URL", "http://gluetun:5030/api/v0")

# ---------------------------------------------------------------- casting (cast/caster.py sidecar)
CAST = os.environ.get("CAST_URL", "http://host.docker.internal:8094")
try:
    CAST_TOKEN = open("/secrets/cast_token").read().strip()
except OSError:
    CAST_TOKEN = ""
_fmt = {}     # song id -> (container, codec), filled by build_library


def cast_call(path, body=None):
    if not CAST_TOKEN:
        raise RuntimeError("Casting isn't set up")
    req = urllib.request.Request(CAST + path, json.dumps(body).encode() if body is not None else None,
                                 {"X-Cast-Token": CAST_TOKEN, "Content-Type": "application/json"})
    try:
        return json.load(urllib.request.urlopen(req, timeout=30))
    except urllib.error.HTTPError as e:
        try: msg = json.load(e).get("error")
        except Exception: msg = str(e)
        raise RuntimeError(msg)


def cast_items(ids):
    _, by_id, _ = lib_index()
    out = []
    for i in ids:
        s = by_id.get(i)
        if not s:
            continue
        cont, codec = _fmt.get(i, ("mp3", "mp3"))
        if codec in ("mp3", "flac", "aac", "vorbis", "opus"):
            path, ctype = "/stream/" + i, {"mp3": "audio/mpeg", "flac": "audio/flac", "aac": "audio/mp4",
                                           "vorbis": "audio/ogg", "opus": "audio/ogg"}[codec]
        else:   # ALAC and anything else Cast can't decode: Jellyfin makes an MP3
            path, ctype = "/stream/" + i + "?mp3=1", "audio/mpeg"
        img = s.get("img") or ""
        out.append({"id": i, "path": path, "ctype": ctype, "title": s["t"], "artist": s.get("fa") or s["a"],
                    "album": s["al"], "img": ("/dzcover?q=" + img[3:]) if img.startswith("dz:") else ("/img/" + img + "?s=600") if img else "",
                    "dur": s["d"]})
    return out
SLSKD_SECRET = os.environ.get("SLSKD_SECRET", "/secrets/slskd.json")
SLSK_DIR_LIDARR = "/data/complete/slskd"      # where Lidarr sees slskd's finished downloads
AUDIO = (".mp3", ".flac", ".m4a", ".ogg")
SLSK_MAX_ACTIVE = 4
_skey = [None]


def slskd(path, method="GET", body=None, timeout=60):
    if not _skey[0]:
        _skey[0] = json.load(open(SLSKD_SECRET))["api_key"]
    req = urllib.request.Request(SLSKD + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"X-API-Key": _skey[0], "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
    return json.loads(raw) if raw else None


def _dirname(fn):
    """Remote folder exactly as slskd reports it (Windows peers use backslashes)."""
    sep = "\\" if "\\" in fn else "/"
    return fn.rsplit(sep, 1)[0]


# ---------------------------------------------------------------- AI tie-breaker (DeepSeek)
# Only used when the deterministic rules found nothing. The model never invents ids or folders:
# it picks a number from a list of real candidates (or null), and the pick is checked again by rules
# (and for Soulseek by Lidarr's own file matching before anything is imported).
DEEPSEEK_KEY_FILE = os.environ.get("DEEPSEEK_KEY_FILE", "/secrets/deepseek_key")
AI_LOG = os.path.join(os.path.dirname(STATE), "ai_decisions.jsonl")


def deepseek_json(task, system, user, max_tokens=200):
    try:
        key = open(DEEPSEEK_KEY_FILE).read().strip()
    except Exception:
        return None
    body = {"model": "deepseek-chat", "temperature": 0, "max_tokens": max_tokens,
            "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    try:
        req = urllib.request.Request("https://api.deepseek.com/chat/completions", data=json.dumps(body).encode(),
                                     headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=60) as r:
            d = json.load(r)
        out = json.loads(d["choices"][0]["message"]["content"])
    except Exception as e:
        log("deepseek %s failed: %s" % (task, e))
        return None
    try:
        with open(AI_LOG, "a") as f:
            f.write(json.dumps({"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "task": task, "prompt": user,
                                "answer": out, "tokens": (d.get("usage") or {}).get("total_tokens")},
                               ensure_ascii=False) + "\n")
    except Exception:
        pass
    return out


def _ai_pick(out, n):
    if not isinstance(out, dict):
        return None
    p = out.get("pick")
    try:
        conf = float(out.get("confidence") or 0)
    except (TypeError, ValueError):
        conf = 0
    if isinstance(p, int) and not isinstance(p, bool) and 0 <= p < n and conf >= 0.7:
        return p
    return None


def ai_album_match(w, artist_albums, artist):
    """Which MusicBrainz release (from Lidarr lookups) is this request? Returns a candidate dict or None."""
    cands, seen = [], set()

    def add(r, default_artist=None):
        fid = r.get("foreignAlbumId")
        ar = r.get("artist") or default_artist or {}
        if not fid or fid in seen or not ar.get("foreignArtistId") or live_mismatch(r, w):
            return
        seen.add(fid)
        cands.append({"fid": fid, "title": r.get("title") or "", "artist": ar.get("artistName") or "",
                      "afid": ar["foreignArtistId"], "type": r.get("albumType") or "",
                      "sec": r.get("secondaryTypes") or [], "year": (r.get("releaseDate") or "")[:4]})
    for x in artist_albums:
        add(x, artist)
    base = re.sub(r"[\(\[].*?[\)\]]", " ", w["album"]).strip()
    for term in dict.fromkeys(["%s %s" % (w["artist"], base), base, w["album"]]):
        try:
            for r in (lidarr("/album/lookup?term=" + up.quote(term)) or [])[:12]:
                add(r)
        except Exception:
            pass
    cands = cands[:40]
    if not cands:
        return None, False
    lines = "\n".join("%d. %s | %s | %s%s | %s" % (i, c["title"], c["artist"], c["type"],
                                                  ("/" + ",".join(c["sec"])) if c["sec"] else "", c["year"])
                      for i, c in enumerate(cands))
    dzt = dz_tracks(w)
    user = ("A listener requested this album (names come from Deezer, so spelling, language, edition words, or the "
            "credited artist may differ from MusicBrainz, e.g. a band credited under its frontman's name):\n"
            "artist: %s\nalbum: %s\n%s\nMusicBrainz candidates (number. title | artist | type | year):\n%s\n\n"
            "Which candidate is the SAME album? Any edition or remaster of it counts. A different album, a single, "
            "or a compilation that only contains some of its songs does not. If none is clearly the same album, "
            "answer null.\nReply as JSON: {\"pick\": <number or null>, \"confidence\": <0..1>, \"why\": \"<short>\"}"
            % (w["artist"], w["album"], ("Deezer track list: %s\n" % "; ".join(t or "?" for t in dzt[:30])) if dzt else "",
               lines))
    out = deepseek_json("album_match", "You match music requests to MusicBrainz releases. Be strict; reply only JSON.",
                        user)
    p = _ai_pick(out, len(cands))
    log("ai album match %s - %s: %s" % (w["artist"], w["album"],
                                        ("%s - %s (%s)" % (cands[p]["artist"], cands[p]["title"], out.get("why")))
                                        if p is not None else "no match (%s)" % ((out or {}).get("why") or "no answer")))
    return (cands[p] if p is not None else None), isinstance(out, dict)


def ai_slsk_pick(w, expected, match, pool):
    """The rules rejected every Soulseek folder: let DeepSeek choose one that is this album,
    then check track count and quality again. Returns (score, user, dir, files) or None."""
    tracks = []
    if match:
        try:
            tracks = [t.get("title") for t in (lidarr("/track?albumId=%d" % match["id"]) or [])][:40]
        except Exception:
            tracks = []
    groups = {}     # same folder name + size shared by many users: list once, keep the best source
    for r, d, files in pool:
        leaf = d.replace("\\", "/").rstrip("/").split("/")
        key = (norm("/".join(leaf[-2:])), len(files))
        src = (1 if r.get("hasFreeUploadSlot") else 0, -(r.get("queueLength") or 0), r.get("uploadSpeed") or 0)
        if key not in groups or src > groups[key][0]:
            groups[key] = (src, r, d, files)
    items = sorted(groups.values(), key=lambda g: (abs(len(g[3]) - expected) if expected else 0, [-x for x in g[0]]))[:30]
    if not items:
        return None
    lines = []
    for i, (_, r, d, files) in enumerate(items):
        tail = "/".join(d.replace("\\", "/").split("/")[-2:])
        names = ", ".join(f["filename"].replace("\\", "/").rsplit("/", 1)[-1] for f in files[:3])
        fmt = "FLAC" if all(f["filename"].lower().endswith(".flac") for f in files) else "MP3/other"
        lines.append("%d. %s | %d files | %s | e.g. %s" % (i, tail[-90:], len(files), fmt, names[:160]))
    user = ("Find the folder that is this album on Soulseek.\nartist: %s\nalbum: %s\nexpected tracks (%d): %s\n\n"
            "Folders (number. path | file count | format | sample files):\n%s\n\n"
            "Pick the folder that holds this album (complete, studio version unless the album itself is live or a "
            "compilation). Never pick a live recording (\"ao vivo\", \"live\", concert) for a studio album, even if "
            "the song list matches. Folder names may be misspelled, abbreviated, in another language, or include the year/label. "
            "If none clearly is this album, answer null.\n"
            "Reply as JSON: {\"pick\": <number or null>, \"confidence\": <0..1>, \"why\": \"<short>\"}"
            % (w["artist"], w["album"], len(tracks) or expected, "; ".join(t or "?" for t in tracks) or "unknown",
               "\n".join(lines)))
    out = deepseek_json("slsk_folder", "You pick the right album folder from Soulseek search results. Be strict; reply only JSON.",
                        user)
    p = _ai_pick(out, len(items))
    if p is None:
        log("ai slsk %s - %s: no folder (%s)" % (w["artist"], w["album"], (out or {}).get("why") or "no answer"))
        return None
    _, r, d, files = items[p]
    n = len(files)
    flac = all(f["filename"].lower().endswith(".flac") for f in files)
    rates = [f.get("bitRate") or 0 for f in files if not f["filename"].lower().endswith(".flac")]
    if expected and not (max(3, expected * 0.6) <= n <= expected * 1.6 + 2):
        log("ai slsk %s - %s: rejected pick %s (%d files, expected %d)" % (w["artist"], w["album"], d[-60:], n, expected))
        return None
    if not flac and rates and min(rates) and min(rates) < 192:
        log("ai slsk %s - %s: rejected pick %s (bitrate %d)" % (w["artist"], w["album"], d[-60:], min(rates)))
        return None
    log("ai slsk %s - %s: picked %s (%s)" % (w["artist"], w["album"], d[-60:], out.get("why")))
    return (0, r["username"], d, files)


def _slsk_search(q):
    srch = slskd("/searches", "POST", {"searchText": q, "searchTimeout": 20000, "responseLimit": 300, "fileLimit": 20000})
    for _ in range(40):
        time.sleep(1.5)
        if slskd("/searches/" + srch["id"]).get("isComplete"):
            break
    res = slskd("/searches/%s/responses" % srch["id"]) or []
    try:
        slskd("/searches/" + srch["id"], "DELETE")
    except Exception:
        pass
    return res


LIVE_RX = re.compile(r"\blive\b|ao[ _.-]*vivo|en[ _.-]*vivo|unplugged|\bconcert\b", re.I)


def is_live_folder(d, files, w):
    """A live recording, when the request is not for a live album: the folder name says so, or most
    file names do ("Song (Live)"). The studio album is just harder to find; keep looking for it."""
    if LIVE_RX.search(w["album"]):
        return False
    if LIVE_RX.search(d.replace("_", " ")):
        return True
    names = [f["filename"].replace("\\", "/").rsplit("/", 1)[-1] for f in files]
    return bool(names) and sum(1 for n in names if LIVE_RX.search(n.replace("_", " "))) > len(names) / 2


def slsk_find(w, expected, match=None):
    """Search Soulseek; return the best (user, directory, [files]) that is clearly this album.
    If the rules accept no folder, DeepSeek may pick one (see ai_slsk_pick)."""
    album_q = re.sub(r"[\(\[].*?[\)\]]", " ", w["album"])
    words = re.sub(r"[^\w\s]", " ", "%s %s" % (w["artist"], album_q)).split()
    q = " ".join(dict.fromkeys(words))     # "Lô Borges Lô Borges" -> "Lô Borges" (self-titled)
    res = _slsk_search(q)
    plain = unicodedata.normalize("NFKD", q).encode("ascii", "ignore").decode()
    if not res and plain != q:
        res = _slsk_search(plain)            # peers' folders are often unaccented ("Lo Borges")
    want_album, want_artist = norm_album(w["album"]), norm(w["artist"])
    tried = {(t["user"], t["dir"]) for t in w.get("slsk_tried", [])}
    best = None
    pool = []       # every untried folder with 3+ audio files, for the AI fallback
    for r in res:
        folders = collections.defaultdict(list)
        for f in r.get("files", []):
            if f["filename"].lower().endswith(AUDIO):
                folders[_dirname(f["filename"])].append(f)
        for d, files in folders.items():
            if (r["username"], d) in tried:
                continue
            if is_live_folder(d, files, w):
                continue    # never a live recording for a studio album request (rules or AI)
            if len(files) >= 3:
                pool.append((r, d, files))
            dn = norm(d)
            leaf = norm(d.replace("\\", "/").rsplit("/", 1)[-1])
            if want_album and want_album not in dn:
                continue
            if want_album == want_artist and want_album not in leaf.replace(want_artist, "", 1) and leaf != want_album:
                continue    # self-titled album: the folder itself must be named after it
            n = len(files)
            if expected and not (max(3, expected * 0.75) <= n <= expected * 1.5 + 2):
                continue
            if not expected and n < 4:
                continue
            flac = all(f["filename"].lower().endswith(".flac") for f in files)
            rates = [f.get("bitRate") or 0 for f in files if not f["filename"].lower().endswith(".flac")]
            if not flac and rates and min(rates) and min(rates) < 192:
                continue
            score = 0
            score += 6 if not flac and rates and min(rates) >= 300 else 4 if not flac and rates and min(rates) >= 240 else 3 if flac else 1
            score += 4 if r.get("hasFreeUploadSlot") else -min(r.get("queueLength", 0), 50) / 10
            score += min((r.get("uploadSpeed") or 0) / 2e6, 3)
            score += 2 if want_artist in dn else 0
            score += 2 if want_album and want_album in leaf else 0
            score -= 3 if re.search(r"remix|karaoke", d, re.I) and not re.search(r"remix|karaoke", w["album"], re.I) else 0
            if not best or score > best[0]:
                best = (score, r["username"], d, files)
    if not best and pool and w.get("ai_slsk_n", 0) < 3:
        w["ai_slsk_n"] = w.get("ai_slsk_n", 0) + 1
        best = ai_slsk_pick(w, expected, match, pool)
    return best, len(res)


def lidarr_manual_import(path, album_id):
    """Import a downloaded folder into Lidarr, only files it matched to this album with no rejections.
    Returns (imported, total)."""
    items = lidarr("/manualimport?folder=" + up.quote(path) + "&filterExistingFiles=true") or []
    def soft(rj):
        # the only complaint is Lidarr's own 80 % album-match score: the files are already matched to exactly
        # this album and its tracks, so take them (Lô Borges 1972 scored 78 %: composer names in the titles)
        return all("not close enough" in (x.get("reason") or "") for x in rj)
    good = [x for x in items if (x.get("album") or {}).get("id") == album_id and x.get("tracks")
            and (not x.get("rejections") or soft(x["rejections"]))]
    if not items or len(good) < max(1, int(len(items) * 0.75)):
        return 0, len(items)
    files = [{"path": x["path"], "artistId": x["artist"]["id"], "albumId": album_id,
              "albumReleaseId": x.get("albumReleaseId") or (x.get("release") or {}).get("id"),
              "trackIds": [t["id"] for t in x["tracks"]], "quality": x["quality"],
              "indexerFlags": 0, "disableReleaseSwitching": False} for x in good]
    lidarr("/command", "POST", {"name": "ManualImport", "files": files, "importMode": "move",
                                "replaceExistingFiles": False})
    return len(good), len(items)


def slsk_step(w, match):
    """Advance one request on Soulseek. Returns True if the want changed."""
    now = time.time()
    job = w.get("slsk")
    if not job:
        active = sum(1 for x in state["wants"] if x.get("slsk") and x["status"] == "downloading"
                     and not x["slsk"].get("imported"))
        if active >= SLSK_MAX_ACTIVE or len(w.get("slsk_tried", [])) >= w.get("slsk_max", 3):
            if len(w.get("slsk_tried", [])) >= w.get("slsk_max", 3) and w["status"] != "not_found":
                w.update(status="not_found", note="No working source on torrents or Soulseek (3 tries)")
                return True
            return False
        if now - w.get("slsk_searched", 0) < 6 * 3600 and w.get("slsk_searched"):
            return False
        expected = (match.get("statistics") or {}).get("totalTrackCount") or 0
        w["slsk_searched"] = now
        best, nres = slsk_find(w, expected, match)
        if not best:
            w["note"] = "Not on Soulseek yet (%d people answered); retrying in 6 h" % nres
            log("slsk: nothing for %s - %s (%d responses)" % (w["artist"], w["album"], nres))
            return True
        _, user, d, files = best
        slskd("/transfers/downloads/" + up.quote(user), "POST",
              [{"filename": f["filename"], "size": f["size"]} for f in files])
        w.update(status="downloading", note="", slsk={"user": user, "dir": d, "n": len(files), "ts": now,
                                                      "bytes": sum(f["size"] for f in files), "last": now, "done_b": 0})
        log("slsk: %s - %s <- %s (%d files) %s" % (w["artist"], w["album"], user, len(files), d[-60:]))
        return True
    # follow an active download
    try:
        tr = slskd("/transfers/downloads/" + up.quote(job["user"]))
    except urllib.error.HTTPError:
        tr = {}
    files = [f for dd in (tr or {}).get("directories", []) if dd["directory"] == job["dir"] for f in dd.get("files", [])]
    done_b = sum(f.get("bytesTransferred", 0) for f in files)
    ok = [f for f in files if f.get("state", "").startswith("Completed, Succeeded")]
    bad = [f for f in files if f.get("state", "").startswith("Completed") and not f["state"].endswith("Succeeded")]
    if done_b > job.get("done_b", 0):
        job["done_b"], job["last"] = done_b, now
    w["progress"] = int(100 * done_b / job["bytes"]) if job.get("bytes") else None
    if (files and len(ok) == len(files) and not job.get("imported")) or (job.get("imported") and not job.get("mi")):
        leaf = job["dir"].replace("\\", "/").rsplit("/", 1)[-1]
        lpath = SLSK_DIR_LIDARR + "/" + leaf
        n, total = lidarr_manual_import(lpath, match["id"])
        job.update(imported=now, path=lpath, mi=True)
        if n:
            w["note"] = "Downloaded, adding to your library"
            log("slsk: importing %d/%d files of %s - %s from %s" % (n, total, w["artist"], w["album"], lpath))
        else:   # wrong or incomplete album: treat like a failed source and try the next one
            w.setdefault("slsk_tried", []).append({"user": job["user"], "dir": job["dir"], "why": "wrong files"})
            w.pop("slsk", None); w.update(status="searching", slsk_searched=0, progress=None,
                                          note="Last download wasn't the right album, trying another source")
            log("slsk: %s - %s: files didn't match the album (%d), trying another source" % (w["artist"], w["album"], total))
        return True
    if job.get("imported"):
        if now - job["imported"] > 1200 and w["status"] != "done":
            w["note"] = "Downloaded, but Lidarr couldn't match the files (in complete/slskd)"
            w["status"] = "check"
            return True
        return False
    stalled = now - job.get("last", job["ts"]) > 1800
    if bad or stalled or (not files and now - job["ts"] > 600):
        for f in files:
            try:
                slskd("/transfers/downloads/%s/%s?remove=true" % (up.quote(job["user"]), f["id"]), "DELETE")
            except Exception:
                pass
        w.setdefault("slsk_tried", []).append({"user": job["user"], "dir": job["dir"],
                                               "why": "failed" if bad else "stalled"})
        w.pop("slsk", None); w["slsk_searched"] = 0; w["status"] = "searching"; w["progress"] = None
        log("slsk: %s - %s from %s %s, trying another source" % (w["artist"], w["album"], job["user"], "failed" if bad else "stalled"))
        return True
    return False


def wants_loop():
    while True:
        try:
            process_wants()
            if _rescan_pending[0] and not someone_watching():
                music_rescan()
        except Exception:
            log("wants loop:", traceback.format_exc())
        _wake.wait(60); _wake.clear()


_wake = threading.Event()


# ---------------------------------------------------------------- icon
def make_icon(W=512):
    # rounded amber square with a white note-ish play triangle
    rows = []
    r = W * 0.22
    for y in range(W):
        row = bytearray()
        for x in range(W):
            cx = min(max(x, r), W - r); cy = min(max(y, r), W - r)
            inside = (x - cx) ** 2 + (y - cy) ** 2 <= r * r
            tri = (x > W * .38 and x < W * .72 and abs(y - W / 2) < (W * .72 - x) * 0.62)
            if not inside:
                row += bytes((0, 0, 0, 0))
            elif tri:
                row += bytes((255, 255, 255, 255))
            else:
                t = y / W
                row += bytes((int(255 - 40 * t), int(140 - 60 * t), int(60 + 40 * t), 255))
        rows.append(b"\x00" + bytes(row))

    def chunk(typ, data):
        return struct.pack(">I", len(data)) + typ + data + struct.pack(">I", zlib.crc32(typ + data) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", W, W, 8, 6, 0, 0, 0)) +
            chunk(b"IDAT", zlib.compress(b"".join(rows), 9)) + chunk(b"IEND", b""))


ICON = make_icon(192)
ICON_BIG = make_icon(512)
MANIFEST = {"name": "Streamnico Music", "short_name": "Music", "start_url": "/", "display": "standalone",
            "background_color": "#0b0b0f", "theme_color": "#0b0b0f",
            "icons": [{"src": "/icon-192.png", "sizes": "192x192", "type": "image/png"},
                      {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png"}]}

_preview = {}
_artpic = {}


# ---------------------------------------------------------------- HTTP
class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def send(self, code, body=b"", ctype="application/json", headers=None, gz=False):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
        elif isinstance(body, str):
            body = body.encode()
        if not gz and len(body) > 2048 and "gzip" in (self.headers.get("Accept-Encoding") or "") \
                and ctype.split(";")[0] in ("application/json", "text/html", "text/css", "application/javascript"):
            body = gzip.compress(body); gz = True
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        if gz:
            self.send_header("Content-Encoding", "gzip")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}") if n else {}

    def proxy(self, url, extra_headers=None, cache=None):
        req = urllib.request.Request(url, headers={"Authorization": 'MediaBrowser Token="%s"' % JF_TOKEN})
        if self.headers.get("Range"):
            req.add_header("Range", self.headers["Range"])
        try:
            resp = urllib.request.urlopen(req, timeout=120)
        except urllib.error.HTTPError as e:
            return self.send(e.code, b"", "text/plain")
        self.send_response(resp.status)
        for h in ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges", "ETag", "Last-Modified"):
            if resp.headers.get(h):
                self.send_header(h, resp.headers[h])
        if cache:
            self.send_header("Cache-Control", cache)
        self.end_headers()
        try:
            while True:
                chunk = resp.read(64 * 1024)
                if not chunk:
                    break
                self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            resp.close()

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        try:
            self.route_get()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            log("GET", self.path, traceback.format_exc())
            try:
                self.send(500, {"error": str(e)})
            except Exception:
                pass

    def do_POST(self):
        try:
            self.route_post()
        except Exception as e:
            log("POST", self.path, traceback.format_exc())
            self.send(500, {"error": str(e)})

    # ---------------- GET
    def route_get(self):
        u = up.urlparse(self.path)
        p, q = u.path, {k: v[0] for k, v in up.parse_qs(u.query).items()}
        if p.startswith("/stream/"):
            sid = re.sub(r"[^0-9a-f]", "", p[8:])
            if q.get("mp3"):
                return self.proxy("%s/Audio/%s/stream.mp3?audioCodec=mp3&audioBitRate=320000" % (JF, sid))
            return self.proxy("%s/Audio/%s/stream?static=true" % (JF, sid))
        if p in ("/api/cast/devices", "/api/cast/status"):
            try:
                return self.send(200, cast_call(p[9:]))
            except Exception as e:
                return self.send(200, [] if p.endswith("devices") else {"device": None, "error": str(e)})
        if p.startswith("/img/"):
            iid = re.sub(r"[^0-9a-f]", "", p[5:])
            s = int(q.get("s", "300"))
            return self.proxy("%s/Items/%s/Images/Primary?fillWidth=%d&fillHeight=%d&quality=88" % (JF, iid, s, s),
                              cache="public, max-age=604800")
        if p.startswith("/preview/"):
            tid = int(re.sub(r"\D", "", p[9:]) or 0)
            hit = _preview.get(tid)
            if not hit or time.time() - hit[0] > 1800:
                t = dz("/track/%d" % tid, ttl=1200)
                hit = _preview[tid] = (time.time(), t.get("preview") or "")
            if not hit[1]:
                return self.send(404, {"error": "no preview"})
            return self.send(302, b"", "text/plain", {"Location": hit[1], "Cache-Control": "no-store"})
        if p == "/dzcover":
            a, _, al = q.get("q", "").partition("|")
            key = "cover|" + norm(a) + "|" + norm_album(al)
            if key not in _artpic:
                url = ""
                plain = re.sub(r"[\(\[].*?[\)\]]", "", al).strip()
                for qq in ('artist:"%s" album:"%s"' % (a, plain), "%s %s" % (a, plain)):
                    try:
                        for x in (dz("/search/album?q=" + up.quote(qq)).get("data") or [])[:25]:
                            if norm(x["artist"]["name"]) == norm(a) and norm_album(x["title"]) == norm_album(al):
                                url = x.get("cover_xl") or x.get("cover_big") or ""; break
                    except Exception:
                        pass
                    if url:
                        break
                if not url:     # last resort: any album of the artist whose title starts the same
                    try:
                        ar = dz_artist(a)
                        for x in (dz("/artist/%d/albums?limit=150" % ar["id"]).get("data") or []) if ar else []:
                            if norm_album(x["title"]).startswith(norm_album(al)):
                                url = x.get("cover_xl") or x.get("cover_big") or ""; break
                    except Exception:
                        pass
                _artpic[key] = url
            if not _artpic[key]:
                return self.send(404, b"", "text/plain")
            return self.send(302, b"", "text/plain", {"Location": _artpic[key], "Cache-Control": "public, max-age=86400"})
        if p == "/artpic":
            name = q.get("name", "")
            k = norm(name)
            if k not in _artpic:
                a = dz_artist(name)
                _artpic[k] = (a or {}).get("picture_big") or ""
            if not _artpic[k]:
                return self.send(404, b"", "text/plain")
            return self.send(302, b"", "text/plain", {"Location": _artpic[k], "Cache-Control": "public, max-age=86400"})
        if p == "/api/library":
            library(force=q.get("force") == "1")
            if "gzip" in (self.headers.get("Accept-Encoding") or ""):
                return self.send(200, _lib["gz"], gz=True)
            return self.send(200, _lib["data"])
        if p == "/api/home":
            return self.send(200, home())
        if p == "/api/discover":
            return self.send(200, discover(kick=q.get("refresh") == "1"))
        if p == "/api/artist":
            return self.send(200, artist_info(q.get("name", ""), q.get("dz")))
        if p == "/api/dzalbum":
            return self.send(200, dz_album(int(q.get("id", "0"))))
        if p == "/api/search":
            return self.send(200, online_search(q.get("q", "")))
        if p == "/api/state":
            with lock:
                return self.send(200, {"ratings": state["ratings"], "playlists": state["playlists"],
                                       "wants": sorted(state["wants"], key=lambda w: -w["ts"])})
        if p in ("/manifest.json", "/manifest.webmanifest"):
            return self.send(200, MANIFEST, "application/manifest+json")
        if p in ("/icon-192.png", "/apple-touch-icon.png", "/favicon.ico"):
            return self.send(200, ICON, "image/png", {"Cache-Control": "public, max-age=86400"})
        if p == "/icon-512.png":
            return self.send(200, ICON_BIG, "image/png", {"Cache-Control": "public, max-age=86400"})
        # static files; anything else is the single-page app
        f = os.path.normpath(os.path.join(STATIC, p.lstrip("/")))
        if not f.startswith(STATIC) or not os.path.isfile(f):
            f = os.path.join(STATIC, "index.html")
        ext = os.path.splitext(f)[1]
        ctype = {".html": "text/html; charset=utf-8", ".js": "application/javascript", ".css": "text/css",
                 ".svg": "image/svg+xml", ".png": "image/png"}.get(ext, "application/octet-stream")
        self.send(200, open(f, "rb").read(), ctype, {"Cache-Control": "no-cache"})

    # ---------------- POST
    def route_post(self):
        p = up.urlparse(self.path).path
        b = self.body()
        if p == "/api/cast/queue":
            # {device, ids (in play order), pos, t, force}
            items = cast_items(b.get("ids") or [])
            ids = [x["id"] for x in items]
            want = (b.get("ids") or [None])[int(b.get("pos") or 0)] if b.get("ids") else None
            if not items:
                return self.send(400, {"error": "Nothing to play"})
            pos = ids.index(want) if want in ids else 0
            try:
                return self.send(200, cast_call("/queue", {"device": b.get("device"), "items": items, "pos": pos,
                                                           "t": b.get("t") or 0, "force": bool(b.get("force"))}))
            except Exception as e:
                return self.send(502, {"error": str(e)})
        if p == "/api/cast/cmd":
            try:
                return self.send(200, cast_call("/cmd", {"op": b.get("op"), "v": b.get("v")}))
            except Exception as e:
                return self.send(502, {"error": str(e)})
        if p == "/api/play":
            # {id, secs, dur, a}: logged when a song ends or is left
            rec = {"ts": time.time(), "id": b.get("id"), "secs": round(float(b.get("secs", 0)), 1),
                   "dur": int(b.get("dur") or 0), "a": b.get("a", ""), "why": b.get("why", "")}
            with lock:
                open(PLAYS, "a").write(json.dumps(rec) + "\n")
            if rec["secs"] >= 30 or (rec["dur"] and rec["secs"] >= rec["dur"] * 0.5):
                try:   # also count it in Jellyfin so other apps see it
                    jf("/Users/%s/PlayedItems/%s" % (user_id(), re.sub(r"[^0-9a-f]", "", rec["id"] or "")), "POST")
                except Exception:
                    pass
            return self.send(200, {"ok": True})
        if p == "/api/rate":
            name, v = b.get("name", ""), int(b.get("v", 0))
            with lock:
                if v:
                    state["ratings"][norm(name)] = {"name": name, "v": v}
                else:
                    state["ratings"].pop(norm(name), None)
                save_state(state)
            return self.send(200, {"ok": True})
        if p == "/api/playlist":
            op, name = b.get("op"), (b.get("name") or "").strip()[:80]
            with lock:
                pls = state["playlists"]
                if op == "create" and name and name not in pls:
                    pls[name] = list(dict.fromkeys(b.get("ids") or []))
                elif op == "add" and name in pls:
                    pls[name] += [i for i in b.get("ids") or [] if i not in pls[name]]
                elif op == "remove" and name in pls:
                    pls[name] = [i for i in pls[name] if i not in set(b.get("ids") or [])]
                elif op == "reorder" and name in pls:
                    pls[name] = [i for i in b.get("ids") or [] if i in set(pls[name])]
                elif op == "delete":
                    pls.pop(name, None)
                elif op == "rename" and name in pls and b.get("to"):
                    pls[b["to"].strip()[:80]] = pls.pop(name)
                save_state(state)
                return self.send(200, {"ok": True, "playlists": pls})
        if p == "/api/want":
            artist, album = b.get("artist", "").strip(), b.get("album", "").strip()
            if not artist or not album:
                return self.send(400, {"error": "artist and album required"})
            with lock:
                key = norm(artist) + "|" + norm_album(album)
                if not any(w["ak"] + "|" + norm_album(w["album"]) == key for w in state["wants"]):
                    state["wants"].append({"ts": time.time(), "artist": artist, "ak": norm(artist), "album": album,
                                           "dz": b.get("dz"), "cover": b.get("cover", ""), "status": "new"})
                    save_state(state)
            _wake.set()
            return self.send(200, {"ok": True})
        if p == "/api/want/remove":
            with lock:
                state["wants"] = [w for w in state["wants"]
                                  if not (w["ak"] == norm(b.get("artist", "")) and w["album"] == b.get("album"))]
                save_state(state)
            return self.send(200, {"ok": True})
        self.send(404, {"error": "not found"})


# ---------------------------------------------------------------- views
def _title_key(t):
    """'Mahal - Edit', 'Sugar Man (Remastered 2008)' -> 'mahal', 'sugar man'"""
    t = re.sub(r"\s*[\(\[][^\)\]]*[\)\]]", "", t or "")
    t = re.sub(r"\s+-\s+.*$", "", t)
    return norm(t)


def top_played(d, by_artist, plays, n=40):
    """Songs you play most. Starts from the Spotify top 50 (fading out over ~3 months, like taste()),
    then plays here (30 s or more) and plays from other Jellyfin apps take over."""
    score = collections.Counter()
    now = time.time()
    try:
        sp = json.load(open(SPOTIFY_FILE))
        fade = 0.5 ** ((now - os.path.getmtime(SPOTIFY_FILE)) / 86400 / 90)
        items = (sp.get("tracks_long") or sp.get("tracks_long_term") or {}).get("items", [])
        for i, tr in enumerate(items):
            a = (tr.get("artists") or [{}])[0].get("name", "")
            cands = [s for k, songs in by_artist.items() if names_match(a, songs[0]["a"]) for s in songs
                     if _title_key(s["t"]) == _title_key(tr.get("name"))]
            if cands:   # prefer the studio album: oldest year, then the album with most songs
                best = min(cands, key=lambda s: (s["y"] or 9999, -sum(1 for x in by_artist[s["ak"]] if x["alk"] == s["alk"])))
                score[best["id"]] += 6 * (1 - i / max(len(items), 1)) * fade + 1
    except Exception:
        log("top_played spotify", traceback.format_exc())
    mine = collections.Counter()
    for pl in plays:
        if pl.get("secs", 0) >= 30:
            w = 0.5 ** ((now - pl.get("ts", now)) / 86400 / HALF_LIFE_DAYS)
            score[pl.get("id")] += 1.5 * w; mine[pl.get("id")] += 1
    for s in d["songs"]:          # plays from Finamp etc. that this app didn't log
        extra = s["jfp"] - mine.get(s["id"], 0)
        if extra > 0:
            score[s["id"]] += 1.0 * extra
    ids = {s["id"] for s in d["songs"]}
    return [i for i, v in score.most_common() if i in ids and v > 0][:n]


def home():
    d, by_id, by_artist = lib_index()
    plays = read_plays()
    recent, seen = [], set()
    for pl in reversed(plays):
        s = by_id.get(pl.get("id"))
        if not s or s["alk"] in seen:
            continue
        seen.add(s["alk"]); recent.append(s["alk"])
        if len(recent) >= 12:
            break
    score, names = taste()
    top_artists = [{"k": k, "name": by_artist[k][0]["a"]} for k, v in score.most_common() if k in by_artist and v > 0][:12]
    if len(top_artists) < 8:
        for k, v in sorted(by_artist.items(), key=lambda kv: -len(kv[1])):
            if all(t["k"] != k for t in top_artists):
                top_artists.append({"k": k, "name": v[0]["a"]})
            if len(top_artists) >= 12:
                break
    played_count = collections.Counter(pl.get("id") for pl in plays if pl.get("secs", 0) >= 30)
    on_repeat = [i for i, _ in played_count.most_common(30) if i in by_id][:20]
    # genre mixes weighted by what you play
    gw = collections.Counter()
    for s in d["songs"]:
        if s["g"]:
            gw[s["g"]] += 0.05 + max(score.get(s["ak"], 0), 0) * 0.1
    mixes = [g for g, _ in gw.most_common(8)]
    counts = collections.Counter(pl.get("id") for pl in plays if pl.get("secs", 0) >= 30)
    for s in d["songs"]:          # Jellyfin counts include plays from this app: take the larger
        if s["jfp"] > counts.get(s["id"], 0):
            counts[s["id"]] = s["jfp"]
    return {"recentAlbums": recent, "topArtists": top_artists, "onRepeat": on_repeat, "mixes": mixes,
            "topPlayed": top_played(d, by_artist, plays),
            "plays": len(plays), "counts": dict(counts)}


def artist_info(name, dzid=None):
    d, by_id, by_artist = lib_index()
    k = norm(name)
    a = None
    if dzid:
        try:
            a = dz("/artist/%d" % int(dzid))
        except Exception:
            a = None
    a = a or dz_artist(name) or {}
    out = {"name": a.get("name") or name, "k": k, "dz": a.get("id"), "pic": a.get("picture_xl") or a.get("picture_big") or "",
           "fans": a.get("nb_fan"), "owned": k in by_artist, "rating": (state["ratings"].get(k) or {}).get("v", 0),
           "top": [], "albums": [], "related": []}
    if not a.get("id"):
        return out
    lib_titles = {norm_title(s["t"]): s["id"] for s in by_artist.get(k, [])}
    try:
        for t in dz("/artist/%d/top?limit=10" % a["id"]).get("data") or []:
            out["top"].append({"dz": t["id"], "t": t["title_short"] or t["title"], "d": t.get("duration", 0),
                               "al": t["album"]["title"], "cover": t["album"].get("cover_medium") or "",
                               "local": lib_titles.get(norm_title(t["title_short"] or t["title"]))})
    except Exception:
        pass
    lib_albums = {norm_album(s["al"]) for s in by_artist.get(k, [])}
    wanted = {norm_album(w["album"]): w["status"] for w in state["wants"] if w["ak"] == k}
    try:
        als = dz("/artist/%d/albums?limit=150" % a["id"]).get("data") or []
        seen = set()
        for x in sorted(als, key=lambda x: x.get("release_date") or "", reverse=True):
            na = norm_album(x["title"])
            if na in seen or x.get("record_type") not in ("album", "ep"):
                continue
            seen.add(na)
            out["albums"].append({"dz": x["id"], "t": x["title"], "y": (x.get("release_date") or "")[:4],
                                  "type": x.get("record_type"), "cover": x.get("cover_big") or x.get("cover_medium") or "",
                                  "have": na in lib_albums, "want": wanted.get(na),
                                  "live": bool(re.search(r"\blive\b", x["title"], re.I))})
    except Exception:
        pass
    try:
        for r in (dz("/artist/%d/related?limit=16" % a["id"]).get("data") or []):
            out["related"].append({"name": r["name"], "dz": r["id"], "pic": r.get("picture_medium") or "",
                                   "owned": norm(r["name"]) in by_artist})
    except Exception:
        pass
    return out


def dz_album(aid):
    d, by_id, by_artist = lib_index()
    x = dz("/album/%d" % aid)
    k = norm((x.get("artist") or {}).get("name", ""))
    local = {norm_title(s["t"]): s["id"] for s in by_artist.get(k, []) if norm_album(s["al"]) == norm_album(x["title"])}
    want = next((w for w in state["wants"] if w["ak"] == k and norm_album(w["album"]) == norm_album(x["title"])), None)
    return {"dz": x["id"], "t": x["title"], "artist": (x.get("artist") or {}).get("name", ""),
            "y": (x.get("release_date") or "")[:4], "cover": x.get("cover_xl") or x.get("cover_big") or "",
            "have": bool(local), "want": want["status"] if want else None,
            "tracks": [{"dz": t["id"], "t": t["title_short"] or t["title"], "d": t.get("duration", 0),
                        "local": local.get(norm_title(t["title_short"] or t["title"])), "pv": bool(t.get("preview"))}
                       for t in (x.get("tracks") or {}).get("data", [])]}


def online_search(q):
    if len(q.strip()) < 2:
        return {"artists": [], "albums": []}
    d, by_id, by_artist = lib_index()
    out = {"artists": [], "albums": []}
    try:
        for a in (dz("/search/artist?q=" + up.quote(q), ttl=3600).get("data") or [])[:6]:
            out["artists"].append({"name": a["name"], "dz": a["id"], "pic": a.get("picture_medium") or "",
                                   "owned": norm(a["name"]) in by_artist, "fans": a.get("nb_fan", 0)})
    except Exception:
        pass
    try:
        for x in (dz("/search/album?q=" + up.quote(q), ttl=3600).get("data") or [])[:8]:
            out["albums"].append({"dz": x["id"], "t": x["title"], "artist": x["artist"]["name"],
                                  "cover": x.get("cover_medium") or ""})
    except Exception:
        pass
    return out


if __name__ == "__main__":
    log("starting on :%d" % PORT)
    threading.Thread(target=wants_loop, daemon=True).start()
    try:
        library(); discover()
    except Exception:
        log("warmup:", traceback.format_exc())
    ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()
