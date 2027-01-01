"""Generate the Streamnico Grafana dashboard (provisioned from monitoring/grafana/dashboards)."""
import json, os

P = {"type": "prometheus", "uid": "prom"}
L = {"type": "loki", "uid": "loki"}
panels, y = [], [0]


def ts(title, targets, unit, w=12, h=8, x=0, ds=P, desc="", stack=False, thresholds=None, minv=0):
    p = {"type": "timeseries", "title": title, "description": desc, "datasource": ds,
         "gridPos": {"x": x, "y": y[0], "w": w, "h": h},
         "fieldConfig": {"defaults": {"unit": unit, "min": minv, "custom": {"lineWidth": 1, "fillOpacity": 12,
                                                                            "showPoints": "never", "spanNulls": 60000,
                                                                            "stacking": {"mode": "normal" if stack else "none"}}},
                         "overrides": []},
         "options": {"legend": {"displayMode": "list", "placement": "bottom"}, "tooltip": {"mode": "multi", "sort": "desc"}},
         "targets": [dict(t, refId=chr(65 + i), datasource=ds) for i, t in enumerate(targets)]}
    if thresholds:
        p["fieldConfig"]["defaults"]["thresholds"] = {"mode": "absolute", "steps": thresholds}
        p["fieldConfig"]["defaults"]["custom"]["thresholdsStyle"] = {"mode": "line+area"}
    panels.append(p)
    return p


def stat(title, expr, unit, x, w=6, ds=P, steps=None, desc="", loki=False, legend=None):
    t = {"expr": expr, "refId": "A", "datasource": ds}
    if legend:
        t["legendFormat"] = legend
    if loki:
        t["queryType"] = "range"
    panels.append({"type": "stat", "title": title, "description": desc, "datasource": ds,
                   "gridPos": {"x": x, "y": y[0], "w": w, "h": 4},
                   "fieldConfig": {"defaults": {"unit": unit, "decimals": 0, "color": {"mode": "thresholds"},
                                                "thresholds": {"mode": "absolute", "steps": steps or [{"color": "green", "value": None}]}}},
                   "options": {"colorMode": "background", "graphMode": "area", "reduceOptions": {"calcs": ["lastNotNull"]}},
                   "targets": [t]})


def row(title):
    panels.append({"type": "row", "title": title, "collapsed": False, "gridPos": {"x": 0, "y": y[0], "w": 24, "h": 1}})
    y[0] += 1


SDA_BUSY = 'rate(system_disk_io_time_seconds_total{device="sda"}[$__rate_interval]) * 100'
# One series per TV: the IP in each tv_wifi.log line is mapped to a name (KNOWN_TVS in ops/tv_wifi_monitor.py).
TV_NAME = ('label_format tv=`{{ if or (eq .ip "192.168.68.58") (eq .ip "192.168.68.59") }}TV 1{{ else if eq .ip "192.168.68.68" }}TV 2 (capped)'
           '{{ else }}{{ .ip }}{{ end }}`')
PING_BY_TV = ('avg by (tv) (avg_over_time({service_name="tv_wifi.log"} |~ "ping avg" '
              '| regexp `(?P<ip>[0-9.]+) \\| .* ping avg (?P<ping>[0-9]+)ms` | ' + TV_NAME + ' | unwrap ping [%s]))')
PING = PING_BY_TV % "$__auto"
NET_OUT = 'rate(system_network_io_bytes_total{device="enp3s0",direction="transmit"}[$__rate_interval]) * 8 / 1e6'
CPU = '100 * (1 - sum(rate(system_cpu_time_seconds_total{state="idle"}[$__rate_interval])) / sum(rate(system_cpu_time_seconds_total[$__rate_interval])))'

row("Right now")
stat("TV Wi-Fi ping", PING_BY_TV % "2m",
     "ms", 0, ds=L, loki=True, legend="{{tv}}", desc="Only measured while something is playing on the TV. Normal is 2-10 ms; above 30 ms is when spinners start.",
     steps=[{"color": "green", "value": None}, {"color": "orange", "value": 20}, {"color": "red", "value": 30}])
