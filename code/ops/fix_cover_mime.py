import os, sys
from mutagen.id3 import ID3, ID3NoHeaderError
from mutagen.mp4 import MP4, MP4Cover
from mutagen.flac import FLAC
fix = "--fix" in sys.argv
root = sys.argv[1]
def real(data):
    if data[:3] == b"\xff\xd8\xff": return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n": return "image/png"
    return None
bad = 0; n = 0
for d, _, fs in os.walk(root):
    for f in fs:
        p = os.path.join(d, f); ext = f.lower().rsplit(".", 1)[-1]
        try:
            if ext == "mp3":
                try: t = ID3(p)
                except ID3NoHeaderError: continue
                n += 1; changed = False
                for k in t.keys():
                    if k.startswith("APIC"):
                        a = t[k]; r = real(a.data)
                        if r and a.mime.lower() not in (r, r.replace("image/", "")) and not (r == "image/jpeg" and a.mime.lower() in ("image/jpg", "jpg")):
                            print("BAD", a.mime, "->", r, p); bad += 1
                            if fix: a.mime = r; changed = True
                if changed: t.save(p, v2_version=t.version[1])
            elif ext == "flac":
                n += 1; t = FLAC(p); changed = False
                for pic in t.pictures:
                    r = real(pic.data)
                    if r and pic.mime.lower() != r:
                        print("BAD", pic.mime, "->", r, p); bad += 1
                        if fix: pic.mime = r; changed = True
                if changed:
                    pics = list(t.pictures); t.clear_pictures(); [t.add_picture(x) for x in pics]; t.save()
        except Exception as e:
            print("ERR", p, e)
print("checked", n, "files, bad covers:", bad, "(fixed)" if fix else "")
