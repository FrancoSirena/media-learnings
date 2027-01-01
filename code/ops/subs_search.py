#!/usr/bin/env python3
"""Paced subtitle search for Bazarr, with a Redis cache of failed searches.

Bazarr's own "search for missing subtitles" jobs are set to Never (2026-12-28): searching all
~200 missing item/languages every 6 h hit subdl's daily limit. This job replaces them:

* each run (cron, hourly) starts at most BATCH single-item searches, spread over the run with
  random pauses, so requests never arrive in one burst;
* a search Bazarr finished without finding the language is remembered in Redis
  (subs:fail:<kind>:<id>:<lang>) for 48 h plus a random 0-24 h, so retries are spread out
  instead of all coming back in the same window;
* Bazarr runs each search in the background, so results are checked on the next run:
  subs:pending:<kind>:<id>:<lang> marks a started search.

  python3 subs_search.py            normal run
  python3 subs_search.py --dry-run  show what would be searched, change nothing
  python3 subs_search.py --status   counts of missing / cached failures / pending
"""
import fcntl, json, random, socket, sys, time, urllib.parse, urllib.request

BATCH = 6                       # searches started per run (hourly -> at most 144/day)
FAIL_TTL = 48 * 3600            # minimum wait after a failed search
FAIL_JITTER = 24 * 3600         # plus a random 0..24 h, so retries are spaced out
PENDING_TTL = 6 * 3600          # safety: a pending mark never lives longer than this
CHECK_AFTER = 15 * 60           # give Bazarr this long before judging a search
PAUSE = (20, 90)                # random seconds between two searches in one run
BAZARR = "http://127.0.0.1:6767"
CONFIG = "/home/franco_sirena/streamnico/bazarr/config/config.yaml"
LOCK = "/home/franco_sirena/streamnico/ops/.subs_search.lock"


def bazarr_key():
    for line in open(CONFIG):            # avoid a yaml dependency: auth.apikey is "  apikey: xxx"
        s = line.strip()
        if s.startswith("apikey:"):
            return s.split(":", 1)[1].strip().strip("'\"")
    raise SystemExit("no apikey in bazarr config")


KEY = bazarr_key()


def api(method, path, params=None, timeout=60):
    url = BAZARR + path + ("?" + urllib.parse.urlencode(params) if params else "")
    req = urllib.request.Request(url, method=method, headers={"X-API-KEY": KEY})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read()
        return json.loads(body) if body else None


class Redis:
    """Just enough RESP for GET/SET/DEL/KEYS/TTL, without a client library."""
    def __init__(self, host="127.0.0.1", port=6379):
        self.s = socket.create_connection((host, port), timeout=10)
        self.f = self.s.makefile("rb")

    def cmd(self, *args):
        out = [f"*{len(args)}\r\n".encode()]
        for a in args:
            a = str(a).encode()
            out.append(b"$%d\r\n%s\r\n" % (len(a), a))
        self.s.sendall(b"".join(out))
        return self._read()

    def _read(self):
        line = self.f.readline()
        t, rest = line[:1], line[1:-2]
        if t == b"+": return rest.decode()
        if t == b"-": raise RuntimeError(rest.decode())
        if t == b":": return int(rest)
        if t == b"$":
            n = int(rest)
            if n < 0: return None
            data = self.f.read(n + 2)[:-2]
            return data.decode()
        if t == b"*":
            return [self._read() for _ in range(int(rest))]
        raise RuntimeError(f"bad reply {line!r}")


def missing():
    """Current wanted list as {key: search params}. key = kind:id:lang (lang may carry :hi/:forced)."""
    items = {}
    for ep in api("GET", "/api/episodes/wanted", {"start": 0, "length": -1})["data"]:
        for m in ep["missing_subtitles"]:
            k = f"ep:{ep['sonarrEpisodeId']}:{m['code2']}" + (":hi" if m.get("hi") else "") + (":forced" if m.get("forced") else "")
            items[k] = ("PATCH", "/api/episodes/subtitles",
                        {"seriesid": ep["sonarrSeriesId"], "episodeid": ep["sonarrEpisodeId"], "language": m["code2"],
                         "hi": str(bool(m.get("hi"))).lower(), "forced": str(bool(m.get("forced"))).lower()},
                        f"{ep['seriesTitle']} {ep['episode_number']} [{m['code2']}]")
    for mv in api("GET", "/api/movies/wanted", {"start": 0, "length": -1})["data"]:
        for m in mv["missing_subtitles"]:
            k = f"mv:{mv['radarrId']}:{m['code2']}" + (":hi" if m.get("hi") else "") + (":forced" if m.get("forced") else "")
            items[k] = ("PATCH", "/api/movies/subtitles",
                        {"radarrid": mv["radarrId"], "language": m["code2"],
                         "hi": str(bool(m.get("hi"))).lower(), "forced": str(bool(m.get("forced"))).lower()},
                        f"{mv['title']} [{m['code2']}]")
    return items


def log(msg):
    print(time.strftime("%F %T"), msg, flush=True)


def main():
    dry = "--dry-run" in sys.argv
    r = Redis()
    want = missing()
    fails = {k.split(":", 2)[2] for k in (r.cmd("KEYS", "subs:fail:*") or [])}
    pend = {k.split(":", 2)[2] for k in (r.cmd("KEYS", "subs:pending:*") or [])}

    if "--status" in sys.argv:
        ttls = sorted(r.cmd("TTL", f"subs:fail:{k}") for k in fails)
        print(f"missing {len(want)} | cached failures {len(fails)} | pending {len(pend)} | "
              f"eligible now {len([k for k in want if k not in fails and k not in pend])}")
        if ttls:
            print(f"next retries in {ttls[0]/3600:.1f} h .. {ttls[-1]/3600:.1f} h")
        return

    # 1) judge searches started on an earlier run
    now = time.time()
    for k in sorted(pend):
        started = float(r.cmd("GET", f"subs:pending:{k}") or 0)
        if now - started < CHECK_AFTER:
            continue
        if dry:
            log(f"would judge {k}: {'still missing' if k in want else 'found'}")
            continue
        r.cmd("DEL", f"subs:pending:{k}")
        if k in want:
            ttl = FAIL_TTL + random.randint(0, FAIL_JITTER)
            r.cmd("SET", f"subs:fail:{k}", time.strftime("%F %T"), "EX", ttl)
            log(f"not found  {want[k][3]}  -> next try in {ttl/3600:.1f} h")
        else:
            log(f"found      {k}")

    # 2) start a few new searches, spread over this run
    eligible = [k for k in want if k not in fails and k not in pend]
    random.shuffle(eligible)
    batch = eligible[:BATCH]
    log(f"missing {len(want)}, cached failures {len(fails)}, pending {len(pend)}, eligible {len(eligible)}, searching {len(batch)}")
    for i, k in enumerate(batch):
        method, path, params, label = want[k]
        if dry:
            log(f"would search {label}")
            continue
        if i:
            time.sleep(random.randint(*PAUSE))
        try:
            api(method, path, params)
            r.cmd("SET", f"subs:pending:{k}", str(time.time()), "EX", PENDING_TTL)
            log(f"searching  {label}")
        except Exception as e:
            log(f"ERR        {label}: {e}")


if __name__ == "__main__":
    if "--status" in sys.argv or "--dry-run" in sys.argv:
        main(); sys.exit(0)   # read-only: no lock needed
    lock = open(LOCK, "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        sys.exit(0)  # previous run still going
    main()
