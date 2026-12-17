#!/bin/sh
# Keep /var/log/streamnico-containers/<container name>.log -> that container's docker json log,
# so the OpenTelemetry Collector can label logs by container name. Run every minute by systemd.
D=/var/log/streamnico-containers
mkdir -p "$D"
docker ps -a --format '{{.Names}} {{.ID}}' | while read -r name short; do
  id=$(docker inspect -f '{{.Id}}' "$short" 2>/dev/null) || continue
  f=/var/lib/docker/containers/$id/$id-json.log
  [ -f "$f" ] && [ "$(readlink "$D/$name.log")" != "$f" ] && ln -sfn "$f" "$D/$name.log"
done
for l in "$D"/*.log; do [ -e "$l" ] || rm -f "$l"; done   # drop links to removed containers
