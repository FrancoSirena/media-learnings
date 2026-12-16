#!/usr/bin/env python3
"""Pre-extract embedded text subtitles so playback never triggers a full-file read.

Jellyfin extracts ALL embedded text subtitle tracks of a file (one full read of the file)
the first time a client asks for any of them. On the USB drive that took 1-9 minutes and
competed with the stream being watched. Running this nightly makes every play a cache hit.
Skips files already cached; pauses whenever someone is watching.
"""
import json, os, sys, time, urllib.request
TOKEN = "<REDACTED_JELLYFIN_KEY>"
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

items = json.load(get("/Items?Recursive=true&IncludeItemTypes=Movie,Episode&Fields=MediaSources"))["Items"]
todo = []
for it in items:
    for ms in it.get("MediaSources", [])[:1]:
        subs = [s for s in ms.get("MediaStreams", []) if s["Type"] == "Subtitle" and not s.get("IsExternal")
                and (s.get("Codec") or "").lower() in TEXT]
        if not subs: continue
        gid = ms["Id"]; dashed = f"{gid[:8]}-{gid[8:12]}-{gid[12:16]}-{gid[16:20]}-{gid[20:]}"
        if os.path.isdir(os.path.join(CACHE, gid[:2], dashed)): continue
        todo.append((it.get("SeriesName") or it["Name"], it["Name"], it["Id"], gid, subs[0]["Index"]))
print(time.strftime("%F %T"), f"{len(todo)} files need subtitle extraction", flush=True)
deadline = time.time() + float(sys.argv[1]) * 3600 if len(sys.argv) > 1 else None
for name, ep, iid, msid, idx in todo:
    if deadline and time.time() > deadline: print("time budget reached, stopping"); break
    while someone_watching(): time.sleep(120)
    t = time.time()
    try:
        get(f"/Videos/{iid}/{msid}/Subtitles/{idx}/0/Stream.srt", timeout=3600).read()
        print(f"  ok  {time.time()-t:5.0f}s  {name} / {ep}", flush=True)
    except Exception as e:
        print(f"  ERR {name} / {ep}: {e}", flush=True)
print(time.strftime("%F %T"), "done", flush=True)
