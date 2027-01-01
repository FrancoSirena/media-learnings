"""Playlist refresh ("Add more like this") and "Suggest more mixes".

Both only look at songs added since their last run, which is recorded in a small SQLite file
(DATA/smartmix.db). Nothing is ever removed from a playlist; a refresh can be undone.

runs:  one row per run: who, what (kind + target), when, the library window it covered
       (since -> until, Jellyfin DateCreated strings, compared as text) and the song ids it added.
mixes: the mixes "Suggest more mixes" made, per profile.
"""
import collections
import json
import os
import random
import sqlite3
import threading
import time

S = None            # the server module (set by init)
DB = None
_wlock = threading.Lock()

FIRST_MIX_DAYS = 7          # first "Suggest more mixes": music added in the last 7 days,
FIRST_MIX_SONGS = 100       # ... or the newest 100 songs if that is more
REFRESH_MAX = 25            # at most this many songs added to a playlist per refresh
PER_ARTIST = 3              # ... and at most this many by one artist
MIX_MAX = 4                 # at most this many new mixes per run
MIX_LEN = 40


def init(server):
    global S, DB
    S = server
    DB = os.path.join(S.DATA, "smartmix.db")
    with _db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS runs(
            id INTEGER PRIMARY KEY, uid TEXT NOT NULL, kind TEXT NOT NULL, target TEXT NOT NULL DEFAULT '',
            ts REAL NOT NULL, since TEXT NOT NULL, until TEXT NOT NULL,
            scanned INTEGER NOT NULL DEFAULT 0, added INTEGER NOT NULL DEFAULT 0,
            ids TEXT NOT NULL DEFAULT '[]', note TEXT NOT NULL DEFAULT '', undone INTEGER NOT NULL DEFAULT 0);
        CREATE INDEX IF NOT EXISTS runs_last ON runs(uid, kind, target, ts);
        CREATE TABLE IF NOT EXISTS mixes(
            id INTEGER PRIMARY KEY, uid TEXT NOT NULL, name TEXT NOT NULL, sub TEXT NOT NULL DEFAULT '',
            seed TEXT NOT NULL, created REAL NOT NULL, updated REAL NOT NULL,
            ids TEXT NOT NULL, run INTEGER, hidden INTEGER NOT NULL DEFAULT 0);
        CREATE INDEX IF NOT EXISTS mixes_uid ON mixes(uid, hidden, updated);
        """)


def _db():
    c = sqlite3.connect(DB, timeout=10)
    c.row_factory = sqlite3.Row
    return c


def _iso(ts):
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(ts))


def last_run(uid, kind, target=""):
    with _db() as c:
        r = c.execute("SELECT * FROM runs WHERE uid=? AND kind=? AND target=? AND undone=0 ORDER BY ts DESC LIMIT 1",
                      (uid, kind, target)).fetchone()
    return dict(r) if r else None


def _record(uid, kind, target, since, until, scanned, ids, note=""):
    with _wlock, _db() as c:
        cur = c.execute("INSERT INTO runs(uid, kind, target, ts, since, until, scanned, added, ids, note) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?)",
                        (uid, kind, target, time.time(), since, until, scanned, len(ids), json.dumps(ids), note))
        return cur.lastrowid


def _nope(uid, d):
    u = S.user(uid)
    return set(u["songs"]) | {s["id"] for s in d["songs"]
                              if (u["albums"].get(s["alk"]) or {}).get("v", 0) < 0
                              or (u["ratings"].get(s["ak"]) or {}).get("v", 0) < 0}


def _radio(uid):
    try:
        return S.discover(uid).get("radio") or {}
    except Exception:
        return {}


def _spread(scored, cap, per_artist):
    """Best first, at most per_artist songs by one artist, no two songs by the same artist in a row if avoidable."""
    seen, out = collections.Counter(), []
    for s, _ in scored:
        if seen[s["ak"]] < per_artist:
            seen[s["ak"]] += 1
            out.append(s)
        if len(out) >= cap:
            break
    res, pool = [], out[:]
    while pool:
        i = next((j for j, s in enumerate(pool) if not res or s["ak"] != res[-1]["ak"]), 0)
        res.append(pool.pop(i))
    return res


# ---------------------------------------------------------------- playlists: "Add more like this"
def playlist_status(uid):
    """name -> {ts, added} of each playlist's last refresh (for the playlist page)."""
    with _db() as c:
        rows = c.execute("SELECT target, MAX(ts) ts FROM runs WHERE uid=? AND kind='playlist' AND undone=0 GROUP BY target",
                         (uid,)).fetchall()
        out = {}
        for r in rows:
            x = c.execute("SELECT id, ts, added FROM runs WHERE uid=? AND kind='playlist' AND target=? AND ts=?",
                          (uid, r["target"], r["ts"])).fetchone()
            out[r["target"]] = {"ts": int(x["ts"]), "added": x["added"], "run": x["id"]}
    return out


