"""Podcasts for Streamnico Music (a sub-tab of Library).

Rules (asked for 2026-12-29):
* Nothing is suggested or downloaded for a profile until it searches a show and listens to it.
  Listening 2+ minutes to an episode (or tapping Follow) makes that profile follow the show.
* Followed shows: new episodes are downloaded automatically. Episodic shows: the 5 newest not yet
  finished. Serial shows (meant to be heard in order): the next 5 from where each follower is.
  Feeds carry no per-episode likes or rankings, so there is no "most liked 5".
* A finished episode's file is deleted 7 days after it was finished.
* Suggestions (Apple Podcasts charts in the genres and language of the shows a profile follows)
  appear only for profiles that follow at least one show.
* Podcast listening never touches the music play log, thumbs or Discover.
* Downloads wait while someone watches a film (the media disk is a USB SMR drive).

Data in /data/podcasts (JSON); audio in /media/podcasts/<show>/ (the Passport).
Search, charts and show info: Apple's public iTunes Search / RSS endpoints (no account).
"""
import email.utils
import hashlib
import html
import json
import os
import re
import threading
import time
import traceback
import urllib.parse as up
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

DIR = "/data/podcasts"
EPS_DIR = os.path.join(DIR, "eps")
IMG_DIR = os.path.join(DIR, "img")
AUDIO_ROOT = "/media/podcasts"
UA = "StreamnicoPodcasts/1.0 (private home server)"
KEEP_NEWEST = 5                 # episodes kept ready per followed show
DELETE_AFTER = 7 * 86400        # a finished episode's file goes this long after it was finished
STALE_UNWANTED = 14 * 86400     # a file nobody needs any more (pushed out by newer episodes)
MAX_TOTAL = 40 * 1024 ** 3      # safety cap for all podcast audio
REFRESH = 3 * 3600              # feed refresh for followed shows
AUTO_FOLLOW_SECS = 120          # this much listening to an episode = following the show
OWNER = (1000, 1000)            # files belong to the normal user, like the music

ctx = {}                        # set by init(): log, someone_watching, cast_user
lock = threading.RLock()
os.makedirs(EPS_DIR, exist_ok=True)
os.makedirs(IMG_DIR, exist_ok=True)

ITUNES_NS = "{http://www.itunes.com/dtds/podcast-1.0.dtd}"


def log(*a):
    (ctx.get("log") or print)("podcasts:", *a)


def _load(name, default):
    try:
        return json.load(open(os.path.join(DIR, name)))
    except Exception:
        return default


def _save(name, data):
    p = os.path.join(DIR, name)
    tmp = p + ".tmp"
    json.dump(data, open(tmp, "w"), ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, p)


shows = _load("shows.json", {})          # sid -> show info
users = _load("users.json", {})          # uid -> {follows: {sid: ts}, nofollow: [sid], progress: {epid: {...}}, dismissed: [sid]}
downloads = _load("downloads.json", {})  # epid -> {path, size, ts, sid}
_eps = {}                                # sid -> [episodes] (cache of eps/<sid>.json)
_ep_index = {}                           # epid -> sid
_charts = {}                             # (country, genre) -> (ts, [entries])
status = {"downloading": None, "last_refresh": 0, "err": ""}


def save_all():
    with lock:
        _save("shows.json", shows)
        _save("users.json", users)
        _save("downloads.json", downloads)


def U(uid):
    with lock:
        u = users.setdefault(uid, {})
        u.setdefault("follows", {}); u.setdefault("nofollow", []); u.setdefault("progress", {}); u.setdefault("dismissed", [])
        return u


# ---------------------------------------------------------------- fetching
def http(url, timeout=30, headers=None, raw=False):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Encoding": "gzip", **(headers or {})})
    resp = urllib.request.urlopen(req, timeout=timeout)
    if raw:
        return resp
    data = resp.read(25 * 1024 * 1024)
    if resp.headers.get("Content-Encoding") == "gzip":
        import gzip
        data = gzip.decompress(data)
    return data


def itunes(path, params):
    return json.loads(http("https://itunes.apple.com/%s?%s" % (path, up.urlencode(params)), timeout=15))


def clean_text(s, n=400):
    s = re.sub(r"<[^>]+>", " ", html.unescape(s or ""))
    s = re.sub(r"\s+", " ", s).strip()
    return s[:n] + ("…" if len(s) > n else "")