stat("Sending to the network", NET_OUT, "Mbits", 6, desc="Mostly Jellyfin streaming to the TV.",
     steps=[{"color": "green", "value": None}, {"color": "orange", "value": 25}])
stat("Media disk busy (USB Passport)", SDA_BUSY, "percent", 12,
     steps=[{"color": "green", "value": None}, {"color": "orange", "value": 60}, {"color": "red", "value": 90}])
stat("CPU", CPU, "percent", 18, steps=[{"color": "green", "value": None}, {"color": "orange", "value": 70}, {"color": "red", "value": 90}])
y[0] += 4

row("Playback health: everything on one timeline")
ts("TV Wi-Fi ping (ms)", [{"expr": PING, "legendFormat": "{{tv}}", "queryType": "range"}], "ms", ds=L, x=0,
   desc="From ops/tv_wifi_monitor.py, every 10 s while a TV plays something; one line per TV.",
   thresholds=[{"color": "transparent", "value": None}, {"color": "red", "value": 30}])
ts("Network (Mbit/s)", [
    {"expr": NET_OUT, "legendFormat": "sent (to TV etc.)"},
    {"expr": 'rate(system_network_io_bytes_total{device="enp3s0",direction="receive"}[$__rate_interval]) * 8 / 1e6', "legendFormat": "received"},
    {"expr": 'rate(container_network_io_usage_rx_bytes_total{container_name="gluetun"}[$__rate_interval]) * 8 / 1e6', "legendFormat": "via VPN (downloads)"},
], "Mbits", x=12)
y[0] += 8
ts("Disk busy %", [
    {"expr": SDA_BUSY, "legendFormat": "USB Passport (media)"},
    {"expr": 'rate(system_disk_io_time_seconds_total{device="nvme0n1"}[$__rate_interval]) * 100', "legendFormat": "internal SSD"},
], "percent", x=0, desc="Share of time the disk was working. The Passport is a shingled (SMR) drive: lots of small writes make it slow.",
   thresholds=[{"color": "transparent", "value": None}, {"color": "red", "value": 90}])
ts("Who is using the media disk (MB/s)", [
    {"expr": 'topk(6, sum by (container_name, operation) (rate(container_blockio_io_service_bytes_recursive_total{device_major="8"}[$__rate_interval])) / 1e6) > 0.05',
     "legendFormat": "{{container_name}} {{operation}}"},
], "MBs", x=12, desc="Per container, reads and writes on the USB Passport.")
y[0] += 8

row("Containers")
ts("CPU by container (% of one core)", [
    {"expr": 'topk(8, rate(container_cpu_usage_nanoseconds_total[$__rate_interval]) / 1e7) > 1', "legendFormat": "{{container_name}}"}], "percent", x=0)
ts("Memory by container", [
    {"expr": 'topk(10, container_memory_usage_total_bytes)', "legendFormat": "{{container_name}}"}], "bytes", x=12)
y[0] += 8
ts("CPU total %", [{"expr": CPU, "legendFormat": "cpu"}], "percent", x=0, w=8)
ts("Memory", [{"expr": 'sum(system_memory_usage_bytes{state="used"})', "legendFormat": "used"},
              {"expr": 'sum(system_memory_usage_bytes{state=~"cached|buffered"})', "legendFormat": "cache"}],
   "bytes", x=8, w=8, stack=True)
ts("Disk space used %", [
    {"expr": '100 * sum by (mountpoint) (system_filesystem_usage_bytes{state="used"}) / sum by (mountpoint) (system_filesystem_usage_bytes)',
     "legendFormat": "{{mountpoint}}"}], "percent", x=16, w=8,
   thresholds=[{"color": "transparent", "value": None}, {"color": "red", "value": 90}])
y[0] += 8

row("WD Passport (media disk): space")


