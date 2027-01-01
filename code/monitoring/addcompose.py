s = open("docker-compose.yml").read()
assert "\n  otelcol:\n" not in s
add = open("monitoring/compose-monitoring.yml").read()
# append inside the services: mapping (it is the last top-level key if no networks/volumes follow)
import re
tops = [m.start() for m in re.finditer(r"^[a-z]", s, re.M)]
svc = s.index("services:")
after = [t for t in tops if t > svc]
if after:
    s = s[:after[0]].rstrip("\n") + "\n" + add + "\n" + s[after[0]:]
else:
    s = s.rstrip("\n") + "\n" + add
open("docker-compose.yml", "w").write(s)
print("ok")
