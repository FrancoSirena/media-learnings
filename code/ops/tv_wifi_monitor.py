#!/usr/bin/env python3
"""TV Wi-Fi health monitor (systemd: streamnico-wifi-monitor).

While Jellyfin plays a video, every 10 s: ping the playing device, and record what the
server itself is doing (disk busy %, bytes sent, qBittorrent speed). Logs one line per
sample to ops/tv_wifi.log. If the link to the TV degrades for a minute (avg ping > 30 ms
or > 10 % loss) while the server is calm, emails once (max every 2 h) so the cause is
known: Wi-Fi, not the server. Logs recovery too.
"""
import json
import os
import re
import subprocess
import sys
import time
import urllib.request

HOME = "/home/franco_sirena/streamnico"
LOG = HOME + "/ops/tv_wifi.log"
STATE = HOME + "/ops/.tv_wifi_state.json"
DISK = "sda"
NIC = "enp3s0"
EVERY = 10
BAD_RTT_MS = 30.0
BAD_LOSS = 0.10
BAD_FOR = 6            # consecutive bad samples (= 1 minute) before alerting
ALERT_EVERY = 2 * 3600
TV_IP = "192.168.68.59"   # Jellyfin treats only this address as "remote" -> 15 Mbit/s cap

TOKEN = re.search(r"([0-9a-f]{32})", open(HOME + "/ops/playback_guard.py").read()).group(1)


def jf(path):
    req = urllib.request.Request("http://127.0.0.1:8096" + path,
                                 headers={"Authorization": 'MediaBrowser Token="%s"' % TOKEN})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.load(r)


def playing():
    """[(client ip, device, title, play method)] for videos playing now (not paused)."""
    out = []
    for s in jf("/Sessions?ActiveWithinSeconds=120"):
        n = s.get("NowPlayingItem") or {}
        ps = s.get("PlayState") or {}
        if n.get("MediaType") != "Video" or ps.get("IsPaused"):
            continue
        ip = (s.get("RemoteEndPoint") or "").replace("::ffff:", "")
        out.append((ip, s.get("DeviceName", "?"), n.get("Name", "?"), ps.get("PlayMethod", "?")))
    return out


def ping(ip):
    """(avg rtt ms, max rtt ms, loss fraction) from 5 quick pings."""
    try:
        r = subprocess.run(["ping", "-c", "5", "-i", "0.2", "-W", "1", "-q", ip],
                           capture_output=True, text=True, timeout=10).stdout
    except Exception:
        return None, None, 1.0
    loss = re.search(r"([\d.]+)% packet loss", r)
    rtt = re.search(r"= [\d.]+/([\d.]+)/([\d.]+)/", r)
    return (float(rtt.group(1)) if rtt else None, float(rtt.group(2)) if rtt else None,
            float(loss.group(1)) / 100 if loss else 1.0)


def disk_ticks():
    for line in open("/proc/diskstats"):
        f = line.split()
        if f[2] == DISK:
            return int(f[12])            # ms spent doing I/O
    return 0


def tx_bytes():
    return int(open("/sys/class/net/%s/statistics/tx_bytes" % NIC).read())


def qbit_speed():
    """(down MB/s, up MB/s) using the playback guard's qBittorrent helper."""
    try:
        g = {}
        exec(open(HOME + "/ops/playback_guard.py").read().split("last_watch = 0")[0], g)
        t = json.loads(g["qb_call"]("/transfer/info"))
        return t["dl_info_speed"] / 1e6, t["up_info_speed"] / 1e6
    except Exception:
        return None, None


def log(line):
    if os.path.exists(LOG) and os.path.getsize(LOG) > 5e6:
        os.replace(LOG, LOG + ".1")
    with open(LOG, "a") as f:
        f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + line + "\n")


def notify(subject, body):
    subprocess.run([sys.executable, HOME + "/notify.py", subject, body], timeout=60)


