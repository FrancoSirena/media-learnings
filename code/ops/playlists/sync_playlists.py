"""Nightly: rebuild the generated playlists and write them to Jellyfin (Finamp) and the music app (:8091).
Keeps your own edits: a song you added to a playlist stays (appended), a generated song you removed stays out.
State (last generated lists, playlist ids) in ops/playlists/state.json.
Usage: python3 sync_playlists.py [--dry-run]"""
import json, os, re, sys, time, urllib.parse, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
os.environ.setdefault("JFLIB", os.path.join(HERE, "library.json"))
os.environ.setdefault("DZ_CACHE", os.path.join(HERE, "deezer_top_cache.json"))
STATE = os.path.join(HERE, "state.json")
MUSIC = "http://127.0.0.1:8091"
DRY = "--dry-run" in sys.argv


def log(*a):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), *a, flush=True)


# 1) export the library (jflib.py writes JFLIB)
src = open(os.path.join(HERE, "jflib.py")).read().replace('"/tmp/jflib.json"', repr(os.environ["JFLIB"]))
jf = {}
exec(src, jf)
g = jf["g"]

# 2) build the lists
sys.argv = [sys.argv[0]]
import make_playlists as M          # noqa: E402  (reads JFLIB at import)
plan = {name: [t["id"] for t in lst] for name, (lst, _) in M.build().items()}
M.save_dz_cache()
uid = M.lib["uid"]

try:
    state = json.load(open(STATE))
except Exception:
    state = {}


def merge(new, current, last):
    """new generated list + your edits since the last run."""
    if last is None or current is None:
        return new
    added = [i for i in current if i not in set(last)]
    removed = set(last) - set(current)
    out = [i for i in new if i not in removed]
    return out + [i for i in added if i not in set(out)]


def jf_items(pid):
    return g("/Playlists/%s/Items?userId=%s" % (pid, uid))["Items"]


def jf_set(name, ids, st):
    pid = st.get("jf_id")
    existing = {p["Id"] for p in g("/Items?" + urllib.parse.urlencode(
        {"userId": uid, "IncludeItemTypes": "Playlist", "Recursive": "true"}))["Items"]}
    if pid and pid not in existing:
        pid = None                                       # deleted by hand: recreate
    if not pid:
        found = [p for p in g("/Items?" + urllib.parse.urlencode(
            {"userId": uid, "IncludeItemTypes": "Playlist", "Recursive": "true", "searchTerm": name}))["Items"] if p["Name"] == name]
        pid = found[0]["Id"] if found else None
    if not pid:
        if not DRY:
            pid = g("/Playlists", data=json.dumps({"Name": name, "Ids": ids, "UserId": uid, "MediaType": "Audio"}).encode(),
                    method="POST")["Id"]
        return pid, True
    cur = jf_items(pid)
    if [i["Id"] for i in cur] == ids:
        return pid, False
    if not DRY:
        entries = [i["PlaylistItemId"] for i in cur]
        for k in range(0, len(entries), 50):
            g("/Playlists/%s/Items?entryIds=%s" % (pid, ",".join(entries[k:k + 50])), method="DELETE")
        for k in range(0, len(ids), 50):
            g("/Playlists/%s/Items?ids=%s&userId=%s" % (pid, ",".join(ids[k:k + 50]), uid), method="POST")
    return pid, True


def music_get():
    return json.load(urllib.request.urlopen(MUSIC + "/api/state", timeout=30)).get("playlists", {})


def music_post(body):
    if DRY:
        return
    urllib.request.urlopen(urllib.request.Request(MUSIC + "/api/playlist", data=json.dumps(body).encode(),
                                                  headers={"Content-Type": "application/json"}), timeout=30)


changes = 0
mpl = music_get()
for name, new in plan.items():
    st = state.setdefault(name, {})
    # Jellyfin
    pid = st.get("jf_id")
    try:
        cur = [i["Id"] for i in jf_items(pid)] if pid else None
    except Exception:
        cur = None
    final_jf = merge(new, cur, st.get("jf_last"))
    pid, changed = jf_set(name, final_jf, st)
    if changed:
        changes += 1
        log("jellyfin %-26s %d songs (%s)" % (name, len(final_jf), "kept %d of your additions" % len([i for i in final_jf if i not in set(new)])))
    st.update(jf_id=pid, jf_last=new)
    # music app
    curm = mpl.get(name)
    final_m = merge(new, curm, st.get("m_last") if curm is not None else None)
    if curm != final_m:
        changes += 1
        if curm is not None:
            music_post({"op": "delete", "name": name})
        music_post({"op": "create", "name": name, "ids": final_m})
        log("music app %-25s %d songs" % (name, len(final_m)))
    st["m_last"] = new
if not DRY:
    json.dump(state, open(STATE, "w"), indent=1)
log("done, %d playlist updates%s" % (changes, " (dry run)" if DRY else ""))