def parse_duration(v):
    v = (v or "").strip()
    if not v:
        return 0
    try:
        if ":" in v:
            secs = 0
            for part in v.split(":"):
                secs = secs * 60 + float(part)
            return int(secs)
        return int(float(v))
    except ValueError:
        return 0


def sid_for_feed(feed):
    return "rs" + hashlib.sha1(feed.strip().encode()).hexdigest()[:10]


def ep_id(sid, key):
    return hashlib.sha1((sid + "|" + key).encode()).hexdigest()[:14]


def parse_feed(sid, data):
    root = ET.fromstring(data)
    ch = root.find("channel")
    if ch is None:
        raise ValueError("not an RSS podcast feed")
    g = lambda el, tag: (el.findtext(tag) or "").strip()
    img = ch.find(ITUNES_NS + "image")
    info = {
        "title": g(ch, "title") or "Podcast",
        "author": g(ch, ITUNES_NS + "author") or g(ch, "managingEditor"),
        "desc": clean_text(g(ch, ITUNES_NS + "summary") or g(ch, "description"), 600),
        "img_url": (img.get("href") if img is not None else "") or g(ch, "image/url"),
        "type": (g(ch, ITUNES_NS + "type") or "episodic").lower(),
        "lang": (g(ch, "language") or "")[:2].lower(),
    }
    eps = []
    for it in ch.findall("item"):
        enc = it.find("enclosure")
        if enc is None or not enc.get("url"):
            continue
        mime = enc.get("type") or ""
        if mime and not mime.startswith("audio") and "mpeg" not in mime and "mp4" not in mime:
            continue
        guid = g(it, "guid") or enc.get("url")
        try:
            ts = email.utils.parsedate_to_datetime(g(it, "pubDate")).timestamp()
        except Exception:
            ts = 0
        def num(tag):
            try:
                return int(g(it, ITUNES_NS + tag))
            except ValueError:
                return 0
        eps.append({
            "id": ep_id(sid, guid), "sid": sid, "t": g(it, "title") or "Episode",
            "date": ts, "d": parse_duration(g(it, ITUNES_NS + "duration")),
            "url": enc.get("url"), "mime": mime or "audio/mpeg",
            "n": num("episode"), "s": num("season"),
            "et": (g(it, ITUNES_NS + "episodeType") or "full").lower(),
            "desc": clean_text(g(it, ITUNES_NS + "summary") or g(it, "description"), 300),
        })
    eps.sort(key=lambda e: -e["date"])
    return info, eps


def episodes(sid):
    with lock:
        if sid not in _eps:
            try:
                _eps[sid] = json.load(open(os.path.join(EPS_DIR, sid + ".json")))
            except Exception:
                _eps[sid] = []
            for e in _eps[sid]:
                _ep_index[e["id"]] = sid
        return _eps[sid]


def refresh_show(sid, force=False):
    """Fetch the feed if it is older than REFRESH (or force). Returns the show or None."""
    sh = shows.get(sid)
    if not sh:
        return None
    if not force and time.time() - sh.get("fetched", 0) < REFRESH and episodes(sid):
        return sh
    try:
        info, eps = parse_feed(sid, http(sh["feed"]))
    except Exception as e:
        sh["err"] = str(e)[:200]; sh["fetched"] = time.time()
        log("feed failed", sh.get("title"), e)
        return sh
    with lock:
        for k, v in info.items():
            if v or k not in sh:
                sh[k] = v
        sh["fetched"] = time.time(); sh.pop("err", None)
        _eps[sid] = eps
        for e in eps:
            _ep_index[e["id"]] = sid
        json.dump(eps, open(os.path.join(EPS_DIR, sid + ".json"), "w"), ensure_ascii=False, separators=(",", ":"))
        _save("shows.json", shows)
    return sh


def register_itunes(cid):
    """Make sure an Apple Podcasts show (collection id) is known; returns its sid."""
    sid = "it%s" % int(cid)
    if sid in shows:
        return sid
    r = (itunes("lookup", {"id": int(cid)}).get("results") or [None])[0]
    if not r or not r.get("feedUrl"):
        raise ValueError("This show has no public feed")
    with lock:
        shows[sid] = {"title": r.get("collectionName", ""), "author": r.get("artistName", ""), "feed": r["feedUrl"],
                      "img_url": r.get("artworkUrl600") or r.get("artworkUrl100") or "",
                      "genres": [g for g in (r.get("genreIds") or []) if g != "26"],
                      "genre_names": [g for g in (r.get("genres") or []) if g != "Podcasts"],
                      "itunes": int(cid), "added": time.time()}
    return sid


