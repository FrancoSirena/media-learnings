#!/usr/bin/env python3
"""Hourly WD Passport space report -> ops/disk_usage.log (one line, read by Grafana via Loki).

Folders are measured separately: finished downloads in complete/ are hard-linked into
movies/ and tv/, so the same bytes appear in both. "seeding_only" = files in complete/
that are NOT in the library (link count 1): space you'd get back by removing them."""
import os, shutil, subprocess, time

ROOT = "/mnt/media"
LOG = "/home/franco_sirena/streamnico/ops/disk_usage.log"
GB = 1e9


def du(path):
    out = subprocess.run(["du", "-s", "--block-size=1", path], capture_output=True, text=True).stdout
    return int(out.split()[0]) if out else 0


def seeding_only(path):
    total = 0
    for d, _, files in os.walk(path):
        for f in files:
            try:
                st = os.lstat(os.path.join(d, f))
            except OSError:
                continue
            if st.st_nlink == 1:
                total += st.st_blocks * 512
    return total


u = shutil.disk_usage(ROOT)
vals = {"used": u.used, "free": u.free, "total": u.total,
        "movies": du(ROOT + "/movies"), "tv": du(ROOT + "/tv"), "music": du(ROOT + "/music"),
        "seeding_only": seeding_only(ROOT + "/complete")}
line = "%s passport %s" % (time.strftime("%Y-%m-%d %H:%M:%S"),
                           " ".join("%s_gb=%.1f" % (k, v / GB) for k, v in vals.items()))
with open(LOG, "a") as f:
    f.write(line + "\n")
print(line)
