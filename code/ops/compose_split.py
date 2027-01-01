import re
s = open("docker-compose.yml").read()
mount = "      - ./seerr/settings.json:/secrets/seerr.json:ro\n"
assert s.count(mount) == 1 and "\n  watch:\n" not in s
s = s.replace(mount, "")                      # music app no longer needs Seerr
m = re.search(r"\n  music:\n(?:    .*\n|      .*\n)+", s)
block = m.group(0)
tok = re.search(r"JELLYFIN_TOKEN: (.*)\n", block).group(1)   # reuse, never printed
watch = """
  watch:
    image: python:3.12-slim
    container_name: watch
    restart: unless-stopped
    ports:
      - "8092:8092"
    environment:
      TZ: Europe/Amsterdam
      JELLYFIN_TOKEN: %s
    volumes:
      - ./watch-app:/app:ro
      - ./watch-app-data:/data
      - ./seerr/settings.json:/secrets/seerr.json:ro
    command: ["python", "-u", "/app/server.py"]
    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen(\\"http://127.0.0.1:8092/api/health\\", timeout=5)"]
      interval: 60s
      timeout: 10s
      retries: 3
""" % tok
s = s.replace(block, block + watch.rstrip("\n").replace("\n", "\n", 0) + "\n", 1)
open("docker-compose.yml", "w").write(s)
print("ok")