def register_feed(url):
    sid = sid_for_feed(url)
    if sid not in shows:
        with lock:
            shows[sid] = {"title": "", "feed": url.strip(), "genres": [], "added": time.time()}
        refresh_show(sid, force=True)
        if not episodes(sid):
            with lock:
                shows.pop(sid, None)
            raise ValueError("Couldn't read a podcast feed at that address")
    return sid


# ---------------------------------------------------------------- per-profile state
def followers(sid):
    return [uid for uid, u in users.items() if sid in u.get("follows", {})]


def set_follow(uid, sid, on):
    u = U(uid)
    with lock:
        if on:
            u["follows"][sid] = time.time()
            if sid in u["nofollow"]:
                u["nofollow"].remove(sid)
        else:
            u["follows"].pop(sid, None)
            if sid not in u["nofollow"]:
                u["nofollow"].append(sid)
        _save("users.json", users)
    if on:
        threading.Thread(target=refresh_show, args=(sid,), daemon=True).start()
        _kick.set()


def set_progress(uid, epid, t=None, d=None, done=None):
    sid = _ep_index.get(epid)
    if not sid:
        return
    u = U(uid)
    with lock:
        p = u["progress"].setdefault(epid, {"t": 0, "d": 0, "done": False, "ts": 0, "heard": 0})
        if d:
            p["d"] = int(d)
        if t is not None:
            t = max(0.0, float(t))
            p["heard"] = max(p.get("heard", 0), t)
            p["t"] = round(t, 1)
            if p["d"] and t >= p["d"] - 30:       # credits / outro: count it as finished
                done = True if done is None else done
        if done is not None:
            if done and not p["done"]:
                p["done_ts"] = time.time()
            p["done"] = bool(done)
            if not done:
                p.pop("done_ts", None)
            if done:
                p["t"] = 0
        p["ts"] = time.time()
        auto = (p.get("heard", 0) >= AUTO_FOLLOW_SECS or p["done"]) and sid not in u["follows"] and sid not in u["nofollow"]
        _save("users.json", users)
    if auto:
        log("auto-follow", uid, shows.get(sid, {}).get("title"))
        set_follow(uid, sid, True)


# ---------------------------------------------------------------- downloads
def slug(s, n=60):
    s = re.sub(r"[^\w\s\-\.\(\)]", "", s or "", flags=re.U).strip()
    return re.sub(r"\s+", " ", s)[:n].strip(" .") or "untitled"


def ext_for(e):
    path = up.urlparse(e["url"]).path.lower()
    for x in (".mp3", ".m4a", ".aac", ".ogg", ".opus", ".mp4"):
        if path.endswith(x):
            return x
    return ".m4a" if "mp4" in e.get("mime", "") or "m4a" in e.get("mime", "") else ".mp3"


def wanted():
    """epid -> why, for every episode that should be on disk now."""
    want = {}
    for sid in {s for u in users.values() for s in u.get("follows", {})}:
        eps = [e for e in episodes(sid) if e["et"] != "trailer"]
        if not eps:
            continue
        fol = followers(sid)
        prog = lambda uid, e: users[uid]["progress"].get(e["id"], {})
        if shows.get(sid, {}).get("type") == "serial":
            ordered = [e for e in sorted(eps, key=lambda e: (e["s"], e["date"])) if e["et"] != "bonus"]
            for uid in fol:
                last = -1
                for i, e in enumerate(ordered):
                    if prog(uid, e).get("done") or prog(uid, e).get("t"):
                        last = i
                start = last if last >= 0 and not prog(uid, ordered[last]).get("done") else last + 1
                for e in [x for x in ordered[max(start, 0):] if not prog(uid, x).get("done")][:KEEP_NEWEST]:
                    want[e["id"]] = "next in order"
        else:
            n = 0
            for e in eps:                       # newest first
                if all(prog(uid, e).get("done") for uid in fol):
                    continue
                want[e["id"]] = "newest"
                n += 1
                if n >= KEEP_NEWEST:
                    break
    for uid, u in users.items():               # anything half-heard stays ready
        for epid, p in u.get("progress", {}).items():
            if p.get("t") and not p.get("done") and epid in _ep_index:
                want.setdefault(epid, "in progress")
    return want


