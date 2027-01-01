#!/usr/bin/env python3
"""Pre-extract embedded text subtitles (and any image subtitle Jellyfin auto-selects) so playback never triggers a full-file read.

Jellyfin extracts ALL embedded text subtitle tracks of a file (one full read of the file)
the first time a client asks for any of them. On the USB drive that took 1-9 minutes and
competed with the stream being watched. Running this nightly makes every play a cache hit.
Skips tracks already cached under their current number; pauses whenever someone is watching.
"""
import json, os, sys, time, urllib.request
TOKEN = "<REDACTED_JELLYFIN_TOKEN>"
BASE = "http://127.0.0.1:8096"
CACHE = "/home/franco_sirena/streamnico/jellyfin/data/data/subtitles"
TEXT = {"subrip", "srt", "ass", "ssa", "mov_text", "webvtt", "text"}
H = {"Authorization": f"MediaBrowser Token=\"{TOKEN}\""}

def get(path, timeout=60):
    return urllib.request.urlopen(urllib.request.Request(BASE + path, headers=H), timeout=timeout)

def someone_watching():
    try:
        return any(s.get("NowPlayingItem") for s in json.load(get("/Sessions")))
    except Exception:
        return False

def cached_idx(cdir):
    """Track numbers with a finished extraction (Jellyfin writes <idx>.<fmt>.meta when done).
    Numbers shift when external subtitle files are added next to a video (e.g. by Bazarr),
    so a cache folder can exist but hold the old numbers."""
    try:
        return {f.split(".")[0] for f in os.listdir(cdir) if f.endswith(".meta")}
    except FileNotFoundError:
        return set()

IMAGE = {"pgssub", "dvdsub", "dvbsub", "hdmv_pgs_subtitle"}

def post(path, timeout=60):
    req = urllib.request.Request(BASE + path, data=b"{}", headers={**H, "Content-Type": "application/json"}, method="POST")
    return urllib.request.urlopen(req, timeout=timeout)

USER_ID = json.load(get("/Users"))[0]["Id"]
items = json.load(get("/Items?Recursive=true&IncludeItemTypes=Movie,Episode&Fields=MediaSources"))["Items"]
todo = []
for it in items:
    for ms in it.get("MediaSources", [])[:1]:
        gid = ms["Id"]; dashed = f"{gid[:8]}-{gid[8:12]}-{gid[12:16]}-{gid[16:20]}-{gid[20:]}"
        cdir = os.path.join(CACHE, gid[:2], dashed)
        label = (it.get("SeriesName") or it["Name"], it["Name"])
        # 1) text tracks: one request extracts all embedded text tracks of the file
        subs = [s for s in ms.get("MediaStreams", []) if s["Type"] == "Subtitle" and not s.get("IsExternal")
                and (s.get("Codec") or "").lower() in TEXT]
        have = cached_idx(cdir)
        if subs and any(str(x["Index"]) not in have for x in subs):
            todo.append((*label, it["Id"], gid, subs[0]["Index"], "srt"))
        # 2) image track (PGS/DVD) that Jellyfin would switch on by itself at play time
        #    (forced/default flags). Each image track is a separate full-file read, so only that one.
        if any((s.get("Codec") or "").lower() in IMAGE for s in ms.get("MediaStreams", [])):
            try:
                src = json.load(post(f"/Items/{it['Id']}/PlaybackInfo?UserId={USER_ID}"))["MediaSources"][0]
            except Exception as e:
                print("  PlaybackInfo failed", label, e); continue
            d = src.get("DefaultSubtitleStreamIndex")
            st = [s for s in src["MediaStreams"] if s["Index"] == d and not s.get("IsExternal")]
            if st and (st[0].get("Codec") or "").lower() in IMAGE:
                codec = st[0]["Codec"].lower()
                cached = str(d) in have
                if not cached:
                    todo.append((*label, it["Id"], gid, d, codec))
print(time.strftime("%F %T"), f"{len(todo)} files need subtitle extraction", flush=True)
if "--dry-run" in sys.argv:
    for x in todo: print("  would extract", x[5], x[0], "/", x[1], "track", x[4])
    sys.exit(0)
deadline = time.time() + float(sys.argv[1]) * 3600 if len(sys.argv) > 1 and sys.argv[1] != "--dry-run" else None
for name, ep, iid, msid, idx, fmt in todo:
    if deadline and time.time() > deadline: print("time budget reached, stopping"); break
    while someone_watching(): time.sleep(120)
    t = time.time()
    try:
        get(f"/Videos/{iid}/{msid}/Subtitles/{idx}/0/Stream.{fmt}", timeout=3600).read()
        print(f"  ok  {time.time()-t:5.0f}s  {fmt:7s} {name} / {ep}", flush=True)
    except Exception as e:
        print(f"  ERR {name} / {ep}: {e}", flush=True)
print(time.strftime("%F %T"), "done", flush=True)
