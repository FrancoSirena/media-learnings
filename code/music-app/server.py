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
        for key in ("tracks_long_term", "tracks_medium_term", "tracks_short_term"):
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
    changed = False
    for w in state["wants"]:
        if w["status"] in ("done", "not_found", "check"):
            continue
        try:
            a = find_lidarr_artist(w["artist"])
            if not a:
                a = add_lidarr_artist(w["artist"])
                if not a:
                    w.update(status="not_found", note="Lidarr has no artist called %s" % w["artist"]); changed = True
                    continue
                w.update(status="adding_artist", since=time.time()); changed = True
                continue
            albums = lidarr("/album?artistId=%d" % a["id"]) or []
            target = norm_album(w["album"])
            match = next((x for x in albums if norm_album(x["title"]) == target), None) or \
                next((x for x in albums if target and (target in norm_album(x["title"]) or norm_album(x["title"]) in target)
                      and len(norm_album(x["title"])) > 3), None)
            if not match:
                if not albums or time.time() - w.get("since", w["ts"]) < 900:
                    continue        # Lidarr still loading the artist's albums
                w.update(status="not_found", note="Lidarr doesn't list this album"); changed = True
                continue
            st = match.get("statistics") or {}
            if st.get("trackFileCount", 0) and st.get("percentOfTracks", 0) >= 90:
                if w["status"] != "done":
                    w.update(status="done", done_ts=time.time()); changed = True
                    _rescan_pending[0] = True      # music library only, and only when nobody is watching
                continue
            if w["status"] in ("searching", "downloading") and w.get("searched") and time.time() - w["searched"] > 900:
                if someone_watching():
                    continue    # no Soulseek downloads/imports while a video plays
                try:
                    q = lidarr("/queue?pageSize=200").get("records", [])
                    if w.get("slsk") or not any(r.get("albumId") == match["id"] for r in q):
                        changed |= slsk_step(w, match)
                except Exception as e:
                    log("slsk %s - %s: %s" % (w["artist"], w["album"], e))
                continue
            if w["status"] != "searching" or time.time() - w.get("searched", 0) > 12 * 3600:
                if not match.get("monitored"):
                    lidarr("/album/monitor", "PUT", {"albumIds": [match["id"]], "monitored": True})
                lidarr("/command", "POST", {"name": "AlbumSearch", "albumIds": [match["id"]]})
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


def slsk_find(w, expected):
    """Search Soulseek; return the best (user, directory, [files]) that is clearly this album."""
    album_q = re.sub(r"[\(\[].*?[\)\]]", " ", w["album"])
    q = re.sub(r"[^\w\s]", " ", "%s %s" % (w["artist"], album_q))
    q = re.sub(r"\s+", " ", q).strip()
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
    want_album, want_artist = norm_album(w["album"]), norm(w["artist"])
    tried = {(t["user"], t["dir"]) for t in w.get("slsk_tried", [])}
    best = None
    for r in res:
        folders = collections.defaultdict(list)
        for f in r.get("files", []):
            if f["filename"].lower().endswith(AUDIO):
                folders[_dirname(f["filename"])].append(f)
        for d, files in folders.items():
            if (r["username"], d) in tried:
                continue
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
            score -= 3 if re.search(r"live|ao vivo|remix|karaoke", d, re.I) and not re.search(r"live|vivo", w["album"], re.I) else 0
            if not best or score > best[0]:
                best = (score, r["username"], d, files)
    return best, len(res)


def lidarr_manual_import(path, album_id):
    """Import a downloaded folder into Lidarr, only files it matched to this album with no rejections.
    Returns (imported, total)."""
    items = lidarr("/manualimport?folder=" + up.quote(path) + "&filterExistingFiles=true") or []
    good = [x for x in items if (x.get("album") or {}).get("id") == album_id and x.get("tracks")
            and not x.get("rejections")]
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
        if active >= SLSK_MAX_ACTIVE or len(w.get("slsk_tried", [])) >= 3:
            if len(w.get("slsk_tried", [])) >= 3 and w["status"] != "not_found":
                w.update(status="not_found", note="No working source on torrents or Soulseek (3 tries)")
                return True
            return False
        if now - w.get("slsk_searched", 0) < 6 * 3600 and w.get("slsk_searched"):
            return False
        expected = (match.get("statistics") or {}).get("totalTrackCount") or 0
        w["slsk_searched"] = now
        best, nres = slsk_find(w, expected)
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


