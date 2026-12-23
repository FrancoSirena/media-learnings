import json, urllib.request, urllib.parse, re
src = open("/home/franco_sirena/streamnico/docker-compose.yml").read()
KEY = re.search(r"JELLYFIN_TOKEN: *([0-9a-f]{32})", src).group(1)
B = "http://127.0.0.1:8096"
def g(p, data=None, method=None):
    r = urllib.request.Request(B + p, data=data, method=method, headers={"Authorization": "MediaBrowser Token=\"%s\"" % KEY, "Content-Type": "application/json"})
    with urllib.request.urlopen(r, timeout=60) as x:
        b = x.read(); return json.loads(b) if b else None
uid = [u for u in g("/Users") if u["Policy"]["IsAdministrator"]][0]["Id"]
items = g("/Items?" + urllib.parse.urlencode({"userId": uid, "IncludeItemTypes": "Audio", "Recursive": "true",
          "Fields": "Genres,ProductionYear,AlbumArtist,Path", "EnableUserData": "true", "Limit": 20000}))["Items"]
out = [{"id": i["Id"], "name": i["Name"], "artist": (i.get("Artists") or [i.get("AlbumArtist")])[0], "aa": i.get("AlbumArtist"),
        "album": i.get("Album"), "year": i.get("ProductionYear"), "genres": i.get("Genres"), "secs": (i.get("RunTimeTicks") or 0) // 10**7,
        "plays": (i.get("UserData") or {}).get("PlayCount", 0), "fav": (i.get("UserData") or {}).get("IsFavorite")} for i in items]
json.dump({"uid": uid, "tracks": out}, open("/tmp/jflib.json", "w"), ensure_ascii=False)
print(len(out), "tracks")
