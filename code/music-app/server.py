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
import sys
import threading
import time
import traceback
import unicodedata
import urllib.parse as up
import urllib.error
import urllib.request
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import smartmix   # playlist refresh + suggested mixes (smartmix.py, own SQLite: DATA/smartmix.db)
import podcasts   # Library > Podcasts (podcasts.py): its own data, never in the music play log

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
DISCOVER = os.path.join(DATA, "discover.json")       # the default user's; others: discover-<uid>.json
DEFAULT_USER = "franco"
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
    st.setdefault("wants", [])        # album requests (shared; "by" = user id who asked)
    if not st.get("migrated"):
        st.setdefault("ratings", {}); st.setdefault("playlists", {})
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
    # Profiles: the song library and album requests are shared; thumbs, playlists and plays are per user.
    # The data from before profiles (and the Spotify snapshot) belongs to the first user, "franco".
    if "users" not in st:
        st["users"] = {DEFAULT_USER: {"name": "Franco", "ratings": st.pop("ratings", {}),
                                      "playlists": st.pop("playlists", {}), "spotify": True,
                                      "created": time.time()}}
    st.pop("ratings", None); st.pop("playlists", None)
    for u in st["users"].values():
        u.setdefault("ratings", {}); u.setdefault("playlists", {})
        u.setdefault("albums", {})     # album key -> {"name", "a", "v": 1|-1}
        u.setdefault("songs", {})      # song id -> {"t", "a", "v": -1}  (a song like = "Liked songs")
    st.setdefault("cast_user", DEFAULT_USER)
    return st


def save_state(st):
    tmp = STATE + ".tmp"
    json.dump(st, open(tmp, "w"), ensure_ascii=False, indent=1)
    os.replace(tmp, STATE)


state = load_state()
save_state(state)


def read_plays(uid=None):
    """Plays logged here; uid=None: everyone's. Plays from before profiles have no "u": the default user's."""
    out = []
    try:
        for line in open(PLAYS):
            try:
                p = json.loads(line)
            except Exception:
                continue
            if uid is None or p.get("u", DEFAULT_USER) == uid:
                out.append(p)
    except FileNotFoundError:
        pass
    return out


def user(uid):
    """A profile's own data: {"name", "ratings": artist key -> {"name","v"}, "playlists": name -> [ids], "spotify"}."""
    return state["users"].get(uid) or state["users"][DEFAULT_USER]


def ratings(uid):
    return user(uid)["ratings"]


# ---------------------------------------------------------------- Spotify export import (per profile)
# Anyone can ask Spotify for their data (Account privacy page -> Download your data) and upload the zip here.
# Kept: time, artist, track, album, ms played, skipped. Everything else in the export (IP, device...) is dropped.
SPOTIFY_MAX = 400 * 1024 * 1024
_sp_cache = {}


def sp_paths(uid):
    base = os.path.join(DATA, "spotify-%s" % re.sub(r"[^a-z0-9]", "", uid))
    return base + "-streams.json.gz", base + ".json"