def du(field, rng="2h"):
    # hourly line from ops/disk_usage.py, e.g. "passport used_gb=1228.8 free_gb=3481.4 movies_gb=888.6 ..."
    return ('max(max_over_time({service_name="disk_usage.log"} | regexp `%s_gb=(?P<v>[0-9.]+)` | unwrap v [%s]))'
            % (field, rng))


stat("Free space", du("free", "3h"), "decgbytes", 0, w=6, ds=L, loki=True,
     steps=[{"color": "red", "value": None}, {"color": "orange", "value": 250}, {"color": "green", "value": 500}],
     desc="Measured every hour by ops/disk_usage.py.")
stat("Used", du("used", "3h"), "decgbytes", 6, w=6, ds=L, loki=True)
stat("Movies", du("movies", "3h"), "decgbytes", 12, w=4, ds=L, loki=True)
stat("Shows", du("tv", "3h"), "decgbytes", 16, w=4, ds=L, loki=True)
stat("Seeding only", du("seeding_only", "3h"), "decgbytes", 20, w=4, ds=L, loki=True,
     desc="Finished downloads that are not in the library: space you would get back by deleting them.")
for _p in panels[-5:]:
    _p["fieldConfig"]["defaults"]["decimals"] = 1      # 3.5 TB, not 3 TB
y[0] += 4
p = ts("Space used by folder (GB)", [
    {"expr": du("movies"), "legendFormat": "Movies", "queryType": "range"},
    {"expr": du("tv"), "legendFormat": "Shows", "queryType": "range"},
    {"expr": du("music"), "legendFormat": "Music", "queryType": "range"},
    {"expr": du("seeding_only"), "legendFormat": "Seeding only (not in library)", "queryType": "range"},
], "decgbytes", x=0, ds=L, stack=True,
   desc="Movies and shows include the files you are still seeding (same file, linked in two places).")
p["fieldConfig"]["defaults"]["custom"]["spanNulls"] = 3 * 3600 * 1000
p = ts("Used vs free (GB)", [
    {"expr": du("used"), "legendFormat": "Used", "queryType": "range"},
    {"expr": du("free"), "legendFormat": "Free", "queryType": "range"},
], "decgbytes", x=12, ds=L, stack=True)
p["fieldConfig"]["defaults"]["custom"]["spanNulls"] = 3 * 3600 * 1000
y[0] += 8

row("Logs")
panels.append({"type": "logs", "title": "Problems (all containers)", "datasource": L,
               "gridPos": {"x": 0, "y": y[0], "w": 24, "h": 10},
               "options": {"showTime": True, "wrapLogMessage": True, "sortOrder": "Descending", "enableLogDetails": True},
               "targets": [{"refId": "A", "datasource": L,
                            "expr": '{container_name=~".+", container_name!~"loki|otelcol|grafana|prometheus|trivy|[a-z]+_[a-z]+"} |~ "(?i)(error|fail|exception|traceback|unhealthy|WIFI BAD|degraded)" !~ "(?i)(level=info|\\\\[INF\\\\])"'}]})
y[0] += 10
panels.append({"type": "logs", "title": "Ops scripts (watchdog, Wi-Fi monitor, download doctor, tracker)", "datasource": L,
               "gridPos": {"x": 0, "y": y[0], "w": 24, "h": 10},
               "options": {"showTime": True, "wrapLogMessage": True, "sortOrder": "Descending"},
               "targets": [{"refId": "A", "datasource": L, "expr": '{container_name="ops"}'}]})

dash = {"uid": "streamnico", "title": "Streamnico", "tags": ["streamnico"], "timezone": "browser",
        "refresh": "30s", "time": {"from": "now-6h", "to": "now"}, "schemaVersion": 39, "editable": True,
        "graphTooltip": 1, "panels": panels}
out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "grafana", "dashboards", "streamnico.json")
json.dump(dash, open(out, "w"), indent=1)
print("wrote", out, len(panels), "panels")
