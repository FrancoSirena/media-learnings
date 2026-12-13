#!/bin/bash
PORT=$(/usr/bin/docker logs gluetun 2>&1 | grep -oE 'port forwarded is [0-9]+' | tail -1 | grep -oE '[0-9]+$')
if [ -z "$PORT" ]; then
  echo "$(date): no forwarded port found"
  exit 0
fi
/usr/bin/docker exec qbittorrent sh -c '
PORT="$1"
curl -s -c /tmp/qb.cookies -o /dev/null -H "Origin: http://localhost:8080" -H "Referer: http://localhost:8080/" -d "username=admin&password=<REDACTED_QB_PASSWORD>" http://localhost:8080/api/v2/auth/login
curl -s -b /tmp/qb.cookies -H "Content-Type: application/x-www-form-urlencoded" --data-urlencode "json={\"listen_port\":$PORT}" http://localhost:8080/api/v2/app/setPreferences >/dev/null
echo "$(date): set qBittorrent listen_port to $PORT"
' _ "$PORT"