def _sp_ts(v):
    import datetime
    v = (v or "").strip()
    for f in ("%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.datetime.strptime(v, f).replace(tzinfo=datetime.timezone.utc).timestamp()
        except ValueError:
            pass
    try:
        return datetime.datetime.fromisoformat(v.replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


def sp_rows(data):
    """Streams from one Spotify JSON file: [ts, artist, track, album, ms, skipped]. Podcasts/videos are skipped."""
    out = []
    if not isinstance(data, list):
        return out
    for r in data:
        if not isinstance(r, dict):
            continue
        if "ms_played" in r:                                  # Extended streaming history
            a, t = r.get("master_metadata_album_artist_name"), r.get("master_metadata_track_name")
            ts, ms, al = _sp_ts(r.get("ts")), r.get("ms_played"), r.get("master_metadata_album_album_name") or ""
            sk = bool(r.get("skipped"))
        elif "msPlayed" in r:                                 # Account data (last year)
            a, t = r.get("artistName"), r.get("trackName")
            ts, ms, al, sk = _sp_ts(r.get("endTime")), r.get("msPlayed"), "", False
        else:
            continue
        if not a or not t or ts is None or not isinstance(ms, (int, float)):
            continue
        out.append([int(ts), a, t, al, int(ms), sk])
    return out


def sp_parse(raw):
    """Streams from an uploaded .zip (Spotify's download) or a single .json file from it."""
    if raw[:2] == b"PK":
        import io
        import zipfile
        out = []
        try:
            z = zipfile.ZipFile(io.BytesIO(raw))
        except zipfile.BadZipFile:
            raise ValueError("That zip file looks damaged. Try downloading it again from Spotify's email.")
        files = []
        for n in z.namelist():
            low = n.lower().replace("\\", "/")
            base = low.rsplit("/", 1)[-1]
            if base.endswith(".json") and "__macosx" not in low and not base.startswith(".") \
                    and "video" not in base and "podcast" not in base:
                files.append((0 if "streaming" in base else 1, n))
        for pri in (0, 1):          # the streaming history files; any other JSON only if those gave nothing
            for _, n in (f for f in files if f[0] == pri):
                try:
                    out += sp_rows(json.loads(z.read(n).decode("utf-8-sig")))
                except Exception:
                    log("spotify import: skipped", n)
            if out:
                break
        return out
    try:
        return sp_rows(json.loads(raw.decode("utf-8-sig")))
    except Exception:
        raise ValueError("That isn't a file from Spotify's data download. Upload the .zip from Spotify's email.")


def sp_load_streams(uid):
    f, _ = sp_paths(uid)
    try:
        return json.loads(gzip.decompress(open(f, "rb").read()))
    except FileNotFoundError:
        return []


def sp_import(uid, raw):
    new = sp_parse(raw)
    if not new:
        raise ValueError("No songs found in that file. It should be the .zip from Spotify's \"your data is ready\" "
                         "email (Account data or Extended streaming history).")
    old = sp_load_streams(uid)
    old_plays = (sp_summary(uid) or {}).get("plays", 0)
    # The same stream can come in both packages (account data has minutes, extended has seconds): one per minute
    seen, merged = set(), []
    for r in sorted(old + new, key=lambda r: (r[0], -len(r[3] or ""))):
        m, a, t = r[0] // 60, norm(r[1]), norm(r[2])
        if any((m + dm, a, t) in seen for dm in (-1, 0, 1)):   # minutes may be rounded differently
            continue
        seen.add((m, a, t)); merged.append(r)
    f, sf = sp_paths(uid)
    open(f + ".tmp", "wb").write(gzip.compress(json.dumps(merged, ensure_ascii=False, separators=(",", ":")).encode()))
    os.replace(f + ".tmp", f)
    summ = sp_summarize(merged)
    json.dump(summ, open(sf + ".tmp", "w"), ensure_ascii=False)
    os.replace(sf + ".tmp", sf)
    _sp_cache.pop(uid, None)
    log("spotify import[%s]: +%d streams in the file, %d total" % (uid, len(new), len(merged)))
    return summ, summ["plays"] - old_plays


def sp_summarize(streams):
    """Artists and songs ranked by listening time, recent years counting more (1-year half-life).
    A stream under 30 s counts as a skip."""
    now = time.time()
    arts, trks = {}, {}
    for ts, a, t, al, ms, sk in streams:
        w = ms / 60000.0 * 0.5 ** (max(now - ts, 0) / 86400 / 365)
        x = arts.setdefault(norm(a), {"name": a, "plays": 0, "skips": 0, "mins": 0.0, "w": 0.0})
        x["mins"] += ms / 60000.0; x["w"] += w
        if ms < 30000:
            x["skips"] += 1
            continue
        x["plays"] += 1
        y = trks.setdefault(norm(a) + "|" + _title_key(t), {"a": a, "t": t, "plays": 0, "w": 0.0})
        y["plays"] += 1; y["w"] += w
    top_a = sorted(arts.items(), key=lambda kv: -kv[1]["w"])[:300]
    return {"at": int(now), "streams": len(streams),
            "plays": sum(x["plays"] for x in arts.values()),
            "first": min((r[0] for r in streams), default=0), "last": max((r[0] for r in streams), default=0),
            "hours": round(sum(x["mins"] for x in arts.values()) / 60),
            "extended": any(r[3] for r in streams),
            "artists": [dict(v, k=k, mins=round(v["mins"]), w=round(v["w"], 2)) for k, v in top_a],
            "tracks": [dict(v, w=round(v["w"], 2)) for v in sorted(trks.values(), key=lambda v: -v["w"])[:300]]}


def sp_summary(uid):
    """The profile's imported Spotify summary, or None."""
    _, sf = sp_paths(uid)
    try:
        m = os.path.getmtime(sf)
    except OSError:
        return None
    hit = _sp_cache.get(uid)
    if not hit or hit[0] != m:
        hit = _sp_cache[uid] = (m, json.load(open(sf)))
    return hit[1]


def sp_remove(uid):
    for f in sp_paths(uid):
        try:
            os.remove(f)
        except FileNotFoundError:
            pass
    _sp_cache.pop(uid, None)


def sp_fade(summ, now):
    """Like the old snapshot: the import fades (90-day half-life from its last stream) as plays here take over."""
    return 0.5 ** (max(now - summ["last"], 0) / 86400 / 90)


def user_slug(name):
    base = norm(name)[:24] or "user"
    k, i = base, 2
    while k in state["users"]:
        k, i = "%s%d" % (base, i), i + 1
    return k


# ---------------------------------------------------------------- library
_lib = {"ts": 0, "data": None, "gz": None}
_uid = [None]


def user_id():
    if not _uid[0]:
        users = jf("/Users")
        _uid[0] = users[0]["Id"]
    return _uid[0]


def build_library():
    gone = trashed_ids()     # deleted here; Jellyfin drops them at its next scan
    items = jf("/Users/%s/Items?IncludeItemTypes=Audio&Recursive=true&Limit=20000"
               "&Fields=Genres,DateCreated,ProductionYear,ParentIndexNumber,MediaSources,Path"
               "&EnableUserData=true" % user_id())["Items"]
    items = [s for s in items if s["Id"] not in gone]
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
        if s.get("Path"):
            _path[s["Id"]] = s["Path"]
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


def taste(uid=DEFAULT_USER):
    """Artist scores for one profile. Their plays here (and skips) dominate over time; the frozen Spotify
    snapshot (only for the profile it belongs to) is a starting point that fades out."""
    d, by_id, by_artist = lib_index()
    names = {}
    score = collections.Counter()
    now = time.time()
    # 1) Spotify: the profile's imported history if there is one, else (franco) the Dec 13 top-lists snapshot
    imp = sp_summary(uid)
    if imp and imp["artists"]:
        fade, wmax = sp_fade(imp, now), imp["artists"][0]["w"] or 1
        for x in imp["artists"][:100]:
            names.setdefault(x["k"], x["name"])
            n = x["plays"] + x["skips"]
            score[x["k"]] += 13 * math.sqrt(max(x["w"], 0) / wmax) * (1 - 0.5 * x["skips"] / n if n else 1) * fade
    try:
        if imp or not user(uid).get("spotify"):
            raise LookupError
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
    for p in read_plays(uid):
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
    # 3) Plays from other Jellyfin clients (Finamp etc.): only the part this app didn't log (anyone's).
    #    There is one Jellyfin account, so those count for the default profile only.
    if uid == DEFAULT_USER:
        mine = collections.Counter(p.get("id") for p in read_plays() if p.get("secs", 0) >= 30)
        for s in d["songs"]:
            extra = s["jfp"] - mine.get(s["id"], 0)
            if extra > 0:
                score[s["ak"]] += 0.5 * extra; names.setdefault(s["ak"], s["a"])
    # 4) Thumbs
    for k, r in ratings(uid).items():
        names.setdefault(k, r["name"])
        score[k] += 8 if r["v"] > 0 else -100
    # 5) Albums and songs you like or don't: they move their artist, less than an artist thumb
    for alk, r in user(uid)["albums"].items():
        k = alk.split("|")[0]
        names.setdefault(k, r.get("a") or k)
        score[k] += 3 if r["v"] > 0 else -2
    per = collections.Counter()
    for sid in user(uid)["playlists"].get("Liked songs", []):
        sg = by_id.get(sid)
        if sg:
            per[sg["ak"]] += 1.5
    for sid, r in user(uid)["songs"].items():
        sg = by_id.get(sid)
        k = sg["ak"] if sg else norm(r.get("a", ""))
        if k:
            per[k] -= 1
    for k, v in per.items():
        score[k] += max(-4, min(6, v))
    return score, names


# ---------------------------------------------------------------- discover
_discs = {}   # uid -> {"ts", "data", "running", "plays_at"}


def disc_file(uid):
    return DISCOVER if uid == DEFAULT_USER else os.path.join(DATA, "discover-%s.json" % re.sub(r"[^a-z0-9]", "", uid))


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


def compute_discover(uid=DEFAULT_USER):
    t0 = time.time()
    d, by_id, by_artist = lib_index()
    score, names = taste(uid)
    have = set(by_artist)
    try:
        for a in lidarr("/artist"):
            have.add(norm(a["artistName"]))
    except Exception:
        pass
    disliked = {k for k, r in ratings(uid).items() if r["v"] < 0}
    seeds = [k for k, v in score.most_common(40) if v > 0][:12]
    if len(seeds) < 6:   # new profile, little played yet: fill up with the artists the library has most of
        for k, v in sorted(by_artist.items(), key=lambda kv: -len(kv[1])):
            if len(seeds) >= 6:
                break
            if k not in disliked and k not in seeds:
                seeds.append(k); names.setdefault(k, v[0]["a"])
    liked = {k for k, r in ratings(uid).items() if r["v"] > 0}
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
                 and k + "|" + norm_album(x["title"]) not in wanted
                 and (user(uid)["albums"].get(k + "|" + norm_album(x["title"])) or {}).get("v", 0) >= 0]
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
    out = {"ts": int(time.time()), "rows": rows, "radio": radio, "user": uid,
           "top": [{"k": k, "name": names[k], "score": round(score[k], 2)} for k in seeds]}
    f = disc_file(uid)
    json.dump(out, open(f + ".tmp", "w"), ensure_ascii=False)
    os.replace(f + ".tmp", f)
    log("discover[%s]: %d rows in %.0fs, seeds=%s" % (uid, len(rows), time.time() - t0, [names[k] for k in seeds[:6]]))
    return out


def discover(uid=DEFAULT_USER, kick=False):
    _disc = _discs.setdefault(uid, {"ts": 0, "data": None, "running": False, "plays_at": 0})
    if _disc["data"] is None:
        try:
            _disc["data"] = json.load(open(disc_file(uid)))
            _disc["ts"] = _disc["data"].get("ts", 0)
        except Exception:
            pass
    stale = time.time() - _disc["ts"] > 6 * 3600
    n_plays = len(read_plays(uid))
    if not _disc["plays_at"]:
        _disc["plays_at"] = n_plays
    if (kick or stale or _disc["data"] is None or n_plays - _disc["plays_at"] >= 25) and not _disc["running"]:
        _disc["running"] = True

        def run():
            try:
                _disc["data"] = compute_discover(uid); _disc["ts"] = time.time(); _disc["plays_at"] = n_plays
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
        if w["status"] in ("done", "not_found", "check") or w.get("cancelled"):
            continue
        if w.get("direct"):
            if not someone_watching():
                try:
                    changed |= direct_step(w)
                except Exception as e:
                    log("direct %s - %s: %s" % (w["artist"], w["album"], e))
            continue
        try:
            had = w.get("lidarr_artist")
            a, added = resolve_artist(w)
            if not a:
                if not go_direct(w, "no such artist"):
                    w.update(status="not_found", note="Lidarr has no artist called %s" % w["artist"])
                changed = True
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
                    if not go_direct(w, "no such album" if albums else "no albums for the artist"):
                        w.update(status="not_found", note="Lidarr doesn't list this album" if albums
                                 else "Lidarr has no albums for %s" % a["artistName"])
                    changed = True
                    continue
            if w.get("ai_verify"):
                dzt = dz_tracks(w)
                ov = track_overlap(dzt, lidarr_tracks(match["id"])) if dzt else None
                w.pop("ai_verify"); changed = True
                if ov is not None and ov < 0.5:
                    log("want %s - %s: AI pick %s rejected, track lists %d%% alike" % (w["artist"], w["album"], match["title"], ov * 100))
                    w.pop("mb_album", None)
                    if not go_direct(w, "closest was %s, %d%% same songs" % (match["title"], ov * 100)):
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
        if str(i).startswith("pc:"):
            it = podcasts.cast_item(i)
            if it:
                out.append(it)
            continue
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


_FOLDER_NOISE = re.compile(r"\d+|flac|mp3|m4a|kbps|v0|cd|remaster(ed)?|reissue|khz|bit|web|lp|album|deluxe|edition|disco")


def _self_titled_leaf(leaf, want_artist):
    """'[1972] Lô Borges', 'Lô Borges - Lô Borges (1972) [FLAC]' yes; 'Lô Borges - O Trem Azul' no (leaf is normed)."""
    if want_artist not in leaf:
        return False
    rest = _FOLDER_NOISE.sub("", leaf.replace(want_artist, "", 1))
    return rest == "" or want_artist in rest


def _slsk_browse_full(res, w, want_album, want_artist, n=6):
    """Results of a song-title search list one file per folder: open the best-looking album folders to see them whole."""
    cands, seen = [], set()
    for r in res:
        for f in r.get("files", []):
            if not f["filename"].lower().endswith(AUDIO):
                continue
            d = _dirname(f["filename"])
            leaf = norm(d.replace("\\", "/").rsplit("/", 1)[-1])
            if (r["username"], d) in seen or not want_album or want_album not in norm(d) or is_live_folder(d, [], w):
                continue
            if want_album == want_artist and not _self_titled_leaf(leaf, want_artist):
                continue
            seen.add((r["username"], d))
            cands.append(((1 if r.get("hasFreeUploadSlot") else 0), r.get("uploadSpeed") or 0, r, d))
    out = []
    for _, _, r, d in sorted(cands, key=lambda c: (-c[0], -c[1]))[:n]:
        try:
            dirs = slskd("/users/%s/directory" % up.quote(r["username"]), "POST", {"directory": d}, timeout=45) or []
        except Exception as e:
            log("slsk browse %s %s: %s" % (r["username"], d[-40:], e))
            continue
        sep = "\\" if "\\" in d else "/"
        files = []
        for dd in dirs if isinstance(dirs, list) else [dirs]:
            if dd.get("name") != d:
                continue
            for f in dd.get("files", []):
                br = next((a.get("value") for a in f.get("attributes") or [] if a.get("type") in (0, "BitRate")), None)
                files.append({"filename": d + sep + f["filename"], "size": f.get("size", 0), "bitRate": br})
        if files:
            out.append({"username": r["username"], "files": files, "hasFreeUploadSlot": r.get("hasFreeUploadSlot"),
                        "queueLength": r.get("queueLength", 0), "uploadSpeed": r.get("uploadSpeed", 0)})
    log("slsk %s - %s: opened %d folders found by song title" % (w["artist"], w["album"], len(out)))
    return out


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
    fallback = False
    if not res:
        fallback = True
        # Soulseek answers nothing at all to some words (any search with "Borges", the phrase "Milton Nascimento"),
        # though folders with those names are shared. Search without the artist: the album title, then two of its
        # song titles; the folder rules below still require the artist/album in the folder name.
        alts = []
        if norm_album(w["album"]) != norm(w["artist"]) and len(album_q.split()) >= 2:
            alts.append(re.sub(r"[^\w\s]", " ", album_q))
        titles = [t for t in (dz_tracks(w) or (lidarr_tracks(match["id"]) if match else [])) if t]
        titles = sorted({re.sub(r"[\(\[].*?[\)\]]", " ", t).strip() for t in titles}, key=lambda t: -len(t.split()))
        alts += [re.sub(r"[^\w\s]", " ", t) for t in titles if len(t.split()) >= 2][:2]
        for alt in alts:
            alt = " ".join(alt.split())
            r2 = _slsk_search(alt)
            if not r2:
                r2 = _slsk_search(unicodedata.normalize("NFKD", alt).encode("ascii", "ignore").decode())
            log("slsk %s - %s: no answer for %r, tried %r: %d responses" % (w["artist"], w["album"], q, alt, len(r2)))
            res += r2
            if len(res) >= 20:
                break
    want_album, want_artist = norm_album(w["album"]), norm(w["artist"])
    if fallback and res:
        res = res + _slsk_browse_full(res, w, want_album, want_artist)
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
            if want_album == want_artist and not _self_titled_leaf(leaf, want_artist):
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
        # the only complaints are Lidarr's own 80 % album-match score and/or "Has missing tracks" (its release of the
        # album lists a bonus track the folder lacks): the files are already matched to exactly this album and its
        # tracks, so take them. Lô Borges 1972 scored 78 % (composer names in the titles); Cordel's Palhaço (17 of
        # 18) and Banda Eddie's Carnaval no Inferno (10 of 11, 74.6 %) were rejected only for these until 2026-12-28.
        return all(("not close enough" in (x.get("reason") or "")) or ("missing tracks" in (x.get("reason") or "").lower())
                   for x in rj)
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


# ---------------------------------------------------------------- albums Lidarr doesn't list (direct)
# Compilations, reissues and recent albums missing from MusicBrainz (Erasmo 80, CSNZ, The Moon 1111...): Lidarr can't
# search or import them, so these come from Soulseek straight into the music folder, checked against the album's
# Deezer track list, and Jellyfin picks them up. Needs the media disk mounted at /media (docker-compose).
MEDIA = os.environ.get("MEDIA_DIR", "/media")
SLSK_LOCAL = MEDIA + "/complete/slskd"
MUSIC_LOCAL = MEDIA + "/music"
DIRECT_MAX = 4
_TRACKNO = re.compile(r"^\s*(cd\s*\d+\s*)?[\[(]?\d{1,3}[\])]?\s*([-._)]\s*)?", re.I)


def _file_titles(names, artist, album=""):
    """Song titles from file names: "01 - Song", "Artist - 01 - Song", "Artist - Album - 01 - Song"..."""
    out = []
    ka, kal = norm(artist), norm_album(album)
    for n in names:
        t = _TRACKNO.sub("", os.path.splitext(n)[0])
        parts = [x for x in re.split(r"\s+[-–]\s+", t) if x.strip()]
        keep = []
        for i, x in enumerate(parts):
            k = norm(x)
            if i < len(parts) - 1 and (re.fullmatch(r"\s*\d{1,3}\s*", x) or k == ka or (kal and (k == kal or norm_album(x) == kal
                                       or (len(kal) > 4 and kal in k and len(k) - len(kal) <= 3)))):
                continue        # a leading artist, album or track-number segment
            keep.append(x)
        out.append(_TRACKNO.sub("", " - ".join(keep)).strip() if keep else t.strip())
    return out


def direct_verify(w, names):
    """(ok, overlap): the files are this album when their titles cover most of its Deezer track list."""
    dzt = dz_tracks(w)
    if not dzt or not names:
        return False, 0.0
    ov = track_overlap(dzt, _file_titles(names, w["artist"], w["album"]))
    return ov >= 0.6 and len(names) >= max(3, int(len(dzt) * 0.7)), ov


def _safe(n):
    return re.sub(r'[\\/:*?"<>|]+', " ", n).strip(" .") or "Unknown"


def direct_place(w, src):
    """Move a verified folder's audio (and cover) into Artist/Album (Year)/ in the music library."""
    import shutil
    year = ""
    try:
        year = ((dz("/album/%d" % int(w["dz"])) or {}).get("release_date") or "")[:4]
    except Exception:
        pass
    dest = os.path.join(MUSIC_LOCAL, _safe(w["artist"]), _safe(w["album"]) + (" (%s)" % year if year else ""))
    os.makedirs(dest, exist_ok=True)
    st = os.stat(MUSIC_LOCAL)
    for d in (os.path.dirname(dest), dest):
        try:
            os.chown(d, st.st_uid, st.st_gid)
        except Exception:
            pass
    n = 0
    for f in sorted(os.listdir(src)):
        if f.lower().endswith(AUDIO + (".jpg", ".jpeg", ".png")) and not os.path.exists(os.path.join(dest, f)):
            shutil.move(os.path.join(src, f), os.path.join(dest, f)); n += f.lower().endswith(AUDIO)
    try:
        os.rmdir(src)
    except OSError:
        pass
    w.update(status="done", done_ts=time.time(), progress=None, note="Added to the music folder (Lidarr doesn't list it)",
             direct_path=dest)
    _rescan_pending[0] = True
    log("direct: %s - %s: %d files -> %s" % (w["artist"], w["album"], n, dest))


def _audio_in(path):
    try:
        return sorted(f for f in os.listdir(path) if f.lower().endswith(AUDIO))
    except OSError:
        return []


def direct_step(w):
    """Advance one request for an album Lidarr doesn't list. Returns True if the want changed."""
    if not os.path.isdir(MUSIC_LOCAL) or not os.path.isdir(SLSK_LOCAL):
        return False
    now = time.time()
    job = w.get("slsk")
    if not job:
        # already in the library (another request, or it came in some other way)?
        _, _, by_artist = lib_index()
        have = [s["t"] for s in by_artist.get(norm(w["artist"]), [])]
        dzt = dz_tracks(w)
        if dzt and have and track_overlap(dzt, have) * max(len(dzt), len(have)) >= 0.8 * len(dzt):
            w.update(status="done", done_ts=now, note="Already in your library", progress=None)
            return True
        # a folder downloaded earlier (and rejected by Lidarr) that is this album
        tried_local = set(w.get("direct_local_tried", []))
        want_al = norm_album(w["album"])
        for d in sorted(os.listdir(SLSK_LOCAL)):
            p = os.path.join(SLSK_LOCAL, d)
            if p in tried_local or not want_al or want_al not in norm(d) or not os.path.isdir(p):
                continue
            ok, ov = direct_verify(w, _audio_in(p))
            if ok:
                direct_place(w, p)
                return True
            w.setdefault("direct_local_tried", []).append(p)
            log("direct: %s - %s: %s doesn't match (%d%%)" % (w["artist"], w["album"], d[-60:], ov * 100))
        active = sum(1 for x in state["wants"] if x.get("slsk") and x["status"] == "downloading"
                     and not x["slsk"].get("imported"))
        if active >= SLSK_MAX_ACTIVE:
            return False
        if len(w.get("slsk_tried", [])) >= DIRECT_MAX:
            w.update(status="not_found", note="Not in Lidarr's catalogue, and no right copy on Soulseek (%d tries)" % DIRECT_MAX)
            return True
        if w.get("slsk_searched") and now - w["slsk_searched"] < 6 * 3600:
            return False
        w["slsk_searched"] = now
        best, nres = slsk_find(w, len(dzt), None)
        if not best:
            w["note"] = "Not in Lidarr's catalogue; not on Soulseek yet (%d people answered), retrying in 6 h" % nres
            log("direct: nothing for %s - %s (%d responses)" % (w["artist"], w["album"], nres))
            return True
        _, user, d, files = best
        slskd("/transfers/downloads/" + up.quote(user), "POST", [{"filename": f["filename"], "size": f["size"]} for f in files])
        w.update(status="downloading", note="", slsk={"user": user, "dir": d, "n": len(files), "ts": now,
                                                      "bytes": sum(f["size"] for f in files), "last": now, "done_b": 0})
        log("direct: %s - %s <- %s (%d files) %s" % (w["artist"], w["album"], user, len(files), d[-60:]))
        return True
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
    if files and len(ok) == len(files):
        p = SLSK_LOCAL + "/" + job["dir"].replace("\\", "/").rsplit("/", 1)[-1]
        good, ov = direct_verify(w, _audio_in(p))
        if good:
            w.pop("slsk", None)
            direct_place(w, p)
            return True
        w.setdefault("slsk_tried", []).append({"user": job["user"], "dir": job["dir"], "why": "wrong files"})
        w.setdefault("direct_local_tried", []).append(p)
        w.pop("slsk", None); w.update(status="searching", slsk_searched=0, progress=None,
                                      note="Last download wasn't the right album, trying another source")
        log("direct: %s - %s: files don't match the track list (%d%%), trying another source" % (w["artist"], w["album"], ov * 100))
        return True
    if bad or now - job.get("last", job["ts"]) > 1800 or (not files and now - job["ts"] > 600):
        for f in files:
            try:
                slskd("/transfers/downloads/%s/%s?remove=true" % (up.quote(job["user"]), f["id"]), "DELETE")
            except Exception:
                pass
        w.setdefault("slsk_tried", []).append({"user": job["user"], "dir": job["dir"], "why": "failed" if bad else "stalled"})
        w.pop("slsk", None); w.update(status="searching", slsk_searched=0, progress=None)
        log("direct: %s - %s from %s %s, trying another source" % (w["artist"], w["album"], job["user"], "failed" if bad else "stalled"))
        return True
    return False


def go_direct(w, why):
    """Lidarr can't get this album: fetch it straight from Soulseek (needs the Deezer album to check against)."""
    if not w.get("dz") or not os.path.isdir(MUSIC_LOCAL):
        return False
    w.update(direct=True, status="searching", slsk_searched=0, progress=None,
             note="Not in Lidarr's catalogue (%s): looking on Soulseek" % why)
    for k in ("slsk", "slsk_tried", "ai_slsk_n", "lidarr_album", "lidarr_title", "mb_album", "loose_ok"):
        w.pop(k, None)
    log("want %s - %s: going direct (%s)" % (w["artist"], w["album"], why))
    return True


def _lidarr_drop_queue(aid):
    n = 0
    for r in (lidarr("/queue?pageSize=200") or {}).get("records", []):
        if r.get("albumId") == aid:
            lidarr("/queue/%d?removeFromClient=true&blocklist=false" % r["id"], "DELETE"); n += 1
    return n


def want_cancel(w):
    """Stop a request for good: its torrent leaves Lidarr's queue and qBittorrent, Lidarr stops
    looking for the album, and its Soulseek transfers are cancelled. Files already in the
    library are left alone."""
    w["cancelled"] = True
    out = []
    aid = w.get("lidarr_album")
    if aid:
        try:
            lidarr("/album/monitor", "PUT", {"albumIds": [aid], "monitored": False}); out.append("lidarr unmonitored")
        except Exception as e:
            log("cancel %s - %s: unmonitor: %s" % (w["artist"], w["album"], e))
        try:
            n = _lidarr_drop_queue(aid)
            if n: out.append("%d torrent(s) removed" % n)
        except Exception as e:
            log("cancel %s - %s: queue: %s" % (w["artist"], w["album"], e))
        def late():     # an AlbumSearch already running can still grab something after this
            try:
                n = _lidarr_drop_queue(aid)
                if n: log("cancel %s - %s: removed %d late torrent(s)" % (w["artist"], w["album"], n))
            except Exception as e:
                log("cancel late sweep: %s" % e)
        threading.Timer(120, late).start()
    job = w.get("slsk")
    if job and job.get("user"):
        try:
            tr = slskd("/transfers/downloads/" + up.quote(job["user"])) or {}
            files = [f for dd in tr.get("directories", []) if dd["directory"] == job.get("dir") for f in dd.get("files", [])]
            for f in files:
                for q in ("", "?remove=true"):
                    try:
                        slskd("/transfers/downloads/%s/%s%s" % (up.quote(job["user"]), f["id"], q), "DELETE")
                    except Exception:
                        pass
            if files: out.append("%d soulseek file(s) cancelled" % len(files))
        except Exception as e:
            log("cancel %s - %s: slskd: %s" % (w["artist"], w["album"], e))
    log("cancelled request %s - %s (%s): %s" % (w["artist"], w["album"], w.get("status"), ", ".join(out) or "nothing running"))
    return out


def wants_loop():
    while True:
        try:
            process_wants()
            trash_purge()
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

    def who(self, explicit=False):
        """The profile of this request: ?u=, X-Music-User header or the "mu" cookie (set by the profile picker).
        No (valid) profile -> the default user, so the Android app and the playlist sync keep working.
        explicit=True: None when the request didn't name a valid profile."""
        u = up.parse_qs(up.urlparse(self.path).query).get("u", [""])[0] or self.headers.get("X-Music-User") or ""
        if not u:
            for part in (self.headers.get("Cookie") or "").split(";"):
                k, _, v = part.strip().partition("=")
                if k == "mu":
                    u = up.unquote(v)
        if u in state["users"]:
            return u
        return None if explicit else DEFAULT_USER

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
        if p.startswith("/pc/") or p.startswith("/api/podcasts"):
            return podcasts.get(self, p, q)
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
            return self.send(200, home(self.who()))
        if p == "/api/discover":
            return self.send(200, discover(self.who(), kick=q.get("refresh") == "1"))
        if p == "/api/artist":
            return self.send(200, artist_info(q.get("name", ""), q.get("dz"), self.who()))
        if p == "/api/users":
            with lock:
                return self.send(200, users_list())
        if p == "/api/spotify":
            return self.send(200, spotify_status(self.who()))
        if p == "/api/dzalbum":
            return self.send(200, dz_album(int(q.get("id", "0"))))
        if p == "/api/search":
            return self.send(200, online_search(q.get("q", "")))
        if p == "/api/state":
            uid = self.who()
            with lock:
                me = user(uid)
                return self.send(200, {"me": uid, "name": me["name"], "chosen": self.who(True) is not None,
                                       "users": users_list(),
                                       "ratings": me["ratings"], "playlists": me["playlists"],
                                       "albumRatings": me["albums"], "songRatings": me["songs"],
                                       "trash": trash_list(), "plRuns": smartmix.playlist_status(uid),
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
        if p == "/api/spotify/import":       # raw file upload (.zip or .json), merged into what's there
            n = int(self.headers.get("Content-Length") or 0)
            if not n:
                return self.send(400, {"error": "No file received"})
            if n > SPOTIFY_MAX:
                return self.send(413, {"error": "That file is too big (over 400 MB)"})
            raw = self.rfile.read(n)
            uid = self.who()
            try:
                with _sp_lock:
                    summ, added = sp_import(uid, raw)
            except ValueError as e:
                return self.send(400, {"error": str(e)})
            with lock:
                user(uid).pop("spotify_req", None); save_state(state)
            discover(uid, kick=True)
            return self.send(200, {"ok": True, "added": added, "status": spotify_status(uid)})
        b = self.body()
        if p.startswith("/api/podcasts"):
            return podcasts.post(self, p, b)
        if p == "/api/users":
            # {op: "create", name} | {op: "rename", id, name}
            name = re.sub(r"\s+", " ", b.get("name") or "").strip()[:30]
            if not name:
                return self.send(400, {"error": "A name, please"})
            with lock:
                dup = next((x["name"] for k, x in state["users"].items()
                            if x["name"].lower() == name.lower() and k != b.get("id")), None)
                if dup:
                    return self.send(400, {"error": "There's already a profile called " + dup})
                if b.get("op") == "create":
                    uid = user_slug(name)
                    state["users"][uid] = {"name": name, "ratings": {}, "playlists": {}, "created": time.time()}
                elif b.get("op") == "rename" and b.get("id") in state["users"]:
                    uid = b["id"]; state["users"][uid]["name"] = name
                else:
                    return self.send(400, {"error": "unknown op"})
                save_state(state)
                return self.send(200, {"ok": True, "id": uid, "users": users_list()})
        if p == "/api/spotify/requested":
            # {} = "I've asked Spotify" (remember when, to show the wait); {clear: true} = forget it
            with lock:
                u = user(self.who())
                if b.get("clear"):
                    u.pop("spotify_req", None)
                else:
                    u["spotify_req"] = {"ts": int(time.time()), "kind": b.get("kind") or ""}
                save_state(state)
            return self.send(200, spotify_status(self.who()))
        if p == "/api/spotify/remove":
            with _sp_lock:
                sp_remove(self.who())
            discover(self.who(), kick=True)
            return self.send(200, spotify_status(self.who()))
        if p == "/api/cast/queue":
            # {device, ids (in play order), pos, t, force}
            with lock:   # the speaker logs its plays without a profile: they are this one's
                if state.get("cast_user") != self.who():
                    state["cast_user"] = self.who(); save_state(state)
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
            why = b.get("why", "")
            if str(b.get("id") or "").startswith("pc:"):   # a podcast episode (the speaker reports it like a song)
                podcasts.cast_played(b["id"], why)
                return self.send(200, {"ok": True})
            uid = self.who(True) or (state.get("cast_user") if why.startswith("cast-") else None) or DEFAULT_USER
            rec = {"ts": time.time(), "id": b.get("id"), "secs": round(float(b.get("secs", 0)), 1),
                   "dur": int(b.get("dur") or 0), "a": b.get("a", ""), "why": why,
                   "u": uid if uid in state["users"] else DEFAULT_USER}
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
                rs = ratings(self.who())
                if v:
                    rs[norm(name)] = {"name": name, "v": v}
                else:
                    rs.pop(norm(name), None)
                save_state(state)
            return self.send(200, {"ok": True})
        if p == "/api/rate/album":
            # {k: album key, name, a: artist, v: 1|-1|0}
            k, v = (b.get("k") or "")[:200], int(b.get("v", 0))
            if not k and b.get("a") and b.get("name"):     # an album not in the library (Discover)
                k = norm(b["a"]) + "|" + norm_album(b["name"])
            if not k:
                return self.send(400, {"error": "album key required"})
            with lock:
                al = user(self.who())["albums"]
                if v:
                    al[k] = {"name": b.get("name", ""), "a": b.get("a", ""), "v": 1 if v > 0 else -1}
                else:
                    al.pop(k, None)
                save_state(state)
            return self.send(200, {"ok": True})
        if p == "/api/rate/song":
            # {id, v: -1|0}: "not for me" (a like is the Liked songs playlist)
            sid, v = re.sub(r"[^0-9a-f]", "", b.get("id") or ""), int(b.get("v", 0))
            _, by_id, _ = lib_index()
            sg = by_id.get(sid)
            with lock:
                u = user(self.who())
                if v < 0:
                    u["songs"][sid] = {"t": sg["t"] if sg else "", "a": sg["a"] if sg else "", "v": -1}
                    if sid in u["playlists"].get("Liked songs", []):
                        u["playlists"]["Liked songs"].remove(sid)
                else:
                    u["songs"].pop(sid, None)
                save_state(state)
                return self.send(200, {"ok": True, "playlists": u["playlists"]})
        if p == "/api/delete":
            # {kind: song|album|artist, id | k}: files go to the trash (30 days), for everyone
            try:
                with _trash_lock:
                    ent = trash_delete(b.get("kind"), b.get("id") or b.get("k") or "", self.who())
            except ValueError as e:
                return self.send(400, {"error": str(e)})
            return self.send(200, {"ok": True, "entry": trash_public(ent), "trash": trash_list()})
        if p == "/api/restore":
            try:
                with _trash_lock:
                    trash_restore(b.get("tid") or "")
            except ValueError as e:
                return self.send(400, {"error": str(e)})
            return self.send(200, {"ok": True, "trash": trash_list()})
        if p == "/api/playlist":
            op, name = b.get("op"), (b.get("name") or "").strip()[:80]
            with lock:
                pls = user(self.who())["playlists"]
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
                    smartmix.playlist_renamed(self.who(), name, b["to"].strip()[:80])
                save_state(state)
                return self.send(200, {"ok": True, "playlists": pls})
        if p in ("/api/playlist/refresh", "/api/playlist/undo", "/api/mixes/suggest", "/api/mixes/hide"):
            uid = self.who()
            try:
                if p == "/api/playlist/refresh":
                    r = smartmix.playlist_refresh(uid, (b.get("name") or "").strip())
                elif p == "/api/playlist/undo":
                    r = smartmix.playlist_undo(uid, int(b.get("run") or 0))
                elif p == "/api/mixes/suggest":
                    r = smartmix.mixes_suggest(uid)
                else:
                    smartmix.mix_hide(uid, int(b.get("id") or 0)); r = {}
            except ValueError as e:
                return self.send(400, {"error": str(e)})
            return self.send(200, dict(r, ok=True))
        if p == "/api/want":
            artist, album = b.get("artist", "").strip(), b.get("album", "").strip()
            if not artist or not album:
                return self.send(400, {"error": "artist and album required"})
            with lock:
                key = norm(artist) + "|" + norm_album(album)
                if not any(w["ak"] + "|" + norm_album(w["album"]) == key for w in state["wants"]):
                    state["wants"].append({"ts": time.time(), "artist": artist, "ak": norm(artist), "album": album,
                                           "dz": b.get("dz"), "cover": b.get("cover", ""), "status": "new",
                                           "by": self.who()})
                    save_state(state)
            _wake.set()
            return self.send(200, {"ok": True})
        if p == "/api/want/cancel":
            with lock:
                hit = [w for w in state["wants"]
                       if w["ak"] == norm(b.get("artist", "")) and w["album"] == b.get("album")]
                state["wants"] = [w for w in state["wants"] if w not in hit]
                save_state(state)
            for w in hit:
                if w.get("status") != "done":
                    want_cancel(w)
            return self.send(200, {"ok": True, "found": len(hit)})
        if p == "/api/want/remove":
            with lock:
                state["wants"] = [w for w in state["wants"]
                                  if not (w["ak"] == norm(b.get("artist", "")) and w["album"] == b.get("album"))]
                save_state(state)
            return self.send(200, {"ok": True})
        self.send(404, {"error": "not found"})


# ---------------------------------------------------------------- views
_sp_lock = threading.Lock()


# ---------------------------------------------------------------- delete: trash on the same disk, 30 days
# The library is shared, so a delete is for everyone. Files are moved (same disk: instant) to
# /media/.music-trash/<tid>/<path under /media>, Lidarr stops monitoring the album(s) so nothing comes back,
# Jellyfin rescans. Restore moves them back and puts Lidarr's monitoring back as it was.
MEDIA = "/media"                      # host /mnt/media (Jellyfin and Lidarr see it as /data)
TRASH = os.path.join(MEDIA, ".music-trash")
TRASH_DAYS = 30
_trash_lock = threading.Lock()
_path = {}                            # song id -> Jellyfin path (/data/music/...), filled by build_library


def trashed_ids():
    return {i for e in state.get("trash", []) for i in e.get("ids", [])}


def _media_path(jf_path):
    """Jellyfin's /data/music/... -> this container's /media/music/...; None if outside the music folder."""
    if not jf_path or not jf_path.startswith("/data/music/"):
        return None
    p = os.path.normpath(MEDIA + jf_path[len("/data"):])
    return p if p.startswith(MEDIA + "/music/") else None


def _owner():
    st = os.stat(os.path.join(MEDIA, "music"))
    return st.st_uid, st.st_gid


def _makedirs(d):
    """mkdir -p, owned like the music folder (Lidarr must still be able to write there)."""
    uid, gid = _owner()
    todo = []
    while d and not os.path.isdir(d):
        todo.append(d); d = os.path.dirname(d)
    for x in reversed(todo):
        os.mkdir(x)
        try:
            os.chown(x, uid, gid)
        except OSError:
            pass


def _has_audio(d):
    for root, _, files in os.walk(d):
        if any(f.lower().endswith(AUDIO + (".wav", ".aac", ".opus", ".alac", ".wma")) for f in files):
            return True
    return False


def trash_delete(kind, key, uid):
    d, by_id, by_artist = lib_index()
    if kind == "song":
        songs = [by_id[key]] if key in by_id else []
        label, sub = (songs[0]["t"], songs[0]["a"] + " · " + songs[0]["al"]) if songs else ("", "")
    elif kind == "album":
        songs = [s for s in d["songs"] if s["alk"] == key]
        label, sub = (songs[0]["al"], songs[0]["a"]) if songs else ("", "")
    elif kind == "artist":
        songs = list(by_artist.get(key, []))
        label, sub = (songs[0]["a"], "%d songs" % len(songs)) if songs else ("", "")
    else:
        raise ValueError("unknown kind")
    if not songs:
        raise ValueError("Not found in the library (already deleted?)")
    files = {}
    for sg in songs:
        mp = _media_path(_path.get(sg["id"]))
        if mp and os.path.isfile(mp):
            files[mp] = sg["id"]
    if not files:
        raise ValueError("Couldn't find the files for this on the disk")
    # whole folders when every song in them goes; else single files. Then parents left with no music.
    moves, by_dir = [], collections.defaultdict(list)
    for f in files:
        by_dir[os.path.dirname(f)].append(f)
    for dr, fs in by_dir.items():
        audio_here = [x for x in os.listdir(dr) if os.path.isfile(os.path.join(dr, x))
                      and x.lower().endswith(AUDIO + (".wav", ".aac", ".opus", ".alac", ".wma"))]
        sub_has = any(_has_audio(os.path.join(dr, x)) for x in os.listdir(dr) if os.path.isdir(os.path.join(dr, x)))
        if len(fs) >= len(audio_here) and not sub_has and dr != os.path.join(MEDIA, "music"):
            moves.append(dr)
        else:
            moves += fs
    tid = "%d-%s" % (time.time() * 1000, kind)
    base = os.path.join(TRASH, tid)
    done = []
    try:
        for src in sorted(set(moves)):
            dst = base + src[len(MEDIA):]
            _makedirs(os.path.dirname(dst))
            os.rename(src, dst); done.append([src, dst])
        # artist (or album) folder that has no music left: move what's left there too (cover, nfo)
        for par in sorted({os.path.dirname(s) for s, _ in done}, key=len, reverse=True):
            if par.startswith(MEDIA + "/music/") and os.path.isdir(par) and not _has_audio(par) \
                    and os.path.dirname(par) == os.path.join(MEDIA, "music"):
                dst = base + par[len(MEDIA):]
                if os.path.exists(dst):            # pieces already moved in: move the rest next to them
                    for x in os.listdir(par):
                        os.rename(os.path.join(par, x), os.path.join(dst, x)); done.append([os.path.join(par, x), os.path.join(dst, x)])
                    os.rmdir(par); done.append([par, None])
                else:
                    _makedirs(os.path.dirname(dst)); os.rename(par, dst); done.append([par, dst])
    except Exception:
        log("delete failed, putting back:", traceback.format_exc())
        _move_back(done)
        raise ValueError("Couldn't move the files (nothing was deleted)")
    lid = lidarr_stop(kind, songs)
    ent = {"tid": tid, "ts": int(time.time()), "by": uid, "kind": kind, "label": label, "sub": sub,
           "img": songs[0].get("img") or "", "ids": [s["id"] for s in songs], "moves": done, "lidarr": lid,
           "n": len(files)}
    with lock:
        state.setdefault("trash", []).append(ent)
        if kind != "song":      # an album request that is gone is no longer "in your library"
            keys = {s["alk"] for s in songs}
            state["wants"] = [w for w in state["wants"]
                              if not (w.get("status") == "done" and w["ak"] + "|" + norm_album(w["album"]) in keys)]
        save_state(state)
    _lib["ts"] = 0          # rebuild without them on the next request
    _rescan_pending[0] = True; _wake.set()
    log("deleted %s %r (%d files) by %s -> %s" % (kind, label, len(files), uid, base))
    return ent


def _move_back(moves):
    for src, dst in reversed(moves):
        try:
            if dst is None:
                _makedirs(src)
            elif os.path.exists(src) and os.path.isdir(src) and os.path.isdir(dst):
                for x in os.listdir(dst):                     # folder came back meanwhile: merge
                    _move_back([[os.path.join(src, x), os.path.join(dst, x)]])
                os.rmdir(dst)
            elif os.path.exists(dst):
                _makedirs(os.path.dirname(src)); os.rename(dst, src)
        except Exception:
            log("move back failed for", src, traceback.format_exc())


def lidarr_stop(kind, songs):
    """Unmonitor the album(s) these files belong to in Lidarr (artist: the artist and all its albums),
    so it doesn't download them again. Matched by file path (Lidarr and Jellyfin both see /data/music/...),
    not by title: the two often name albums differently. Returns what was changed, to undo on restore."""
    out = {"albums": [], "artist": None, "artists": []}
    try:
        paths = {_path.get(s["id"]) for s in songs} - {None}
        for la in lidarr("/artist"):
            ap = (la.get("path") or "").rstrip("/") + "/"
            mine = {p for p in paths if p.startswith(ap)}
            if not mine:
                continue
            if kind == "artist":
                ids = [al["id"] for al in lidarr("/album?artistId=%d" % la["id"]) if al.get("monitored")]
                if la.get("monitored"):
                    lidarr("/artist/%d" % la["id"], "PUT", dict(la, monitored=False, monitorNewItems="none"))
                    out["artist"] = {"id": la["id"], "monitorNewItems": la.get("monitorNewItems") or "all"}
            else:
                alb = {tf["albumId"] for tf in lidarr("/trackfile?artistId=%d" % la["id"]) if tf.get("path") in mine}
                ids = [al["id"] for al in lidarr("/album?artistId=%d" % la["id"]) if al["id"] in alb and al.get("monitored")]
            out["albums"] += ids
            out["artists"].append(la["id"])
        if out["albums"]:
            lidarr("/album/monitor", "PUT", {"albumIds": out["albums"], "monitored": False})
        for aid in out["artists"]:
            lidarr("/command", "POST", {"name": "RescanArtist", "artistId": aid})
    except Exception:
        log("lidarr unmonitor:", traceback.format_exc())
    log("lidarr: unmonitored albums %s%s" % (out["albums"], " and artist %s" % out["artist"]["id"] if out["artist"] else ""))
    return out


def trash_restore(tid):
    ent = next((e for e in state.get("trash", []) if e["tid"] == tid), None)
    if not ent:
        raise ValueError("Not in the trash anymore")
    _move_back(ent["moves"])
    lid = ent.get("lidarr") or {}
    try:
        if lid.get("artist"):
            la = lidarr("/artist/%d" % lid["artist"]["id"])
            lidarr("/artist/%d" % la["id"], "PUT", dict(la, monitored=True, monitorNewItems=lid["artist"]["monitorNewItems"]))
        if lid.get("albums"):
            lidarr("/album/monitor", "PUT", {"albumIds": lid["albums"], "monitored": True})
        for aid in lid.get("artists", []):
            lidarr("/command", "POST", {"name": "RescanArtist", "artistId": aid})
    except Exception:
        log("lidarr re-monitor:", traceback.format_exc())
    try:
        import shutil
        shutil.rmtree(os.path.join(TRASH, tid), ignore_errors=True)   # only empty leftovers by now
    except Exception:
        pass
    with lock:
        state["trash"] = [e for e in state["trash"] if e["tid"] != tid]
        save_state(state)
    _lib["ts"] = 0
    _rescan_pending[0] = True; _wake.set()
    log("restored %s %r" % (ent["kind"], ent["label"]))


def trash_purge():
    """Delete for good what has been in the trash for more than TRASH_DAYS."""
    import shutil
    old = [e for e in state.get("trash", []) if time.time() - e["ts"] > TRASH_DAYS * 86400]
    for e in old:
        shutil.rmtree(os.path.join(TRASH, e["tid"]), ignore_errors=True)
        log("trash: removed for good %s %r" % (e["kind"], e["label"]))
    if old:
        with lock:
            state["trash"] = [e for e in state["trash"] if e not in old]
            save_state(state)


def trash_public(e):
    return {k: e[k] for k in ("tid", "ts", "by", "kind", "label", "sub", "img", "n")} | {
        "until": e["ts"] + TRASH_DAYS * 86400}


def trash_list():
    return [trash_public(e) for e in sorted(state.get("trash", []), key=lambda e: -e["ts"])]


def spotify_status(uid):
    """For the import page: the request date, and a summary of what was imported."""
    d, by_id, by_artist = lib_index()
    u = user(uid)
    out = {"name": u["name"], "req": u.get("spotify_req"), "snapshot": bool(u.get("spotify")), "imported": None}
    summ = sp_summary(uid)
    if summ:
        top = summ["artists"][:50]
        out["imported"] = {k: summ[k] for k in ("at", "streams", "plays", "first", "last", "hours", "extended")}
        out["imported"]["top"] = [{"name": x["name"], "plays": x["plays"], "owned": x["k"] in by_artist}
                                  for x in top[:12]]
        out["imported"]["owned50"] = sum(1 for x in top if x["k"] in by_artist)
        out["imported"]["n50"] = len(top)
    return out


def users_list():
    return [{"id": k, "name": u["name"]} for k, u in sorted(state["users"].items(), key=lambda kv: kv[1].get("created", 0))]


def _title_key(t):
    """'Mahal - Edit', 'Sugar Man (Remastered 2008)' -> 'mahal', 'sugar man'"""
    t = re.sub(r"\s*[\(\[][^\)\]]*[\)\]]", "", t or "")
    t = re.sub(r"\s+-\s+.*$", "", t)
    return norm(t)


def top_played(d, by_artist, plays, n=40, uid=DEFAULT_USER):
    """Songs you play most. Starts from the Spotify top 50 (fading out over ~3 months, like taste()),
    then plays here (30 s or more) and plays from other Jellyfin apps take over."""
    score = collections.Counter()
    now = time.time()
    try:
        imp = sp_summary(uid)
        if imp:
            fade = sp_fade(imp, now)
            items = [(x["a"], x["t"]) for x in imp["tracks"][:100]]
        elif user(uid).get("spotify"):
            sp = json.load(open(SPOTIFY_FILE))
            fade = 0.5 ** ((now - os.path.getmtime(SPOTIFY_FILE)) / 86400 / 90)
            items = [((tr.get("artists") or [{}])[0].get("name", ""), tr.get("name"))
                     for tr in (sp.get("tracks_long") or sp.get("tracks_long_term") or {}).get("items", [])]
        else:
            raise LookupError
        for i, (a, title) in enumerate(items):
            cands = [s for k, songs in by_artist.items() if names_match(a, songs[0]["a"]) for s in songs
                     if _title_key(s["t"]) == _title_key(title)]
            if cands:   # prefer the studio album: oldest year, then the album with most songs
                best = min(cands, key=lambda s: (s["y"] or 9999, -sum(1 for x in by_artist[s["ak"]] if x["alk"] == s["alk"])))
                score[best["id"]] += 6 * (1 - i / max(len(items), 1)) * fade + 1
    except LookupError:
        pass
    except Exception:
        log("top_played spotify", traceback.format_exc())
    mine = collections.Counter()
    for pl in plays:
        if pl.get("secs", 0) >= 30:
            w = 0.5 ** ((now - pl.get("ts", now)) / 86400 / HALF_LIFE_DAYS)
            score[pl.get("id")] += 1.5 * w; mine[pl.get("id")] += 1
    everyone = collections.Counter(p.get("id") for p in read_plays() if p.get("secs", 0) >= 30)
    for s in d["songs"] if uid == DEFAULT_USER else []:   # plays from Finamp etc. that this app didn't log
        extra = s["jfp"] - everyone.get(s["id"], 0)
        if extra > 0:
            score[s["id"]] += 1.0 * extra
    ids = {s["id"] for s in d["songs"]}
    u = user(uid)
    nope = set(u["songs"]) | {s["id"] for s in d["songs"]
                             if (u["albums"].get(s["alk"]) or {}).get("v", 0) < 0
                             or (u["ratings"].get(s["ak"]) or {}).get("v", 0) < 0}
    return [i for i, v in score.most_common() if i in ids and v > 0 and i not in nope][:n]


def home(uid=DEFAULT_USER):
    d, by_id, by_artist = lib_index()
    plays = read_plays(uid)
    recent, seen = [], set()
    for pl in reversed(plays):
        s = by_id.get(pl.get("id"))
        if not s or s["alk"] in seen:
            continue
        seen.add(s["alk"]); recent.append(s["alk"])
        if len(recent) >= 12:
            break
    score, names = taste(uid)
    top_artists = [{"k": k, "name": by_artist[k][0]["a"]} for k, v in score.most_common() if k in by_artist and v > 0][:12]
    if len(top_artists) < 8:
        for k, v in sorted(by_artist.items(), key=lambda kv: -len(kv[1])):
            if all(t["k"] != k for t in top_artists) and (ratings(uid).get(k) or {}).get("v", 0) >= 0:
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
    for s in d["songs"] if uid == DEFAULT_USER else []:   # Jellyfin counts include plays from this app: take the larger
        if s["jfp"] > counts.get(s["id"], 0):
            counts[s["id"]] = s["jfp"]
    return {"recentAlbums": recent, "topArtists": top_artists, "onRepeat": on_repeat, "mixes": mixes,
            "genMixes": smartmix.mixes_list(uid), "mixRun": smartmix.mixes_status(uid),
            "topPlayed": top_played(d, by_artist, plays, uid=uid), "spotify": bool(user(uid).get("spotify") or sp_summary(uid)),
            "spImported": bool(sp_summary(uid)), "spReq": user(uid).get("spotify_req"),
            "plays": len(plays), "counts": dict(counts)}


def artist_info(name, dzid=None, uid=DEFAULT_USER):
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
           "fans": a.get("nb_fan"), "owned": k in by_artist, "rating": (ratings(uid).get(k) or {}).get("v", 0),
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
    smartmix.init(sys.modules[__name__])
    podcasts.init(log, someone_watching, lambda: state.get("cast_user", DEFAULT_USER))
    try:
        library(); discover(DEFAULT_USER)
    except Exception:
        log("warmup:", traceback.format_exc())
    class Server(ThreadingHTTPServer):
        def handle_error(self, request, client_address):
            # a phone closing its connection (locked, app switched) is normal, not a problem to log
            if isinstance(sys.exc_info()[1], (ConnectionResetError, BrokenPipeError, TimeoutError)):
                return
            super().handle_error(request, client_address)
    Server(("0.0.0.0", PORT), H).serve_forever()