def main():
    try:
        st = json.load(open(STATE))
    except Exception:
        st = {"last_alert": 0}
    bad_run, degraded, worst = 0, False, None
    t_prev, d_prev, b_prev = time.time(), disk_ticks(), tx_bytes()
    while True:
        time.sleep(EVERY)
        now, d_now, b_now = time.time(), disk_ticks(), tx_bytes()
        dt = max(now - t_prev, 1)
        disk_util = min(100.0, (d_now - d_prev) / (dt * 10))
        out_mbit = (b_now - b_prev) * 8 / dt / 1e6
        t_prev, d_prev, b_prev = now, d_now, b_now
        try:
            sessions = playing()
        except Exception as e:
            log("jellyfin unreachable: %s" % e)
            continue
        if not sessions:
            if degraded:
                log("playback stopped while link was degraded")
            bad_run, degraded, worst = 0, False, None
            continue
        ip, dev, title, method = sessions[0]
        if "samsung" in dev.lower() and ip != TV_IP and st.get("ip_warned") != ip:
            st["ip_warned"] = ip
            json.dump(st, open(STATE, "w"))
            log("TV is at %s, not %s: the 15 Mbit/s cap does not apply" % (ip, TV_IP))
            try:
                notify("Streamnico: the TV changed address",
                       "The Samsung TV is now at %s instead of %s, so the server's 15 Mbit/s Wi-Fi cap no longer "
                       "applies to it. Fix: reserve %s for the TV in the router, or update LocalNetworkSubnets "
                       "(see ~/streamnico/ops/README.md)." % (ip, TV_IP, TV_IP))
            except Exception as e:
                log("email failed: %s" % e)
        avg, mx, loss = ping(ip)
        qd, qu = qbit_speed()
        bad = avg is None or avg > BAD_RTT_MS or loss > BAD_LOSS
        server_busy = disk_util > 70
        log("%s %s | %s | ping avg %s max %s loss %d%% | server out %.1f Mbit/s, disk %d%% busy, qbit %s/%s MB/s%s"
            % (dev, ip, title[:40] + " (" + method + ")",
               "%.0fms" % avg if avg is not None else "-", "%.0fms" % mx if mx is not None else "-",
               loss * 100, out_mbit, disk_util,
               "%.1f" % qd if qd is not None else "?", "%.1f" % qu if qu is not None else "?",
               "  << WIFI BAD" if bad else ""))
        if bad:
            bad_run += 1
            worst = max(worst or 0, avg or 999)
        else:
            if degraded:
                log("link to %s recovered (worst avg ping %.0f ms)" % (dev, worst or 0))
            bad_run, degraded, worst = 0, False, None
        if bad_run >= BAD_FOR and not degraded:
            degraded = True
            log("Wi-Fi to %s degraded for 1 min" % dev)
            if now - st.get("last_alert", 0) > ALERT_EVERY:
                st["last_alert"] = now
                json.dump(st, open(STATE, "w"))
                cause = ("The server was busy too (disk %d%%), so both may play a part." % disk_util) if server_busy \
                    else "The server was calm (disk %d%% busy, qBittorrent %s MB/s down), so this is the Wi-Fi, not the server." \
                         % (disk_util, "%.1f" % qd if qd is not None else "?")
                try:
                    notify("Streamnico: Wi-Fi to the TV is struggling",
                           "While playing %s on %s (%s), the Wi-Fi link to the TV got slow for over a minute: "
                           "average ping %.0f ms (normal is under 10), %d%% packets lost.\n\n%s\n\n"
                           "If it keeps spinning: in Moonfin set max bitrate to 10 Mbit/s for this title, "
                           "or check what else is using the Wi-Fi.\n\nDetails: ~/streamnico/ops/tv_wifi.log"
                           % (title, dev, method, avg or 0, loss * 100, cause))
                except Exception as e:
                    log("email failed: %s" % e)


if __name__ == "__main__":
    main()