def playlist_refresh(uid, name):
    d, by_id, by_artist = S.lib_index()
    with S.lock:
        pls = S.user(uid)["playlists"]
        if name not in pls:
            raise ValueError("No playlist called %s" % name)
        if name == "Liked songs":
            raise ValueError("Liked songs is yours to fill: tap ♡ on songs you like")
        cur = list(pls[name])
    members = [by_id[i] for i in cur if i in by_id]
    if len(members) < 3:
        raise ValueError("Add at least 3 songs first, so there's a style to follow")
    last = last_run(uid, "playlist", name)
    since = last["until"] if last else ""                 # first refresh looks at the whole library once
    until = max([s["added"] for s in d["songs"]] + [since])
    have = set(cur)
    have_titles = {(s["ak"], S.norm(s["t"])) for s in members}
    nope = _nope(uid, d)
    with _db() as c:
        for r in c.execute("SELECT ids FROM runs WHERE uid=? AND kind='playlist' AND target=? AND undone=1", (uid, name)):
            nope.update(json.loads(r["ids"]))
    new = [s for s in d["songs"] if s["added"] > since and s["id"] not in have and s["id"] not in nope
           and (s["ak"], S.norm(s["t"])) not in have_titles]
    # the playlist's style: its artists, artists similar to them, its genres
    n = len(members)
    art = collections.Counter(s["ak"] for s in members)
    gen = collections.Counter(s["g"] for s in members if s["g"])
    radio = _radio(uid)
    rel = collections.Counter()
    for a, c in art.items():
        for r in radio.get(a, []):
            rel[r] += c / n
    scored = []
    for s in new:
        in_pl = art[s["ak"]] > 0
        r = min(1.0, rel[s["ak"]] * 3)
        g = gen[s["g"]] / n if s["g"] else 0
        if not (in_pl or r > 0 or g >= 0.6):
            continue
        scored.append((s, (3 if in_pl else 0) + 2 * r + 2 * g + random.random() * 0.3))
    scored.sort(key=lambda x: -x[1])
    picks = _spread(scored, REFRESH_MAX, PER_ARTIST)
    ids = [s["id"] for s in picks]
    with S.lock:
        pls = S.user(uid)["playlists"]
        if name in pls:
            pls[name] += [i for i in ids if i not in pls[name]]
            S.save_state(S.state)
    run = _record(uid, "playlist", name, since, until, len(new), ids,
                  "%d matched, %d added" % (len(scored), len(ids)))
    S.log("playlist refresh [%s] %r: %d new since %s, %d matched, %d added" % (uid, name, len(new), since or "start", len(scored), len(ids)))
    return {"run": run, "added": ids, "scanned": len(new), "matched": len(scored), "since": since, "first": not last}


def playlist_undo(uid, run):
    with _db() as c:
        r = c.execute("SELECT * FROM runs WHERE id=? AND uid=? AND kind='playlist' AND undone=0", (run, uid)).fetchone()
    if not r:
        raise ValueError("Nothing to undo")
    ids = set(json.loads(r["ids"]))
    with S.lock:
        pls = S.user(uid)["playlists"]
        if r["target"] in pls:
            pls[r["target"]] = [i for i in pls[r["target"]] if i not in ids]
            S.save_state(S.state)
    with _wlock, _db() as c:
        c.execute("UPDATE runs SET undone=1 WHERE uid=? AND kind='playlist' AND target=? AND ts>=?",
                  (uid, r["target"], r["ts"]))
    return {"removed": len(ids)}


def playlist_renamed(uid, old, new):
    with _wlock, _db() as c:
        c.execute("UPDATE runs SET target=? WHERE uid=? AND kind='playlist' AND target=?", (new, uid, old))


# ---------------------------------------------------------------- "Suggest more mixes" from the newest music
def mixes_list(uid):
    with _db() as c:
        rows = c.execute("SELECT * FROM mixes WHERE uid=? AND hidden=0 ORDER BY updated DESC LIMIT 12", (uid,)).fetchall()
    d, by_id, _ = S.lib_index()
    out = []
    for r in rows:
        ids = [i for i in json.loads(r["ids"]) if i in by_id]
        if ids:
            out.append({"id": r["id"], "name": r["name"], "sub": r["sub"], "ids": ids,
                        "img": next((by_id[i]["img"] for i in ids if by_id[i]["img"]), ""),
                        "created": int(r["created"]), "updated": int(r["updated"])})
    return out


def mixes_status(uid):
    r = last_run(uid, "mixes")
    return {"ts": int(r["ts"]), "added": r["added"], "scanned": r["scanned"], "since": r["since"]} if r else None


def mix_hide(uid, mid):
    with _wlock, _db() as c:
        c.execute("UPDATE mixes SET hidden=1 WHERE id=? AND uid=?", (mid, uid))