# ---------------------------------------------------------------- watch next (movies & shows, via Seerr)
SEERR = os.environ.get("SEERR_URL", "http://seerr:5055/api/v1")
SEERR_SETTINGS = os.environ.get("SEERR_SETTINGS", "/secrets/seerr.json")
_wkey = [None]
_watch_cache = {"ts": 0, "data": None, "running": False}
WATCH_FILE = os.path.join(DATA, "watch.json")
SEERR_STATUS = {2: "requested", 3: "requested", 4: "partly in library", 5: "in library"}


def seerr(path, method="GET", body=None):
    if not _wkey[0]:
        _wkey[0] = json.load(open(SEERR_SETTINGS))["main"]["apiKey"]
    req = urllib.request.Request(SEERR + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"X-Api-Key": _wkey[0], "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        raw = r.read()
    return json.loads(raw) if raw else None


def watch_seeds():
    """What you liked / watched in Jellyfin, as weighted TMDB seeds."""
    uid, now, seeds = user_id(), time.time(), []

    def age_w(ud):
        d = ud.get("LastPlayedDate")
        if not d:
            return 0.6
        try:
            t = time.mktime(time.strptime(d[:19], "%Y-%m-%dT%H:%M:%S"))
        except Exception:
            return 0.6
        return 0.5 ** ((now - t) / 86400 / 120)          # 4-month half-life

    for it in jf("/Users/%s/Items?IncludeItemTypes=Movie&Recursive=true&Fields=ProviderIds,UserData&Limit=5000" % uid)["Items"]:
        ud, tm = it.get("UserData") or {}, (it.get("ProviderIds") or {}).get("Tmdb")
        if not tm:
            continue
        w = 0.0
        if ud.get("Likes") or ud.get("IsFavorite"):
            w += 3
        if ud.get("Played"):
            w += 1.5 * age_w(ud)
        elif ud.get("PlaybackPositionTicks"):
            w += 0.6
        if w:
            seeds.append({"type": "movie", "tmdb": int(tm), "name": it["Name"], "w": w,
                          "liked": bool(ud.get("Likes") or ud.get("IsFavorite"))})
    for it in jf("/Users/%s/Items?IncludeItemTypes=Series&Recursive=true&Fields=ProviderIds,UserData,RecursiveItemCount&Limit=2000" % uid)["Items"]:
        ud, tm = it.get("UserData") or {}, (it.get("ProviderIds") or {}).get("Tmdb")
        if not tm:
            continue
        total = it.get("RecursiveItemCount") or 0
        watched = max(0, total - (ud.get("UnplayedItemCount") or 0)) if total else 0
        w = min(3.0, 0.4 + watched / 4) * age_w(ud) if watched else 0.0
        if ud.get("Likes") or ud.get("IsFavorite"):
            w += 3
        if w:
            seeds.append({"type": "tv", "tmdb": int(tm), "name": it["Name"], "w": w,
                          "liked": bool(ud.get("Likes") or ud.get("IsFavorite"))})
    for key, r in state.get("watch_ratings", {}).items():      # thumbs given in this app
        if r["v"] > 0:
            t, tm = key.split(":")
            seeds.append({"type": t, "tmdb": int(tm), "name": r["name"], "w": 2.5, "liked": True})
    seeds.sort(key=lambda s: -s["w"])
    return seeds


def compute_watch():
    t0 = time.time()
    seeds = watch_seeds()
    nope = {k for k, r in state.get("watch_ratings", {}).items() if r["v"] < 0}
    seed_keys = {"%s:%d" % (s["type"], s["tmdb"]) for s in seeds}
    played = {"%s:%d" % (s["type"], s["tmdb"]) for s in seeds}
    cand, why, by_seed = {}, collections.defaultdict(list), {}
    score = collections.Counter()
    for sd in seeds[:16]:
        try:
            res = seerr("/%s/%d/recommendations?page=1" % (sd["type"], sd["tmdb"])).get("results") or []
        except Exception as e:
            log("watch: recs for %s failed: %s" % (sd["name"], e))
            continue
        lst = []
        for rank, x in enumerate(res[:20]):
            if x.get("adult"):
                continue
            mt = x.get("mediaType") or sd["type"]
            key = "%s:%d" % (mt, x["id"])
            if key in seed_keys or key in nope or (x.get("voteCount") or 0) < 150 or (x.get("voteAverage") or 0) < 6.0:
                continue
            q = min(1.0, max(0.2, ((x.get("voteAverage") or 0) - 5.5) / 2.5))
            score[key] += sd["w"] * (1 - rank / 25) * q
            if sd["name"] not in why[key]:
                why[key].append(sd["name"])
            st = (x.get("mediaInfo") or {}).get("status")
            cand[key] = {"key": key, "type": mt, "tmdb": x["id"], "t": x.get("title") or x.get("name"),
                         "y": (x.get("releaseDate") or x.get("firstAirDate") or "")[:4],
                         "vote": round(x.get("voteAverage") or 0, 1), "poster": x.get("posterPath") or "",
                         "backdrop": x.get("backdropPath") or "", "overview": x.get("overview") or "",
                         "status": SEERR_STATUS.get(st, "")}
            lst.append(key)
        by_seed[sd["name"]] = (sd, lst)
    items = lambda keys: [dict(cand[k], why=why[k][:3], score=round(score[k], 2)) for k in keys]
    ranked = [k for k, _ in score.most_common()]
    rows = []
    tonight = [k for k in ranked if cand[k]["status"] == "in library" and k not in played][:15]
    if tonight:
        rows.append({"id": "tonight", "title": "Ready to watch tonight", "sub": "Already on your TV, picked for you",
                     "items": items(tonight)})
    picks = [k for k in ranked if cand[k]["status"] not in ("in library",) and len(why[k]) >= 2][:15]
    if picks:
        rows.append({"id": "picks", "title": "Top picks for you", "sub": "Several things you loved point to these",
                     "items": items(picks)})
    used = set(tonight) | set(picks)
    for sd in [s for s in seeds if s["name"] in by_seed][:8]:
        keys = [k for k in by_seed[sd["name"]][1] if k not in used and cand[k]["status"] != "in library"][:12]
        if len(keys) >= 4:
            rows.append({"id": "because-%s-%d" % (sd["type"], sd["tmdb"]),
                         "title": ("Because you liked " if sd["liked"] else "Because you watched ") + sd["name"],
                         "items": items(keys)})
            used |= set(keys[:6])
    shows = [k for k in ranked if k.startswith("tv:") and cand[k]["status"] != "in library" and k not in used][:15]
    if shows:
        rows.append({"id": "shows", "title": "Shows for you", "items": items(shows)})
    out = {"ts": int(time.time()), "rows": rows, "seeds": [{"name": s["name"], "w": round(s["w"], 2)} for s in seeds[:16]]}
    json.dump(out, open(WATCH_FILE + ".tmp", "w"), ensure_ascii=False)
    os.replace(WATCH_FILE + ".tmp", WATCH_FILE)
    log("watch: %d rows from %d seeds in %.0fs (top seeds: %s)" % (len(rows), len(seeds), time.time() - t0,
                                                                 [s["name"] for s in seeds[:5]]))
    return out


def watch(kick=False):
    c = _watch_cache
    if c["data"] is None:
        try:
            c["data"] = json.load(open(WATCH_FILE)); c["ts"] = c["data"].get("ts", 0)
        except Exception:
            pass
    if (kick or c["data"] is None or time.time() - c["ts"] > 6 * 3600) and not c["running"]:
        c["running"] = True

        def run():
            try:
                c["data"] = compute_watch(); c["ts"] = time.time()
            except Exception:
                log("watch failed:", traceback.format_exc())
            finally:
                c["running"] = False
        threading.Thread(target=run, daemon=True).start()
    return c["data"] or {"rows": [], "pending": True}


def watch_item(mt, tm):
    x = seerr("/%s/%d" % ("movie" if mt == "movie" else "tv", tm))
    vids = [v for v in x.get("relatedVideos") or [] if v.get("site") == "YouTube"]
    vids.sort(key=lambda v: (v.get("type") != "Trailer", v.get("type") != "Teaser"))
    st = (x.get("mediaInfo") or {}).get("status")
    return {"type": mt, "tmdb": tm, "t": x.get("title") or x.get("name"),
            "y": (x.get("releaseDate") or x.get("firstAirDate") or "")[:4],
            "vote": round(x.get("voteAverage") or 0, 1), "poster": x.get("posterPath") or "",
            "backdrop": x.get("backdropPath") or "", "overview": x.get("overview") or "",
            "runtime": x.get("runtime") or (x.get("episodeRunTime") or [None])[0],
            "seasons": x.get("numberOfSeasons"), "genres": [g["name"] for g in x.get("genres") or []][:3],
            "cast": [c["name"] for c in (x.get("credits") or {}).get("cast", [])[:5]],
            "trailer": ("https://www.youtube.com/watch?v=" + vids[0]["key"]) if vids else "",
            "status": SEERR_STATUS.get(st, ""),
            "rating": (state.get("watch_ratings", {}).get("%s:%d" % (mt, tm)) or {}).get("v", 0)}


def watch_request(mt, tm):
    body = {"mediaType": mt, "mediaId": tm}
    if mt == "tv":
        body["seasons"] = [1]     # the tracker fetches the next season once you finish one
    return seerr("/request", "POST", body)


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
            return self.proxy("%s/Audio/%s/stream?static=true" % (JF, sid))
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
        if p == "/api/watch":
            return self.send(200, watch(kick=q.get("refresh") == "1"))
        if p == "/api/watch/item":
            return self.send(200, watch_item(q.get("type", "movie"), int(q.get("tmdb", "0"))))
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
        if p == "/api/watch/request":
            mt, tm = b.get("type"), int(b.get("tmdb", 0))
            try:
                watch_request(mt, tm)
            except urllib.error.HTTPError as e:
                return self.send(e.code, {"error": e.read().decode()[:300]})
            for r in (_watch_cache.get("data") or {}).get("rows", []):
                for it in r["items"]:
                    if it["type"] == mt and it["tmdb"] == tm:
                        it["status"] = "requested"
            return self.send(200, {"ok": True})
        if p == "/api/watch/rate":
            key = "%s:%d" % (b.get("type"), int(b.get("tmdb", 0)))
            with lock:
                wr = state.setdefault("watch_ratings", {})
                if int(b.get("v", 0)):
                    wr[key] = {"name": b.get("name", ""), "v": int(b["v"])}
                else:
                    wr.pop(key, None)
                save_state(state)
            if int(b.get("v", 0)) < 0:       # hide it right away
                for r in (_watch_cache.get("data") or {}).get("rows", []):
                    r["items"] = [it for it in r["items"] if it["key"] != key]
            return self.send(200, {"ok": True})
        if p == "/api/want/remove":
            with lock:
                state["wants"] = [w for w in state["wants"]
                                  if not (w["ak"] == norm(b.get("artist", "")) and w["album"] == b.get("album"))]
                save_state(state)
            return self.send(200, {"ok": True})
        self.send(404, {"error": "not found"})


# ---------------------------------------------------------------- views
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
        library(); discover(); watch()
    except Exception:
        log("warmup:", traceback.format_exc())
    ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()