def find_ep(epid):
    sid = _ep_index.get(epid)
    if not sid:
        return None
    for e in episodes(sid):
        if e["id"] == epid:
            return e
    return None


def download(e):
    sh = shows.get(e["sid"], {})
    folder = os.path.join(AUDIO_ROOT, slug(sh.get("title") or e["sid"]))
    os.makedirs(folder, exist_ok=True)
    day = time.strftime("%Y-%m-%d", time.gmtime(e["date"])) if e["date"] else "undated"
    path = os.path.join(folder, "%s %s%s" % (day, slug(e["t"], 90), ext_for(e)))
    part = path + ".part"
    status["downloading"] = {"t": e["t"], "show": sh.get("title"), "done": 0}
    try:
        resp = http(e["url"], timeout=60, raw=True)
        total = 0
        with open(part, "wb") as f:
            while True:
                chunk = resp.read(256 * 1024)
                if not chunk:
                    break
                f.write(chunk); total += len(chunk)
                status["downloading"]["done"] = total
                if total % (4 * 1024 * 1024) < 256 * 1024 and ctx["someone_watching"]():
                    raise InterruptedError("a film started; downloading later")
        if total < 50 * 1024:
            raise ValueError("file too small (%d bytes)" % total)
        os.replace(part, path)
        try:
            os.chown(path, *OWNER); os.chown(folder, *OWNER); os.chown(AUDIO_ROOT, *OWNER)
        except OSError:
            pass
        with lock:
            downloads[e["id"]] = {"path": path, "size": total, "ts": time.time(), "sid": e["sid"]}
            _save("downloads.json", downloads)
        log("downloaded", sh.get("title"), "|", e["t"], "%.1f MB" % (total / 1e6))
    finally:
        status["downloading"] = None
        if os.path.exists(part):
            os.remove(part)


