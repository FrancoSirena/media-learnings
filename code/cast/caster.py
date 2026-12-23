#!/usr/bin/env python3
"""Plays the music app's queue on Google Cast speakers/displays on the home network.

Runs in its own container on the host network (mDNS discovery needs it), on :8094.
Only the music app talks to it, with the token in /secrets/cast_token.
The queue lives here, not on the phone, so it keeps going when the phone sleeps.

API (JSON, header X-Cast-Token):
  GET  /devices                     -> [{id, name, model, kind}]
  GET  /status                      -> {device, name, pos, ids, state, t, d, vol}
  POST /queue {device, items, pos, t, force}
        items: [{id, path, ctype, title, artist, album, img, dur}]  (paths are on the music app)
        Same song already playing on that device and not force -> only the list/position change.
  POST /cmd {op: play|pause|seek|vol|stop, v}
Finished/skipped songs are logged to the music app's /api/play like the phone does.
"""
import json, os, socket, threading, time, traceback, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pychromecast
import zeroconf

PORT = int(os.environ.get("PORT", "8094"))
MUSIC = os.environ.get("MUSIC_URL", "http://127.0.0.1:8091")
MUSIC_PORT = int(os.environ.get("MUSIC_PUBLIC_PORT", "8091"))
TOKEN = open(os.environ.get("TOKEN_FILE", "/secrets/cast_token")).read().strip()

zconf = zeroconf.Zeroconf()
browser = pychromecast.discovery.CastBrowser(pychromecast.discovery.SimpleCastListener(), zconf)
browser.start_discovery()

lock = threading.RLock()
S = {"uuid": None, "cc": None, "items": [], "pos": -1, "url": None,
     "seen": False, "loaded_at": 0, "listened": 0.0, "last_t": None, "logged": False, "ended": False}


def log(*a):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), *a, flush=True)


def devices():
    out = []
    for uuid, ci in list(browser.devices.items()):
        out.append({"id": str(uuid), "name": ci.friendly_name, "model": ci.model_name,
                    "kind": "group" if ci.cast_type == "group" else ("display" if ci.cast_type == "cast" else "speaker")})
    return sorted(out, key=lambda d: d["name"].lower())


def lan_ip(host):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect((host, 8009)); return s.getsockname()[0]
    finally:
        s.close()


def connect(uuid):
    """Chromecast object for this device, reusing the current connection."""
    if S["cc"] is not None and S["uuid"] == uuid:
        return S["cc"]
    ci = next((c for u, c in browser.devices.items() if str(u) == uuid), None)
    if not ci:
        raise ValueError("That device isn't on the network right now")
    if S["cc"] is not None:
        try: S["cc"].disconnect(timeout=3)
        except Exception: pass
    cc = pychromecast.get_chromecast_from_cast_info(ci, zconf)
    cc.wait(timeout=15)
    S.update(uuid=uuid, cc=cc, base="http://%s:%d" % (lan_ip(ci.host), MUSIC_PORT))
    return cc


def log_play(why):
    it = cur_item()
    if not it or S["logged"] or S["listened"] < 3:
        return
    S["logged"] = True
    body = json.dumps({"id": it["id"], "secs": round(S["listened"], 1), "dur": it.get("dur", 0),
                       "a": it.get("artist", ""), "why": "cast-" + why}).encode()
    try:
        urllib.request.urlopen(urllib.request.Request(MUSIC + "/api/play", body, {"Content-Type": "application/json"}), timeout=10)
    except Exception as e:
        log("play log failed", e)


def cur_item():
    return S["items"][S["pos"]] if 0 <= S["pos"] < len(S["items"]) else None


def play_pos(pos, t=0):
    it = S["items"][pos]
    S.update(pos=pos, seen=False, loaded_at=time.time(), listened=0.0, last_t=None, logged=False, ended=False)
    url = S["base"] + it["path"]
    S["url"] = url
    meta = {"metadataType": 3, "title": it.get("title", ""), "artist": it.get("artist", ""),
            "albumName": it.get("album", ""),
            "images": [{"url": S["base"] + it["img"]}] if it.get("img") else []}
    mc = S["cc"].media_controller
    mc.play_media(url, it.get("ctype") or "audio/mpeg", title=it.get("title"),
                  thumb=(S["base"] + it["img"]) if it.get("img") else None,
                  current_time=t or None, metadata=meta)
    log("playing", pos + 1, "/", len(S["items"]), it.get("artist"), "-", it.get("title"), "on", S["cc"].cast_info.friendly_name)


