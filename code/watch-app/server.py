#!/usr/bin/env python3
"""Watch next: movie & show picks from what you liked / watched in Jellyfin.

Seeds: Jellyfin thumbs up / hearts (strongest), watched titles (fade over ~4 months),
thumbs given here. Candidates: Seerr /recommendations (TMDB). "Get it" = Seerr request.
Standalone service (port 8092), stdlib only. Separate from the music app on purpose.
"""
import collections, gzip, json, mimetypes, os, threading, time, traceback, urllib.error, urllib.parse, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

JF = os.environ.get("JELLYFIN_URL", "http://jellyfin:8096")
JF_TOKEN = os.environ.get("JELLYFIN_TOKEN", "")
DATA = os.environ.get("DATA_DIR", "/data")
STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
PORT = int(os.environ.get("PORT", "8092"))
os.makedirs(DATA, exist_ok=True)
STATE = os.path.join(DATA, "state.json")
lock = threading.RLock()


def log(*a):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), *a, flush=True)


def jf(path):
    req = urllib.request.Request(JF + path, headers={"Authorization": 'MediaBrowser Token="%s"' % JF_TOKEN})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())


def load_state():
    try:
        return json.load(open(STATE))
    except Exception:
        return {}


def save_state(st):
    json.dump(st, open(STATE + ".tmp", "w"), ensure_ascii=False)
    os.replace(STATE + ".tmp", STATE)


state = load_state()
_uid = [None]


def user_id():
    if not _uid[0]:
        _uid[0] = jf("/Users")[0]["Id"]
    return _uid[0]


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
        w = max(w, 1.0)          # every show you have counts as taste, even before you watch it
        if True:
            seeds.append({"type": "tv", "tmdb": int(tm), "name": it["Name"], "w": w,
                          "liked": bool(ud.get("Likes") or ud.get("IsFavorite"))})
    for key, r in state.get("watch_ratings", {}).items():      # thumbs given in this app
        if r["v"] > 0:
            t, tm = key.split(":")
            seeds.append({"type": t, "tmdb": int(tm), "name": r["name"], "w": 2.5, "liked": True})
    best = {}                                                   # one seed per title, liked/strongest wins
    for sd in seeds:
        k = (sd["type"], sd["tmdb"])
        if k in best:
            best[k]["w"] = max(best[k]["w"], sd["w"]) + (0.5 if sd["liked"] != best[k]["liked"] else 0)
            best[k]["liked"] = best[k]["liked"] or sd["liked"]
        else:
            best[k] = dict(sd)
    seeds = list(best.values())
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
    for sd in seeds[:30]:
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
                         "status": SEERR_STATUS.get(st, ""),
                         "genres": x.get("genreIds") or [], "votes": x.get("voteCount") or 0}
            lst.append(key)
        by_seed[sd["name"]] = (sd, lst)
    items = lambda keys: [dict(cand[k], why=why[k][:3], score=round(score[k], 2)) for k in keys]
    ranked = [k for k, _ in score.most_common()]
    rows = []
    tonight = [k for k in ranked if cand[k]["status"] == "in library" and k not in played][:15]
    if tonight:
        rows.append({"id": "tonight", "title": "Ready to watch tonight", "sub": "Already on your TV, picked for you",
                     "items": items(tonight)})
    recent = [a for a in state.get("auto_shows", []) if time.time() - a.get("ts", 0) < 14 * 86400][::-1][:10]
    if recent:
        for a in recent:
            try:
                a["status"] = SEERR_STATUS.get(((seerr("/tv/%d" % a["tmdb"]).get("mediaInfo") or {}).get("status")), "")
            except Exception:
                pass
        for a in recent:
            a["trial_state"] = ("" if not a.get("trial") else "full" if a.get("full") else "trial")
        rows.append({"id": "auto", "title": "New shows added for you",
                     "sub": "One a day: the first 2 episodes. Start one and the rest of season 1 downloads",
                     "items": [dict(a) for a in recent]})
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


# ---------------------------------------------------------------- daily show pick
# Like Radarr's TMDB Popular list does for movies, but from your own taste: once a day the best-ranked
# show you don't have yet is added as a trial: S1E1-E2 only. Once you play one (or 10+ min in), the rest of
# season 1 follows (trial_watch); tracker.py adds the next season when you finish one.
# Nothing is ever deleted automatically (on request); a pick is never picked again.
AUTO_SHOWS_PER_DAY = 1
AUTO_HOUR = 10                              # local time (TZ Europe/Amsterdam)
AUTO_MIN_VOTE, AUTO_MIN_VOTES = 7.0, 300
AUTO_SKIP_GENRES = {10762, 10763, 10766, 10767}   # TMDB TV: Kids, News, Soap, Talk