def cleanup(want):
    now = time.time()
    with lock:
        for epid, dl in list(downloads.items()):
            done_ts = [u["progress"][epid]["done_ts"] for u in users.values()
                       if u.get("progress", {}).get(epid, {}).get("done") and u["progress"][epid].get("done_ts")]
            gone = not os.path.exists(dl["path"])
            if gone:
                downloads.pop(epid); continue
            why = None
            if epid in want and not done_ts:
                continue
            if done_ts and now - max(done_ts) > DELETE_AFTER and epid not in want:
                why = "finished %d days ago" % ((now - max(done_ts)) // 86400)
            elif not done_ts and epid not in want and now - dl["ts"] > STALE_UNWANTED:
                why = "no longer among the episodes kept"
            if why:
                try:
                    os.remove(dl["path"])
                except OSError:
                    pass
                downloads.pop(epid)
                log("deleted", os.path.basename(dl["path"]), "-", why)
        total = sum(d["size"] for d in downloads.values())
        if total > MAX_TOTAL:                       # oldest files nobody is in the middle of go first
            for epid, dl in sorted(downloads.items(), key=lambda kv: kv[1]["ts"]):
                if total <= MAX_TOTAL * 0.9:
                    break
                if want.get(epid) == "in progress":
                    continue
                try:
                    os.remove(dl["path"])
                except OSError:
                    pass
                total -= dl["size"]; downloads.pop(epid)
                log("deleted (space cap)", os.path.basename(dl["path"]))
        _save("downloads.json", downloads)


_kick = threading.Event()


def loop():
    time.sleep(20)
    last_clean = 0
    while True:
        try:
            followed = {s for u in users.values() for s in u.get("follows", {})}
            for sid in followed:
                if time.time() - shows.get(sid, {}).get("fetched", 0) > REFRESH:
                    refresh_show(sid, force=True)
                    time.sleep(2)
            status["last_refresh"] = time.time()
            want = wanted()
            if time.time() - last_clean > 3600:
                cleanup(want); last_clean = time.time()
            for epid in want:
                if epid in downloads or ctx["someone_watching"]():
                    continue
                e = find_ep(epid)
                if not e:
                    continue
                try:
                    download(e)
                except InterruptedError as x:
                    log(str(x)); break
                except Exception as x:
                    status["err"] = "%s: %s" % (e["t"][:60], x)
                    log("download failed", e["t"], x)
                time.sleep(3)
        except Exception:
            log("loop", traceback.format_exc())
        _kick.wait(300); _kick.clear()


# ---------------------------------------------------------------- suggestions
LANG_COUNTRY = {"pt": "br", "en": "us", "es": "es", "nl": "nl", "fr": "fr", "de": "de", "it": "it"}


def chart(country, genre):
    key = (country, genre)
    hit = _charts.get(key)
    if hit and time.time() - hit[0] < 86400:
        return hit[1]
    try:
        d = json.loads(http("https://itunes.apple.com/%s/rss/toppodcasts/limit=50/genre=%s/json" % (country, genre), timeout=15))
        out = []
        for e in d.get("feed", {}).get("entry", []) or []:
            out.append({"cid": int(e["id"]["attributes"]["im:id"]), "title": e["im:name"]["label"],
                        "author": (e.get("im:artist") or {}).get("label", ""),
                        "img": (e.get("im:image") or [{}])[-1].get("label", "").replace("170x170", "400x400"),
                        "genre": (e.get("category") or {}).get("attributes", {}).get("label", "")})
    except Exception as x:
        log("chart failed", country, genre, x)
        out = hit[1] if hit else []
    _charts[key] = (time.time(), out)
    return out


def suggestions(uid):
    u = U(uid)
    if not u["follows"]:
        return None                      # nothing until this profile listens to something
    have = {shows[s].get("itunes") for s in u["follows"] if s in shows}
    skip = have | {int(s[2:]) for s in u["dismissed"] if s.startswith("it")}
    score, why, items = {}, {}, {}
    for sid in u["follows"]:
        sh = shows.get(sid) or {}
        country = LANG_COUNTRY.get(sh.get("lang") or "", "us")
        for gi in (sh.get("genres") or [])[:2]:
            for rank, e in enumerate(chart(country, gi)):
                if e["cid"] in skip:
                    continue
                score[e["cid"]] = score.get(e["cid"], 0) + (50 - rank) / 50
                why.setdefault(e["cid"], sh.get("title"))
                items[e["cid"]] = e
    best = sorted(score, key=lambda c: -score[c])[:15]
    return [{"id": "it%d" % c, "title": items[c]["title"], "author": items[c]["author"], "img": items[c]["img"],
             "because": why[c]} for c in best]


# ---------------------------------------------------------------- views
def show_card(sid, uid=None):
    sh = shows.get(sid) or {}
    card = {"id": sid, "title": sh.get("title", ""), "author": sh.get("author", ""), "img": "/pc/img/" + sid}
    if uid:
        prog = U(uid)["progress"]
        cut = time.time() - 14 * 86400
        card["new"] = sum(1 for e in episodes(sid)[:20] if e["date"] > cut and not prog.get(e["id"], {}).get("done"))
    return card


def ep_out(e, uid):
    p = U(uid)["progress"].get(e["id"], {})
    sh = shows.get(e["sid"], {})
    return {"id": e["id"], "sid": e["sid"], "t": e["t"], "show": sh.get("title", ""), "date": e["date"], "d": e["d"] or p.get("d", 0),
            "desc": e["desc"], "pos": p.get("t", 0), "done": p.get("done", False), "dl": e["id"] in downloads,
            "n": e["n"], "s": e["s"], "et": e["et"]}


def overview(uid):
    u = U(uid)
    cont = []
    for epid, p in sorted(u["progress"].items(), key=lambda kv: -kv[1].get("ts", 0)):
        if p.get("t") and not p.get("done"):
            e = find_ep(epid)
            if e:
                cont.append(ep_out(e, uid))
        if len(cont) >= 8:
            break
    latest = []
    cut = time.time() - 21 * 86400
    for sid in u["follows"]:
        for e in episodes(sid)[:10]:
            if e["date"] > cut and e["et"] != "trailer" and not u["progress"].get(e["id"], {}).get("done") \
                    and not u["progress"].get(e["id"], {}).get("t"):
                latest.append(ep_out(e, uid))
    latest.sort(key=lambda e: -e["date"])
    return {"following": [show_card(s, uid) for s in sorted(u["follows"], key=lambda s: -u["follows"][s])],
            "continue": cont, "latest": latest[:20], "suggest": suggestions(uid),
            "downloading": status["downloading"], "stored": round(sum(d["size"] for d in downloads.values()) / 1e9, 2)}


def show_view(sid, uid):
    sh = refresh_show(sid)
    if not sh:
        raise ValueError("Unknown show")
    eps = episodes(sid)
    serial = sh.get("type") == "serial"
    if serial:
        eps = sorted(eps, key=lambda e: (e["s"], e["date"]))   # in release order; bonus episodes have no number
    u = U(uid)
    nxt = None
    if serial:
        for e in eps:
            p = u["progress"].get(e["id"], {})
            if not p.get("done") and e["et"] not in ("trailer", "bonus"):
                nxt = e["id"]; break
    return {"id": sid, "title": sh.get("title", ""), "author": sh.get("author", ""), "desc": sh.get("desc", ""),
            "img": "/pc/img/" + sid, "serial": serial, "following": sid in u["follows"], "next": nxt,
            "genres": sh.get("genre_names", []), "err": sh.get("err", ""),
            "eps": [ep_out(e, uid) for e in eps[:400]]}


def search(q):
    q = q.strip()
    if re.match(r"^https?://", q):
        sid = register_feed(q)
        sh = shows[sid]
        return [{"id": sid, "title": sh.get("title"), "author": sh.get("author", ""), "img": "/pc/img/" + sid, "feed": True}]
    if len(q) < 2:
        return []
    res = itunes("search", {"media": "podcast", "term": q, "limit": 20}).get("results") or []
    return [{"id": "it%d" % r["collectionId"], "title": r.get("collectionName", ""), "author": r.get("artistName", ""),
             "img": r.get("artworkUrl600") or r.get("artworkUrl100") or "", "genre": r.get("primaryGenreName", ""),
             "count": r.get("trackCount", 0)} for r in res if r.get("feedUrl")]


def resolve(sid):
    if sid.startswith("it") and sid not in shows:
        return register_itunes(sid[2:])
    if sid not in shows:
        raise ValueError("Unknown show")
    return sid


def items(ids, uid):
    out = []
    for epid in ids:
        if epid not in _ep_index:
            for sid in shows:          # load eps lazily for shows not touched since start
                episodes(sid)
        e = find_ep(epid)
        if e:
            out.append(ep_out(e, uid))
    return out


# ---------------------------------------------------------------- HTTP (called from server.py's handler)
def serve_file(h, path, ctype):
    size = os.path.getsize(path)
    rng = h.headers.get("Range")
    start, end = 0, size - 1
    if rng:
        m = re.match(r"bytes=(\d*)-(\d*)", rng)
        if m:
            if m.group(1):
                start = int(m.group(1)); end = int(m.group(2)) if m.group(2) else size - 1
            elif m.group(2):
                start = max(0, size - int(m.group(2)))
        end = min(end, size - 1)
        if start > end:
            h.send_response(416); h.send_header("Content-Range", "bytes */%d" % size); h.send_header("Content-Length", "0"); h.end_headers(); return
    h.send_response(206 if rng else 200)
    h.send_header("Content-Type", ctype)
    h.send_header("Accept-Ranges", "bytes")
    h.send_header("Content-Length", str(end - start + 1))
    if rng:
        h.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
    h.end_headers()
    if h.command == "HEAD":
        return
    with open(path, "rb") as f:
        f.seek(start)
        left = end - start + 1
        try:
            while left > 0:
                chunk = f.read(min(256 * 1024, left))
                if not chunk:
                    break
                h.wfile.write(chunk); left -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass


def proxy_remote(h, url, ctype):
    hdrs = {"Range": h.headers["Range"]} if h.headers.get("Range") else {}
    req = urllib.request.Request(url, headers={"User-Agent": UA, **hdrs})
    try:
        resp = urllib.request.urlopen(req, timeout=60)
    except urllib.error.HTTPError as e:
        return h.send(e.code, b"", "text/plain")
    h.send_response(resp.status)
    h.send_header("Content-Type", resp.headers.get("Content-Type") or ctype)
    for k in ("Content-Length", "Content-Range", "Accept-Ranges"):
        if resp.headers.get(k):
            h.send_header(k, resp.headers[k])
    h.end_headers()
    if h.command == "HEAD":
        return
    try:
        while True:
            chunk = resp.read(64 * 1024)
            if not chunk:
                break
            h.wfile.write(chunk)
    except (BrokenPipeError, ConnectionResetError):
        pass
    finally:
        resp.close()


CTYPES = {".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".aac": "audio/aac", ".ogg": "audio/ogg", ".opus": "audio/ogg", ".mp4": "audio/mp4"}


def get(h, p, q):
    uid = h.who()
    if p.startswith("/pc/ep/"):
        epid = re.sub(r"[^0-9a-f]", "", p[7:])
        e = find_ep(epid)
        if not e:
            items([epid], uid)
            e = find_ep(epid)
        if not e:
            return h.send(404, {"error": "episode not found"})
        dl = downloads.get(epid)
        if dl and os.path.exists(dl["path"]):
            return serve_file(h, dl["path"], CTYPES.get(os.path.splitext(dl["path"])[1], "audio/mpeg"))
        return proxy_remote(h, e["url"], e.get("mime") or "audio/mpeg")
    if p.startswith("/pc/img/"):
        sid = re.sub(r"[^0-9a-z]", "", p[8:])
        f = os.path.join(IMG_DIR, sid + ".jpg")
        if not os.path.exists(f):
            url = (shows.get(sid) or {}).get("img_url")
            if not url:
                return h.send(404, b"", "text/plain")
            try:
                data = http(url, timeout=20)
                open(f, "wb").write(data)
            except Exception:
                return h.send(302, b"", "text/plain", {"Location": url})
        return h.send(200, open(f, "rb").read(), "image/jpeg", {"Cache-Control": "public, max-age=604800"})
    if p == "/api/podcasts":
        return h.send(200, overview(uid))
    if p == "/api/podcasts/search":
        try:
            return h.send(200, search(q.get("q", "")))
        except Exception as e:
            return h.send(400, {"error": str(e)})
    if p == "/api/podcasts/show":
        try:
            return h.send(200, show_view(resolve(q.get("id", "")), uid))
        except Exception as e:
            return h.send(400, {"error": str(e)})
    if p == "/api/podcasts/items":
        return h.send(200, items([re.sub(r"[^0-9a-f]", "", x) for x in q.get("ids", "").split(",") if x], uid))
    return h.send(404, {"error": "not found"})


def post(h, p, b):
    uid = h.who()
    if p == "/api/podcasts/follow":
        try:
            sid = resolve(b.get("id", ""))
        except Exception as e:
            return h.send(400, {"error": str(e)})
        set_follow(uid, sid, bool(b.get("on")))
        return h.send(200, {"ok": True, "following": bool(b.get("on"))})
    if p == "/api/podcasts/progress":
        set_progress(uid, re.sub(r"[^0-9a-f]", "", b.get("ep", "")), b.get("t"), b.get("d"),
                     None if b.get("done") is None else bool(b.get("done")))
        return h.send(200, {"ok": True})
    if p == "/api/podcasts/dismiss":
        u = U(uid)
        with lock:
            if b.get("id") and b["id"] not in u["dismissed"]:
                u["dismissed"].append(b["id"])
            _save("users.json", users)
        return h.send(200, {"ok": True})
    return h.send(404, {"error": "not found"})


def cast_item(pid):
    epid = pid[3:]
    e = find_ep(epid)
    if not e:
        return None
    dl = downloads.get(epid)
    ctype = CTYPES.get(os.path.splitext(dl["path"])[1], "audio/mpeg") if dl else (e.get("mime") or "audio/mpeg")
    sh = shows.get(e["sid"], {})
    return {"id": pid, "path": "/pc/ep/" + epid, "ctype": ctype, "title": e["t"], "artist": sh.get("title", ""),
            "album": sh.get("title", ""), "img": "/pc/img/" + e["sid"], "dur": e["d"]}


def cast_played(pid, why):
    """The speaker finished or skipped an episode (it reports like a song). Never a music play."""
    if why == "cast-end":
        set_progress(ctx["cast_user"](), pid[3:], done=True)


def init(log_fn, someone_watching, cast_user):
    ctx.update(log=log_fn, someone_watching=someone_watching, cast_user=cast_user)
    for sid in list(shows):
        episodes(sid)
    threading.Thread(target=loop, daemon=True).start()