def status():
    with lock:
        cc = S["cc"]
        if cc is None or not S["items"]:
            return {"device": None}
        ms = cc.media_controller.status
        mine = ms.content_id == S["url"]
        state = ms.player_state if mine else ("BUFFERING" if time.time() - S["loaded_at"] < 15 and not S["ended"] else "IDLE")
        return {"device": S["uuid"], "name": cc.cast_info.friendly_name, "pos": S["pos"],
                "ids": [i["id"] for i in S["items"]], "state": state,
                "t": round(ms.adjusted_current_time or 0, 1) if mine else 0,
                "d": round(ms.duration or (cur_item() or {}).get("dur") or 0, 1),
                "vol": round(cc.status.volume_level, 2) if cc.status else None, "ended": S["ended"]}


def watcher():
    """Advances the queue when a song finishes; counts listened seconds."""
    while True:
        time.sleep(1)
        try:
            with lock:
                cc = S["cc"]
                if cc is None or not S["items"] or S["ended"]:
                    continue
                ms = cc.media_controller.status
                if ms.content_id != S["url"]:
                    # something else took over the device (another app or sender) after our song started
                    if S["seen"] and time.time() - S["loaded_at"] > 20:
                        log("device taken over, stopping the queue"); log_play("taken"); S["ended"] = True
                    continue
                if ms.player_state in ("PLAYING", "BUFFERING", "PAUSED"):
                    S["seen"] = True
                if ms.player_state == "PLAYING":
                    t = ms.adjusted_current_time or 0
                    if S["last_t"] is not None and 0 < t - S["last_t"] < 3:
                        S["listened"] += t - S["last_t"]
                    S["last_t"] = t
                if ms.player_state == "IDLE" and S["seen"]:
                    reason = ms.idle_reason
                    if reason == "FINISHED" or reason == "ERROR":
                        log_play("end" if reason == "FINISHED" else "error")
                        if S["pos"] + 1 < len(S["items"]):
                            play_pos(S["pos"] + 1)
                        else:
                            S["ended"] = True; log("queue finished")
                    elif reason in ("CANCELLED", "INTERRUPTED"):
                        log_play("stopped"); S["ended"] = True; log("stopped on the device:", reason)
        except Exception:
            log("watcher", traceback.format_exc())
            time.sleep(5)


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

    def ok(self):
        if self.headers.get("X-Cast-Token") != TOKEN:
            self.send(403, {"error": "forbidden"}); return False
        return True

    def do_GET(self):
        if not self.ok(): return
        try:
            if self.path == "/devices": return self.send(200, devices())
            if self.path == "/status": return self.send(200, status())
            self.send(404, {"error": "not found"})
        except Exception as e:
            log("GET", self.path, traceback.format_exc()); self.send(500, {"error": str(e)})

    def do_POST(self):
        if not self.ok(): return
        try:
            n = int(self.headers.get("Content-Length") or 0)
            b = json.loads(self.rfile.read(n) or b"{}") if n else {}
            with lock:
                if self.path == "/queue":
                    items, pos = b["items"], int(b.get("pos", 0))
                    if not items or not 0 <= pos < len(items):
                        return self.send(400, {"error": "empty queue"})
                    same_dev = S["uuid"] == b["device"] and S["cc"] is not None
                    playing_same = same_dev and not S["ended"] and cur_item() and cur_item()["id"] == items[pos]["id"] \
                        and S["cc"].media_controller.status.content_id == S["url"]
                    if playing_same and not b.get("force"):
                        S["items"], S["pos"] = items, pos       # queue edited, keep the song going
                        return self.send(200, status())
                    if not same_dev and S["cc"] is not None and not S["ended"]:
                        log_play("switch")
                        try: S["cc"].media_controller.stop()
                        except Exception: pass
                    elif same_dev:
                        log_play("skip")
                    connect(b["device"])
                    S["items"] = items
                    play_pos(pos, float(b.get("t") or 0))
                    S["cc"].media_controller.block_until_active(timeout=10)
                    return self.send(200, status())
                if self.path == "/cmd":
                    op, cc = b.get("op"), S["cc"]
                    if cc is None:
                        return self.send(409, {"error": "not casting"})
                    mc = cc.media_controller
                    if op == "play": mc.play()
                    elif op == "pause": mc.pause()
                    elif op == "seek": mc.seek(float(b.get("v") or 0))
                    elif op == "vol": cc.set_volume(max(0.0, min(1.0, float(b.get("v")))))
                    elif op == "stop":
                        log_play("stop"); st = status()
                        try: mc.stop(); cc.quit_app()     # the display goes back to its home screen
                        except Exception: pass
                        S.update(items=[], pos=-1, ended=True)
                        return self.send(200, st)
                    else:
                        return self.send(400, {"error": "unknown op"})
                    time.sleep(0.3)
                    return self.send(200, status())
            self.send(404, {"error": "not found"})
        except ValueError as e:
            self.send(404, {"error": str(e)})
        except Exception as e:
            log("POST", self.path, traceback.format_exc()); self.send(500, {"error": str(e)})


if __name__ == "__main__":
    threading.Thread(target=watcher, daemon=True).start()
    log("caster on :%d" % PORT)
    ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()