def _build(seed_songs, pool, related, nope, have_new):
    """Mix: the new songs first-ish, padded with older songs by the same and similar artists."""
    new = [s for s in seed_songs if s["id"] not in nope]
    random.shuffle(new)
    pad = [s for s in pool if s["id"] not in nope and s["id"] not in have_new]
    random.shuffle(pad)
    pad.sort(key=lambda s: 0 if s["ak"] in related else 1)
    out, seen = [], set()
    i = j = 0
    while len(out) < MIX_LEN and (i < len(new) or j < len(pad)):     # 2 new, 1 older
        for _ in range(2):
            if i < len(new):
                out.append(new[i]); i += 1
        if j < len(pad):
            out.append(pad[j]); j += 1
    res = []
    for s in out:
        if s["id"] not in seen:
            seen.add(s["id"]); res.append(s)
    return res[:MIX_LEN]


def mixes_suggest(uid):
    d, by_id, by_artist = S.lib_index()
    last = last_run(uid, "mixes")
    if last:
        since = last["until"]
    else:
        newest = sorted((s["added"] for s in d["songs"]), reverse=True)
        since = min(_iso(time.time() - FIRST_MIX_DAYS * 86400),
                    newest[FIRST_MIX_SONGS] if len(newest) > FIRST_MIX_SONGS else "")
    until = max([s["added"] for s in d["songs"]] + [since])
    nope = _nope(uid, d)
    new = [s for s in d["songs"] if s["added"] > since and s["id"] not in nope]
    radio = _radio(uid)
    new_ids = {s["id"] for s in new}
    plans = []              # (seed, name, sub, seed songs, pool, related)
    by_a = collections.defaultdict(list)
    for s in new:
        by_a[s["ak"]].append(s)
    # 1) an artist with a new album (4+ new songs): that artist and similar ones you have
    for ak, ss in sorted(by_a.items(), key=lambda x: -len(x[1])):
        if len(ss) >= 4:
            rel = set(radio.get(ak, [])[:12])
            pool = [s for r in rel for s in by_artist.get(r, [])] + by_artist.get(ak, [])
            who = ss[0]["a"].split(",")[0].split(" & ")[0].strip() or ss[0]["a"]
            plans.append(("artist:" + ak, "%s & similar" % who,
                          "New %s songs with artists like them" % who, ss, pool, rel))
    # 2) a genre with 6+ new songs from 2+ artists
    by_g = collections.defaultdict(list)
    for s in new:
        if s["g"]:
            by_g[s["g"]].append(s)
    for g, ss in sorted(by_g.items(), key=lambda x: -len(x[1])):
        arts = {s["ak"] for s in ss}
        if len(ss) >= 6 and len(arts) >= 2:
            rel = {r for a in arts for r in radio.get(a, [])[:6]}
            pool = [s for s in d["songs"] if s["g"] == g]
            plans.append(("genre:" + g, "New in %s" % g, "The newest %s, mixed with older favourites" % g, ss, pool, rel))
    # 3) new music but nothing big enough for its own mix: one "Fresh finds"
    if new and not plans:
        rel = {r for a in by_a for r in radio.get(a, [])[:6]}
        pool = [s for r in rel for s in by_artist.get(r, [])]
        plans.append(("fresh", "Fresh finds", "Everything new, with similar songs you have", new, pool, rel))
    made = []
    now = time.time()
    for seed, name, sub, ss, pool, rel in plans[:MIX_MAX]:
        songs = _build(ss, pool, rel, nope, new_ids)
        if len(songs) < 8:
            continue
        ids = [s["id"] for s in songs]
        with _wlock, _db() as c:
            old = c.execute("SELECT id, ids FROM mixes WHERE uid=? AND seed=? AND hidden=0", (uid, seed)).fetchone()
            if old:     # same artist/genre again: the mix grows, nothing is removed
                cur = json.loads(old["ids"])
                add = [i for i in ids if i not in set(cur)]
                c.execute("UPDATE mixes SET ids=?, updated=?, sub=? WHERE id=?", (json.dumps(cur + add), now, sub, old["id"]))
                made.append({"id": old["id"], "name": name, "grew": len(add)})
            else:
                mid = c.execute("INSERT INTO mixes(uid, name, sub, seed, created, updated, ids) VALUES(?,?,?,?,?,?,?)",
                                (uid, name, sub, seed, now, now, json.dumps(ids))).lastrowid
                made.append({"id": mid, "name": name, "new": True})
    run = _record(uid, "mixes", "", since, until, len(new), [m["id"] for m in made],
                  ", ".join(m["name"] for m in made) or "no new music")
    S.log("suggest mixes [%s]: %d new songs since %s -> %s" % (uid, len(new), since, [m["name"] for m in made]))
    return {"run": run, "scanned": len(new), "since": since, "first": not last, "mixes": made}