SONARR = os.environ.get("SONARR_URL", "http://sonarr:8989/api/v3")
SONARR_CONFIG = "/secrets/sonarr.xml"
_skey = [None]
TRIAL_EPISODES = 2                 # a pick starts with S1E1-E2 only ...
TRIAL_WATCHED_TICKS = 10 * 60 * 10 ** 7   # ... the rest of S1 once one is played or 10+ min in


def sonarr(path, method="GET", body=None):
    if not _skey[0]:
        import re
        _skey[0] = re.search(r"<ApiKey>(\w+)</ApiKey>", open(SONARR_CONFIG).read()).group(1)
    req = urllib.request.Request(SONARR + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"X-Api-Key": _skey[0], "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as r:
        raw = r.read()
        return json.loads(raw) if raw else None


def trial_add(cand):
    """Add a show to Sonarr with only S1E1-E2 monitored, if episode 1 can be downloaded on its own
    (old shows are often only on torrents as full-season packs). Returns the Sonarr series id, or None."""
    tvdb = ((seerr("/tv/%d" % cand["tmdb"]).get("externalIds") or {}).get("tvdbId"))
    if not tvdb:
        return None
    if any(x.get("tvdbId") == tvdb for x in sonarr("/series")):
        return None
    look = (sonarr("/series/lookup?term=tvdb:%d" % tvdb) or [None])[0]
    if not look:
        return None
    anime = look.get("originalLanguage", {}).get("name") == "Japanese" and "Animation" in (look.get("genres") or [])
    look.update(qualityProfileId=6 if anime else 4, rootFolderPath="/data/tv", monitored=True, seasonFolder=False,
                seriesType="anime" if anime else "standard", monitorNewItems="none",
                addOptions={"monitor": "none", "searchForMissingEpisodes": False, "searchForCutoffUnmetEpisodes": False})
    sid = sonarr("/series", "POST", look)["id"]
    eps = sorted([e for e in sonarr("/episode?seriesId=%d" % sid) if e["seasonNumber"] == 1], key=lambda e: e["episodeNumber"])
    first = [e["id"] for e in eps[:TRIAL_EPISODES]]
    ok = False
    if first:
        sonarr("/episode/monitor", "PUT", {"episodeIds": first, "monitored": True})
        try:
            rel = sonarr("/release?episodeId=%d" % first[0])
            ok = any(r.get("approved") and (r.get("seeders") or 0) > 0 for r in rel)
        except Exception as e:
            log("trial: release check for %s failed: %s" % (cand["t"], e))
    if not ok:
        sonarr("/series/%d?deleteFiles=false" % sid, "DELETE")       # nothing was downloaded
        log("trial: %s has no single-episode release for S01E01, skipped" % cand["t"])
        return None
    sonarr("/command", "POST", {"name": "EpisodeSearch", "episodeIds": first})
    return sid


def trial_watch():
    """For trial picks you started watching: monitor and search the rest of season 1."""
    trials = [a for a in state.get("auto_shows", []) if a.get("trial") and not a.get("full")]
    if not trials:
        return
    uid = user_id()
    by_tmdb = {}
    for it in jf("/Users/%s/Items?IncludeItemTypes=Series&Recursive=true&Fields=ProviderIds" % uid)["Items"]:
        tm = (it.get("ProviderIds") or {}).get("Tmdb")
        if tm:
            by_tmdb[int(tm)] = it["Id"]
    for a in trials:
        jid = by_tmdb.get(a["tmdb"])
        if not jid:
            continue
        eps = jf("/Users/%s/Items?ParentId=%s&IncludeItemTypes=Episode&Recursive=true&Fields=UserData" % (uid, jid))["Items"]
        watching = [e for e in eps if (e.get("UserData") or {}).get("Played")
                    or ((e.get("UserData") or {}).get("PlaybackPositionTicks") or 0) >= TRIAL_WATCHED_TICKS]
        if not watching:
            continue
        sid = a["series_id"]
        s1 = [e["id"] for e in sonarr("/episode?seriesId=%d" % sid) if e["seasonNumber"] == 1]
        sonarr("/episode/monitor", "PUT", {"episodeIds": s1, "monitored": True})
        ser = sonarr("/series/%d" % sid)
        for se in ser["seasons"]:
            if se["seasonNumber"] == 1:
                se["monitored"] = True
        ser["monitorNewItems"] = "all"
        sonarr("/series/%d" % sid, "PUT", ser)
        sonarr("/command", "POST", {"name": "SeasonSearch", "seriesId": sid, "seasonNumber": 1})
        with lock:
            a.update(full=True, full_ts=int(time.time()))
            save_state(state)
        log("trial: you're watching %s -> getting the rest of season 1" % a["t"])


def auto_pick_shows(data):
    today = time.strftime("%Y-%m-%d")
    auto = state.setdefault("auto_shows", [])
    if sum(1 for a in auto if a.get("day") == today) >= AUTO_SHOWS_PER_DAY:
        return []
    taken = {a["key"] for a in auto} | set(state.get("auto_skipped", []))
    nope = {k for k, r in state.get("watch_ratings", {}).items() if r["v"] < 0}
    seen, cands = set(), []
    for r in data.get("rows", []):
        if r["id"] == "auto":
            continue
        for it in r["items"]:
            if it["type"] == "tv" and it["key"] not in seen:
                seen.add(it["key"]); cands.append(it)
    cands.sort(key=lambda it: -it.get("score", 0))
    ok = [it for it in cands if not it.get("status") and it["key"] not in taken and it["key"] not in nope
          and it.get("vote", 0) >= AUTO_MIN_VOTE and it.get("votes", 0) >= AUTO_MIN_VOTES
          and not set(it.get("genres") or []) & AUTO_SKIP_GENRES]
    if not ok:
        log("auto show: nothing qualifies today (%d show candidates)" % len(cands))
        return []
    recent_why = {(a.get("why") or [""])[0] for a in auto[-3:]}      # vary the seed: not Silo-alike every day
    ok.sort(key=lambda it: (it.get("why") or [""])[0] in recent_why)   # stable: best other-seed first
    for pick in ok[:6]:                    # at most 6 tries a day (each is a Sonarr release search)
        try:
            sid = trial_add(pick)
        except Exception as e:
            log("trial: adding %s failed: %s" % (pick["t"], e)); sid = None
        if not sid:
            with lock:
                state.setdefault("auto_skipped", []).append(pick["key"]); save_state(state)
            continue
        with lock:
            auto.append(dict(pick, day=today, ts=int(time.time()), status="requested", trial=True, series_id=sid))
            save_state(state)
        log("auto show: trial of %s (%s, %.1f, because %s): S01E01-E%02d" % (
            pick["t"], pick["y"], pick["vote"], ", ".join(pick.get("why") or []), TRIAL_EPISODES))
        return [pick]
    log("auto show: none of the top candidates has single-episode releases today")
    return []


def auto_loop():
    n = 0
    while True:
        try:
            trial_watch()
        except Exception:
            log("trial watch failed:", traceback.format_exc())
        n += 1
        if n % 5:
            time.sleep(120); continue      # trials every 2 min, the daily pick every 10 min
        try:
            today = time.strftime("%Y-%m-%d")
            if int(time.strftime("%H")) >= AUTO_HOUR and state.get("auto_tried") != today:
                with lock:
                    state["auto_tried"] = today
                    save_state(state)
                data = compute_watch()               # fresh ranking, also refreshes what the app shows
                _watch_cache.update(data=data, ts=time.time())
                if auto_pick_shows(data):
                    _watch_cache.update(data=compute_watch(), ts=time.time())
        except Exception:
            log("auto show failed:", traceback.format_exc())
        time.sleep(120)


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


# ---------------------------------------------------------------- http
class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def send(self, code, body=b"", ctype="application/json", headers=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
        elif isinstance(body, str):
            body = body.encode()
        gz = len(body) > 2048 and "gzip" in (self.headers.get("Accept-Encoding") or "")
        if gz:
            body = gzip.compress(body)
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

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        p, q = u.path, dict(urllib.parse.parse_qsl(u.query))
        try:
            if p == "/api/watch":
                return self.send(200, watch(kick=q.get("refresh") == "1"))
            if p == "/api/watch/item":
                return self.send(200, watch_item(q.get("type", "movie"), int(q.get("tmdb", "0"))))
            if p == "/api/health":
                return self.send(200, {"ok": True, "rows": len((_watch_cache.get("data") or {}).get("rows", []))})
            f = "index.html" if p in ("/", "") else p.lstrip("/")
            path = os.path.realpath(os.path.join(STATIC, f))
            if not path.startswith(STATIC + os.sep) or not os.path.isfile(path):
                return self.send(404, b"not found", "text/plain")
            ct = mimetypes.guess_type(path)[0] or "application/octet-stream"
            return self.send(200, open(path, "rb").read(), ct + ("; charset=utf-8" if ct.startswith("text") else ""),
                             {"Cache-Control": "no-cache"})
        except Exception as e:
            log("GET", p, "failed:", traceback.format_exc())
            return self.send(500, {"error": str(e)})

    def do_POST(self):
        p = urllib.parse.urlparse(self.path).path
        try:
            b = self.body()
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
                if int(b.get("v", 0)) < 0:
                    for r in (_watch_cache.get("data") or {}).get("rows", []):
                        r["items"] = [it for it in r["items"] if it["key"] != key]
                return self.send(200, {"ok": True})
            return self.send(404, {"error": "not found"})
        except Exception as e:
            log("POST", p, "failed:", traceback.format_exc())
            return self.send(500, {"error": str(e)})


if __name__ == "__main__":
    log("watch app on :%d" % PORT)
    watch()
    threading.Thread(target=auto_loop, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()
